"""The cluster gateway (``nauto serve``): an HTTP API, a live event stream and the web UI.

Runs:

* ``POST /api/runs``                         queue a script's task or workflows (``202``)
* ``GET  /api/runs``                         newest runs with status and counts
* ``GET  /api/runs/<id>``                    one run, its jobs and (when done) its results
* ``GET  /api/runs/<id>/results``            every job's full result
* ``POST /api/runs/<id>/cancel``             stop queued and running jobs
* ``GET  /api/runs/<id>/events?after=``      step results and logs, a page at a time
* ``GET  /api/runs/<id>/stream``             the same as Server-Sent Events, live
* ``GET  /api/runs/<id>/frames/<job>``       the job's newest screenshot (JPEG); asking
                                             is what makes the worker store frames
* ``GET  /api/artifacts/<path>``             screenshots, traces, downloads

Remote browser sessions (for agents and tools; the same tools as ``nauto mcp``):

* ``POST /api/sessions``                     open one on a worker
* ``GET  /api/sessions``                     the open sessions
* ``POST /api/sessions/<id>/tools/<tool>``   call a tool (``navigate``, ``click`` ...)
* ``DELETE /api/sessions/<id>``              close it

Cluster, scripts and reference:

* ``GET  /api/workers`` / ``/api/queues``    live workers; jobs waiting per browser
* ``GET  /api/scripts`` / ``…/<id>``          the script library (with sources and tasks)
* ``POST /api/scripts/validate``             check a script without saving it
* ``PUT``/``DELETE /api/scripts/<id>``       save or delete a library script
* ``GET  /api/reference``                    the Python API and workflow actions
* ``GET  /api/config`` / ``/api/health``     what this cluster allows; liveness
* ``GET/POST/DELETE /api/session``           web UI sign-in

Scripts are code: whoever can run or save one runs code on the workers. With
``NAUTO_API_TOKEN`` set, every call except health and sign-in needs ``Authorization:
Bearer <token>`` or the signed, expiring session cookie (HttpOnly, SameSite=Strict).
The gateway never runs a script, it only parses it. Hardening: JSON bodies only, a
request size limit, a ``Host`` allow-list, no CORS, security headers on every response.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, Final, TypeVar

from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nauto.cluster.library import FORMATS, Library, ScriptFormat, describe_workflow, parse_source
from nauto.cluster.protocol import JobSpec, RunRequest, SessionCommand, SessionRequest
from nauto.cluster.reference import python_reference, workflow_reference
from nauto.cluster.settings import ClusterSettings
from nauto.cluster.store import ACTIVE, RunStore
from nauto.core.config import RunnerConfig
from nauto.core.errors import ConfigError, NautoError, ParseError
from nauto.core.specs import BrowserSpec
from nauto.workflows.ir import Workflow, dump_workflow

__all__ = ["Gateway", "create_app"]

logger = logging.getLogger("nauto.gateway")

_ID: Final = re.compile(r"^[0-9a-f]{32}$")
_CURSOR: Final = re.compile(r"^\d{1,20}(-\d{1,20})?$|^0$")
_SECURITY_HEADERS: Final = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (
        b"content-security-policy",
        b"default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        b"object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    ),
]
_COOKIE: Final = "nauto_session"
_OPEN: Final = frozenset({"/api/health", "/api/session"})
_SIGN_IN_DELAY: Final = 1.0
_UNAVAILABLE: Final = "the cluster's Redis is unavailable; try again later"
_SESSION_WAIT: Final = 60.0
_TOOL_WAIT: Final = 180.0

ModelT = TypeVar("ModelT", bound=BaseModel)
Handler = Callable[[Request], Awaitable[Response]]


class _Fail(Exception):  # noqa: N818 - control flow, never seen by callers
    def __init__(self, status: int, message: str, **extra: object) -> None:
        super().__init__(message)
        self.status = status
        self.extra = extra


def _ok(data: object, status: int = 200) -> JSONResponse:
    return JSONResponse({"status": "success", "data": data}, status_code=status)


def _error(status: int, message: str, **extra: object) -> JSONResponse:
    return JSONResponse({"status": "error", "message": message, **extra}, status_code=status)


def _nauto_error(exc: NautoError) -> _Fail:
    extra: dict[str, object] = {"code": exc.code}
    if exc.hint:
        extra["hint"] = exc.hint
    if isinstance(exc, ParseError):
        extra.update(line=exc.line, column=exc.column, location=exc.location)
    return _Fail(400, str(exc), **extra)


# ---------------------------------------------------------------- the app state
class Gateway:
    """What the routes share (one per app)."""

    def __init__(
        self, settings: ClusterSettings, redis: Redis, environ: Mapping[str, str] | None = None
    ) -> None:
        self.settings = settings
        self.redis = redis
        self.store = RunStore(redis, settings.queue, result_ttl=settings.result_ttl)
        self.library = Library(settings.scripts_dir)
        self.default_browser = RunnerConfig.from_env(environ).spec.name

    # -------------------------------------------------------- auth
    @property
    def token(self) -> str | None:
        return self.settings.api_token.get_secret_value() if self.settings.api_token else None

    def _sign(self, expires: int) -> str:
        assert self.token is not None  # noqa: S101 - only called with a token
        return hmac.new(
            self.token.encode(), f"nauto-session-v2:{expires}".encode(), hashlib.sha256
        ).hexdigest()

    def cookie(self) -> str:
        expires = int(time.time()) + self.settings.session_ttl
        return f"{expires}.{self._sign(expires)}"

    def authenticated(self, request: Request) -> bool:
        token = self.token
        if token is None:
            return True
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer ") and hmac.compare_digest(
            header[7:].strip().encode(), token.encode()
        ):
            return True
        cookie = request.cookies.get(_COOKIE, "")
        expires, _, signature = cookie.partition(".")
        if not expires.isdigit() or int(expires) < time.time():
            return False
        return hmac.compare_digest(signature.encode(), self._sign(int(expires)).encode())


def _gateway(request: Request) -> Gateway:
    gateway: Gateway = request.app.state.gateway
    return gateway


def endpoint(handler: Handler, *, open: bool = False) -> Handler:
    """Auth, error translation and Redis failures for an API route."""

    async def wrapped(request: Request) -> Response:
        if not open and not _gateway(request).authenticated(request):
            return _error(401, "sign in: this cluster needs its access token", code="UNAUTHORIZED")
        try:
            return await handler(request)
        except _Fail as exc:
            return _error(exc.status, str(exc), **exc.extra)
        except NautoError as exc:
            failure = _nauto_error(exc)
            return _error(failure.status, str(failure), **failure.extra)
        except RedisError:
            logger.exception("Redis failed")
            return _error(503, _UNAVAILABLE)

    return wrapped


async def _json[ModelT: BaseModel](request: Request, model: type[ModelT]) -> ModelT:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise _Fail(415, "send JSON (Content-Type: application/json)")
    limit = _gateway(request).settings.max_request_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise _Fail(413, f"the request is too large (limit {limit} bytes)")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise _Fail(413, f"the request is too large (limit {limit} bytes)")
    try:
        return model.model_validate_json(body or b"{}")
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"]) or "body"
        message = str(first["msg"]).removeprefix("Value error, ")
        raise _Fail(400, f"invalid request: {where}: {message}", code="INVALID_ARGUMENT") from None


def _run_id(request: Request) -> str:
    run_id = str(request.path_params["run_id"])
    if not _ID.match(run_id):
        raise _Fail(404, "unknown run", code="NOT_FOUND")
    return run_id


def _int(request: Request, name: str, default: int, low: int, high: int) -> int:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    if not raw.isdigit():
        raise _Fail(400, f"'{name}' must be a number")
    return max(low, min(high, int(raw)))


# ---------------------------------------------------------------- access
async def health(request: Request) -> Response:
    try:
        await _gateway(request).redis.ping()
    except Exception as exc:  # noqa: BLE001 - any Redis failure means unhealthy
        return JSONResponse({"status": "degraded", "redis": type(exc).__name__}, status_code=503)
    return JSONResponse({"status": "ok"})


class _SignIn(BaseModel):
    token: str


async def session_state(request: Request) -> Response:
    gateway = _gateway(request)
    if request.method == "GET":
        return _ok(
            {"required": gateway.token is not None, "authenticated": gateway.authenticated(request)}
        )
    if request.method == "DELETE":
        response = _ok({"authenticated": False})
        response.delete_cookie(_COOKIE, path="/", httponly=True, samesite="strict")
        return response
    body = await _json(request, _SignIn)
    token = gateway.token
    if token is None:
        return _ok({"required": False, "authenticated": True})
    if not hmac.compare_digest(body.token.encode(), token.encode()):
        await asyncio.sleep(_SIGN_IN_DELAY)
        return _error(401, "wrong access token", code="UNAUTHORIZED")
    response = _ok({"required": True, "authenticated": True})
    response.set_cookie(
        _COOKIE,
        gateway.cookie(),
        max_age=gateway.settings.session_ttl,
        path="/",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return response


async def config(request: Request) -> Response:
    gateway = _gateway(request)
    return _ok(
        {
            "editable": gateway.library.writable,
            "formats": list(FORMATS),
            "max_rows": gateway.settings.max_rows,
            "auth": gateway.token is not None,
            "default_browser": gateway.default_browser,
            "artifacts": gateway.settings.artifacts_dir is not None,
        }
    )


# ---------------------------------------------------------------- planning
def _browsers(gateway: Gateway, names: list[str]) -> list[str]:
    labels: list[str] = []
    for name in names or [gateway.default_browser]:
        try:
            label = BrowserSpec.parse(name).name
        except (ValueError, NautoError) as exc:
            raise _Fail(400, f"unknown browser {name!r}: {exc}") from None
        if label not in labels:
            labels.append(label)
    return labels


def _job_name(base: str, number: int, rows: int, browser: str, browsers: int) -> str:
    name = f"{base}[{number}]" if rows > 1 else base
    return f"{name} ({browser})" if browsers > 1 else name


async def _plan_python(
    gateway: Gateway, run: RunRequest, run_id: str, browsers: list[str]
) -> tuple[str, list[JobSpec]]:
    assert run.script is not None  # noqa: S101 - checked by the caller
    if run.script.id is not None:
        script = gateway.library.get(run.script.id)
        if script is None or script.format != "python":
            raise _Fail(404, f"no Python script {run.script.id!r} in the library", code="NOT_FOUND")
        if script.error:
            raise _Fail(400, f"{script.id}: {script.error}")
        source, filename, label = script.read(), f"{script.id}.py", script.id
    else:
        if not gateway.library.writable:
            raise _Fail(403, "running unsaved scripts is disabled on this cluster")
        source, filename, label = run.script.source or "", run.script.filename, run.script.filename
    _, info = parse_source(source, "python", Path(filename).stem)
    assert info is not None  # noqa: S101 - Python sources have analysis
    task = info.task(run.task, source=label)
    task.check_inputs(set(run.inputs), [set(row) for row in run.rows] or None)
    sha = await gateway.store.put_script(source)
    rows = run.rows or [{}]
    jobs = [
        JobSpec(
            run_id=run_id,
            job_id=uuid.uuid4().hex,
            index=index,
            name=_job_name(task.name, number, len(rows), browser, len(browsers)),
            browser=browser,
            kind="python",
            script_sha=sha,
            filename=Path(filename).name,
            task=task.name,
            inputs={**run.inputs, **row},
        )
        for index, (browser, (number, row)) in enumerate(
            (browser, item) for browser in browsers for item in enumerate(rows, start=1)
        )
    ]
    title = run.title or f"{label}: {task.name}" + (f" ({len(rows)} rows)" if len(rows) > 1 else "")
    return title, jobs


def _plan_workflows(
    gateway: Gateway, run: RunRequest, run_id: str, browsers: list[str]
) -> tuple[str, list[JobSpec]]:
    source = run.workflows
    assert source is not None  # noqa: S101 - checked by the caller
    workflows: tuple[Workflow, ...]
    if source.id is not None:
        script = gateway.library.get(source.id)
        if script is None or script.format == "python":
            raise _Fail(404, f"no workflow document {source.id!r} in the library", code="NOT_FOUND")
        if script.error:
            raise _Fail(400, f"{script.id}: {script.error}")
        workflows, label = script.workflows, script.id
    else:
        if not gateway.library.writable:
            raise _Fail(403, "running unsaved workflows is disabled on this cluster")
        workflows, _ = parse_source(source.source or "", source.format, "workflow")
        label = "workflows"
    if source.only:
        unknown = sorted(set(source.only) - {workflow.name for workflow in workflows})
        if unknown:
            raise _Fail(400, f"no workflow named {unknown[0]!r} in {label}")
        workflows = tuple(workflow for workflow in workflows if workflow.name in source.only)
    if not workflows:
        raise _Fail(400, "the document has no workflows")
    groups = [list(workflows)] if source.chain else [[workflow] for workflow in workflows]
    rows = run.rows or [{}]
    jobs: list[JobSpec] = []
    for browser in browsers:
        for number, row in enumerate(rows, start=1):
            variables = {key: _text(value) for key, value in {**run.inputs, **row}.items()}
            for group in groups:
                base = group[0].name if len(group) == 1 else label
                jobs.append(
                    JobSpec(
                        run_id=run_id,
                        job_id=uuid.uuid4().hex,
                        index=len(jobs),
                        name=_job_name(base, number, len(rows), browser, len(browsers)),
                        browser=browser,
                        kind="workflow",
                        workflows=[dump_workflow(workflow) for workflow in group],
                        variables=variables,
                    )
                )
    title = run.title or label + (f" ({len(rows)} rows)" if len(rows) > 1 else "")
    return title, jobs


def _text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value)


# ---------------------------------------------------------------- runs
async def create_run(request: Request) -> Response:
    gateway = _gateway(request)
    run = await _json(request, RunRequest)
    if len(run.rows) > gateway.settings.max_rows:
        raise _Fail(400, f"too many rows (limit {gateway.settings.max_rows})")
    browsers = _browsers(gateway, list(run.browsers))
    run_id = uuid.uuid4().hex
    if run.script is not None:
        title, jobs = await _plan_python(gateway, run, run_id, browsers)
        kind = "python"
    else:
        title, jobs = _plan_workflows(gateway, run, run_id, browsers)
        kind = "workflow"
    if len(jobs) > gateway.settings.max_rows * max(len(browsers), 1) * 50:
        raise _Fail(400, "the run has too many jobs")
    await gateway.store.create_run(run_id, kind=kind, title=title, jobs=jobs, browsers=browsers)
    await gateway.store.enqueue(jobs)
    served = {
        label for worker in await gateway.store.workers() for label in worker.get("labels", [])
    }
    unserved = [browser for browser in browsers if browser not in served]
    logger.info("queued run %s (%d jobs)", run_id, len(jobs))
    data: dict[str, Any] = {"run_id": run_id, "jobs": len(jobs), "browsers": browsers}
    if unserved:
        data["warning"] = (
            f"no worker serves {', '.join(unserved)} yet: the jobs wait until one does"
        )
    return _ok(data, 202)


async def list_runs(request: Request) -> Response:
    limit = _int(request, "limit", 50, 1, 500)
    return _ok(await _gateway(request).store.runs(limit))


async def get_run(request: Request) -> Response:
    store = _gateway(request).store
    run_id = _run_id(request)
    record = await store.run(run_id)
    if record is None:
        raise _Fail(404, "unknown run", code="NOT_FOUND")
    return _ok({**record, "jobs": await store.jobs(run_id)})


async def run_results(request: Request) -> Response:
    store = _gateway(request).store
    run_id = _run_id(request)
    if await store.run(run_id) is None:
        raise _Fail(404, "unknown run", code="NOT_FOUND")
    return _ok(await store.results(run_id))


async def cancel_run(request: Request) -> Response:
    store = _gateway(request).store
    run_id = _run_id(request)
    record = await store.run(run_id)
    if record is None:
        raise _Fail(404, "unknown run", code="NOT_FOUND")
    if record.get("status") not in ACTIVE:
        raise _Fail(409, f"the run already finished ({record.get('status')})")
    await store.cancel(run_id)
    return _ok({"run_id": run_id, "cancelled": True}, 202)


def _cursor(request: Request) -> str:
    after = request.query_params.get("after") or request.headers.get("last-event-id") or "0"
    if not _CURSOR.match(after):
        raise _Fail(400, "'after' must be an event id")
    return after


async def run_events(request: Request) -> Response:
    store = _gateway(request).store
    run_id = _run_id(request)
    after = _cursor(request)
    events, cursor = await store.events(run_id, after, limit=_int(request, "limit", 500, 1, 1000))
    return _ok({"events": events, "cursor": cursor})


async def stream_run(request: Request) -> Response:
    """Server-Sent Events: ``event: run`` (the record, on change) and ``event: log`` (run
    events, ``id`` is the resume cursor); ends with ``event: end`` when the run finishes."""
    store = _gateway(request).store
    run_id = _run_id(request)
    if await store.run(run_id) is None:
        raise _Fail(404, "unknown run", code="NOT_FOUND")
    after = _cursor(request)

    async def feed() -> AsyncIterator[str]:
        cursor, last = after, ""
        yield "retry: 2000\n\n"
        while True:
            events, cursor = await store.events(run_id, cursor, limit=200, block_ms=1000)
            for event in events:
                yield f"id: {event['id']}\nevent: log\ndata: {json.dumps(event, default=str)}\n\n"
            record = await store.run(run_id)
            if record is None:
                yield "event: end\ndata: {}\n\n"
                return
            state = json.dumps({**record, "jobs": await store.jobs(run_id)}, default=str)
            if state != last:
                last = state
                yield f"event: run\ndata: {state}\n\n"
            if record.get("status") not in ACTIVE and not events:
                yield f"event: end\ndata: {json.dumps({'status': record.get('status')})}\n\n"
                return
            if await request.is_disconnected():
                return

    return StreamingResponse(
        feed(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def frame(request: Request) -> Response:
    store = _gateway(request).store
    run_id = _run_id(request)
    job_id = str(request.path_params["job_id"])
    if not _ID.match(job_id):
        raise _Fail(404, "unknown job", code="NOT_FOUND")
    await store.watch(run_id, job_id)
    image = await store.frame(run_id, job_id)
    if image is None:
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return Response(image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def artifact(request: Request) -> Response:
    root = _gateway(request).settings.artifacts_dir
    if root is None:
        raise _Fail(404, "this cluster keeps no artifacts", code="NOT_FOUND")
    base = root.resolve()
    target = (base / str(request.path_params["path"])).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise _Fail(404, "unknown artifact", code="NOT_FOUND")
    return FileResponse(
        target,
        headers={
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": f'attachment; filename="{target.name}"',
        },
    )


# ---------------------------------------------------------------- cluster
async def workers(request: Request) -> Response:
    return _ok(await _gateway(request).store.workers())


async def queues(request: Request) -> Response:
    return _ok(await _gateway(request).store.queued())


# ---------------------------------------------------------------- sessions
async def open_session(request: Request) -> Response:
    gateway = _gateway(request)
    body = await _json(request, SessionRequest)
    browser = _browsers(gateway, [body.browser] if body.browser else [])[0]
    session_id, reply = uuid.uuid4().hex, uuid.uuid4().hex
    job = JobSpec(
        run_id="sessions",
        job_id=session_id,
        index=0,
        name=body.name or session_id,
        browser=browser,
        kind="session",
        session={"id": session_id, "name": body.name, "reply": reply},
    )
    await gateway.store.enqueue([job])
    answer = await gateway.store.wait_reply(reply, _SESSION_WAIT)
    if answer is None:
        raise _Fail(
            504,
            f"no worker serving {browser} took the session in {_SESSION_WAIT:.0f}s",
            code="TIMEOUT",
        )
    if not answer.get("ok"):
        error = dict(answer.get("error") or {})
        raise _Fail(400, str(error.pop("message", "the session could not be opened")), **error)
    return _ok(answer.get("session"), 201)


async def list_sessions(request: Request) -> Response:
    return _ok(await _gateway(request).store.sessions())


async def _relay(
    gateway: Gateway, session_id: str, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    route = await gateway.store.session(session_id)
    if route is None:
        raise _Fail(
            404,
            f"no session {session_id!r}",
            code="SESSION_NOT_FOUND",
            hint="open one with POST /api/sessions",
        )
    request_id = uuid.uuid4().hex
    command = SessionCommand(
        request_id=request_id, session=session_id, tool=tool, arguments=arguments
    )
    await gateway.store.send_command(str(route["worker"]), command.model_dump_json())
    answer = await gateway.store.wait_reply(request_id, _TOOL_WAIT)
    if answer is None:
        raise _Fail(504, f"the worker did not answer {tool} in {_TOOL_WAIT:.0f}s", code="TIMEOUT")
    return answer


class _Arguments(BaseModel):
    model_config = {"extra": "allow"}


async def call_tool(request: Request) -> Response:
    gateway = _gateway(request)
    tool = str(request.path_params["tool"])
    if not re.fullmatch(r"[a-z_]{1,64}", tool) or tool in {"browser_open", "browser_sessions"}:
        raise _Fail(404, f"unknown tool {tool!r}", code="NOT_FOUND")
    arguments = (await _json(request, _Arguments)).model_dump()
    arguments.pop("session", None)
    answer = await _relay(gateway, str(request.path_params["session_id"]), tool, arguments)
    if not answer.get("ok"):
        error = dict(answer.get("error") or {})
        raise _Fail(400, str(error.pop("message", "the tool failed")), **error)
    return _ok({"content": answer.get("content", []), "structured": answer.get("structured")})


async def close_session(request: Request) -> Response:
    gateway = _gateway(request)
    session_id = str(request.path_params["session_id"])
    answer = await _relay(gateway, session_id, "browser_close", {})
    if not answer.get("ok"):
        error = dict(answer.get("error") or {})
        raise _Fail(400, str(error.pop("message", "the session could not be closed")), **error)
    return _ok({"id": session_id, "closed": True})


# ---------------------------------------------------------------- scripts
class ScriptBody(BaseModel):
    model_config = {"extra": "forbid"}
    source: str
    format: ScriptFormat = "python"
    name: str = "script"


async def list_scripts(request: Request) -> Response:
    library = _gateway(request).library
    scripts = await asyncio.to_thread(library.scripts)
    return _ok([{**script.summary(), "editable": library.writable} for script in scripts])


async def get_script(request: Request) -> Response:
    library = _gateway(request).library
    script = await asyncio.to_thread(library.get, str(request.path_params["script_id"]))
    if script is None:
        raise _Fail(404, "unknown script", code="NOT_FOUND")
    return _ok({**script.summary(), "editable": library.writable, "source": script.read()})


async def validate_script(request: Request) -> Response:
    body = await _json(request, ScriptBody)
    if len(body.source) > 1_000_000:
        raise _Fail(413, "the script is too large")
    name = re.sub(r"[^a-z0-9_-]", "-", body.name.lower())[:64] or "script"
    workflows, info = parse_source(body.source, body.format, name)
    return _ok(
        {
            "workflows": [describe_workflow(workflow) for workflow in workflows],
            "tasks": [task.to_dict() for task in info.tasks] if info else [],
            "description": info.description if info else None,
        }
    )


async def put_script(request: Request) -> Response:
    library = _gateway(request).library
    if not library.writable:
        raise _Fail(403, "script editing is disabled on this cluster")
    body = await _json(request, ScriptBody)
    script_id = str(request.path_params["script_id"])
    try:
        script, created = await asyncio.to_thread(library.save, script_id, body.format, body.source)
    except ParseError:
        raise
    except ConfigError as exc:
        raise _Fail(400, str(exc)) from None
    logger.info("script %s saved", script_id)
    return _ok(script.summary(), 201 if created else 200)


async def delete_script(request: Request) -> Response:
    library = _gateway(request).library
    if not library.writable:
        raise _Fail(403, "script editing is disabled on this cluster")
    script_id = str(request.path_params["script_id"])
    if not await asyncio.to_thread(library.delete, script_id):
        raise _Fail(404, "unknown script", code="NOT_FOUND")
    logger.info("script %s deleted", script_id)
    return _ok({"id": script_id})


_REFERENCE: dict[str, Any] = {}


async def reference(request: Request) -> Response:
    if not _REFERENCE:
        _REFERENCE.update(python=python_reference(), workflows=workflow_reference())
    return _ok(_REFERENCE)


async def not_found(request: Request) -> Response:
    return _error(404, f"no API route {request.method} {request.url.path}", code="NOT_FOUND")


# ---------------------------------------------------------------- the app
class _Headers:
    """Security headers on every response (pure ASGI, so streams are untouched)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend(item for item in _SECURITY_HEADERS if item[0] not in present)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, with_headers)


class _UI(StaticFiles):
    """The built web UI: ``index.html`` for app routes, never cached; hashed assets cached."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 404 and not path.startswith("api"):
            response = await super().get_response("index.html", scope)
        if path.startswith("assets/") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


def _routes(ui_dir: Path | None) -> list[Route | Mount]:
    def api(path: str, handler: Handler, methods: list[str], *, open: bool = False) -> Route:
        return Route(f"/api{path}", endpoint(handler, open=open), methods=methods)

    routes: list[Route | Mount] = [
        api("/health", health, ["GET"], open=True),
        api("/session", session_state, ["GET", "POST", "DELETE"], open=True),
        api("/config", config, ["GET"]),
        api("/runs", list_runs, ["GET"]),
        api("/runs", create_run, ["POST"]),
        api("/runs/{run_id}", get_run, ["GET"]),
        api("/runs/{run_id}/results", run_results, ["GET"]),
        api("/runs/{run_id}/cancel", cancel_run, ["POST"]),
        api("/runs/{run_id}/events", run_events, ["GET"]),
        api("/runs/{run_id}/stream", stream_run, ["GET"]),
        api("/runs/{run_id}/frames/{job_id}", frame, ["GET"]),
        api("/artifacts/{path:path}", artifact, ["GET"]),
        api("/workers", workers, ["GET"]),
        api("/queues", queues, ["GET"]),
        api("/sessions", list_sessions, ["GET"]),
        api("/sessions", open_session, ["POST"]),
        api("/sessions/{session_id}", close_session, ["DELETE"]),
        api("/sessions/{session_id}/tools/{tool}", call_tool, ["POST"]),
        api("/scripts", list_scripts, ["GET"]),
        api("/scripts/validate", validate_script, ["POST"]),
        api("/scripts/{script_id}", get_script, ["GET"]),
        api("/scripts/{script_id}", put_script, ["PUT"]),
        api("/scripts/{script_id}", delete_script, ["DELETE"]),
        api("/reference", reference, ["GET"]),
        Route(
            "/api/{rest:path}",
            endpoint(not_found, open=True),
            methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
        ),
    ]
    if ui_dir is not None and (ui_dir / "index.html").is_file():
        routes.append(Mount("/", app=_UI(directory=ui_dir, html=True), name="ui"))
    return routes


def create_app(
    settings: ClusterSettings | None = None,
    *,
    redis: Redis | None = None,
    environ: Mapping[str, str] | None = None,
) -> Starlette:
    """The gateway's ASGI app (``redis`` for tests; by default from ``settings``)."""
    settings = settings or ClusterSettings.from_env(environ)
    client = redis if redis is not None else Redis.from_url(settings.redis_url.get_secret_value())
    gateway = Gateway(settings, client, environ)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        yield
        if redis is None:
            await client.aclose()

    middleware = [Middleware(_Headers)]
    if settings.trusted_hosts:
        middleware.append(
            Middleware(TrustedHostMiddleware, allowed_hosts=list(settings.trusted_hosts))
        )
    app = Starlette(routes=_routes(settings.ui_dir), middleware=middleware, lifespan=lifespan)
    app.state.gateway = gateway
    return app
