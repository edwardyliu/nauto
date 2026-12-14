"""The HTTP API (and optional web UI) of the job service.

Runs (each returns ``202`` with a task id):

* ``POST /api/job``                      catalog workflows per user (table rows)
* ``POST /api/scan``                     look up / find orders
* ``POST /api/run``                      a Python script's task, a workflow or a workflow
                                         document, once or per data row

Tasks (live progress written by workers):

* ``GET  /api/tasks``                    newest tasks with status and counts
* ``GET  /api/tasks/<id>``               one task, its jobs and (when done) its results
* ``GET  /api/tasks/<id>/events``        step results and logs (``?after=<cursor>``)
* ``GET  /api/tasks/<id>/frames/<job>``  latest live-view screenshot of a job (JPEG)
* ``GET  /api/workers``                  running workers: busy (with their task) or idle
* ``GET  /api/job/<id>``                 RQ status and result (kept for older clients)

Scripts and reference:

* ``GET  /api/keys``                     catalog workflows users may request
* ``GET  /api/scripts`` / ``…/<id>``      catalog and library scripts (with source and tasks)
* ``POST /api/scripts/validate``         check a script (Python: statically) and report problems
* ``PUT  /api/scripts/<id>``             create or replace a library script
* ``DELETE /api/scripts/<id>``           delete a library script
* ``GET  /api/reference``                the Python API and workflow actions (editor reference)
* ``GET  /api/actions``                  workflow actions and aliases (older clients)
* ``GET  /api/config``                   what this service allows
* ``GET  /api/health``                   liveness (and Redis reachability)

Access:

* ``GET/POST/DELETE /api/session``       sign-in state, sign in with the token, sign out

Python scripts are code: whoever can run or save one can run code on the workers. With
``NAUTO_API_TOKEN`` set, every API call except ``/api/health`` and ``/api/session`` needs
``Authorization: Bearer <token>`` or the session cookie set by signing in (HttpOnly,
SameSite=Strict); ``nauto serve`` refuses to listen beyond loopback without a token. The
API never runs a script: it only parses it (:mod:`nauto.scripting.analyze`).

Hardening: JSON bodies only (``application/json``, which also defeats cross-site form
posts), a request size limit, ``Host`` header allow-list (DNS rebinding), no CORS,
security headers on every response, strict input validation, recipient domain
allow-list, and JSON (not pickle) serialisation of queued tasks. Script editing exists
only when ``NAUTO_SCRIPTS_DIR`` is set.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Final, TypeVar

from flask import (
    Blueprint,
    Flask,
    Response,
    current_app,
    jsonify,
    request,
    send_from_directory,
)
from pydantic import BaseModel, ValidationError
from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Worker
from rq.exceptions import NoSuchJobError
from rq.job import Job as QueueJob
from rq.job import JobStatus
from rq.serializers import JSONSerializer
from werkzeug.exceptions import HTTPException

from nauto.core.errors import ConfigError, NautoError, ParseError, ScriptError
from nauto.scripting.analyze import ScriptInfo, analyze
from nauto.server.catalog import (
    CUSTOM_ENV,
    MAX_SCRIPTS,
    SCRIPT_EXTENSIONS,
    Catalog,
    CatalogCache,
    Script,
    delete_script,
    is_script_id,
    parse_script,
    save_script,
)
from nauto.server.planning import (
    Plan,
    PythonPlan,
    plan_direct,
    plan_jobs,
    plan_python,
    plan_scan,
    resolve_python,
    resolve_run,
)
from nauto.server.reference import python_reference, workflow_reference
from nauto.server.requests import RunRequest, ScriptBody, TaskRequest
from nauto.server.settings import ServerSettings
from nauto.server.store import ACTIVE, TaskStatus, TaskStore, is_stale, task_store

__all__ = ["create_app"]

logger = logging.getLogger("nauto.server")

_HEX_ID: Final = re.compile(r"^[0-9a-f]{32}$")
_CURSOR: Final = re.compile(r"^\d{1,20}(-\d{1,20})?$")
_LOST_AFTER: Final = 60.0
"""Seconds before a queued task whose queue entry vanished is reported as lost."""
_SECURITY_HEADERS: Final = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
}
_UNAVAILABLE: Final = "the job queue is unavailable; try again later"
_WRITE_LOCK: Final = threading.Lock()
_SESSION_COOKIE: Final = "nauto_session"
_OPEN_PATHS: Final = frozenset({"/api/health", "/api/session"})
_SIGN_IN_DELAY: Final = 1.0

ModelT = TypeVar("ModelT", bound=BaseModel)

api = Blueprint("api", __name__, url_prefix="/api")


class _RequestError(Exception):
    def __init__(self, response: tuple[Response, int]) -> None:
        self.response = response


# ---------------------------------------------------------------- accessors
def _settings() -> ServerSettings:
    settings: ServerSettings = current_app.extensions["nauto.settings"]
    return settings


def _catalog_source() -> Catalog | CatalogCache:
    source: Catalog | CatalogCache = current_app.extensions["nauto.catalog"]
    return source


def _catalog() -> Catalog:
    source = _catalog_source()
    return source.get() if isinstance(source, CatalogCache) else source


def _queue() -> Queue:
    queue: Queue = current_app.extensions["nauto.queue"]
    return queue


def _store() -> TaskStore:
    store: TaskStore = current_app.extensions["nauto.store"]
    return store


# ---------------------------------------------------------------- helpers
def _error(message: str, status: int, **extra: object) -> tuple[Response, int]:
    return jsonify({"status": "error", "message": message, **extra}), status


def _ok(data: object, status: int = 200) -> tuple[Response, int]:
    return jsonify({"status": "success", "data": data}), status


def _validated(model: type[ModelT], payload: object) -> ModelT:
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"])
        message = str(first["msg"]).removeprefix("Value error, ")
        raise _RequestError(_error(f"invalid request: {where}: {message}", 400)) from None


def _parse_error(exc: ParseError) -> tuple[Response, int]:
    return _error(str(exc), 400, line=exc.line, column=exc.column, location=exc.location)


def _int_arg(name: str, default: int, low: int, high: int) -> int:
    raw = request.args.get(name)
    if raw is None:
        return default
    if not raw.isdigit():
        raise _RequestError(_error(f"'{name}' must be a number", 400))
    return max(low, min(high, int(raw)))


def _check_receipt(receipt: str | None) -> None:
    if receipt is None:
        return
    allowed = _settings().allowed_recipient_domains
    if allowed and receipt.rsplit("@", 1)[1].lower() not in allowed:
        raise _RequestError(_error("reports cannot be sent to that email domain", 400))


def _enqueue(
    kind: str, func: str, payload: dict[str, Any], plan: Plan | PythonPlan
) -> tuple[Response, int]:
    if not plan.jobs:
        return _error("nothing to run: no row matches a catalog workflow", 400)
    settings, store = _settings(), _store()
    task_id = uuid.uuid4().hex
    try:
        store.create(task_id, kind=kind, title=plan.title, jobs=len(plan.jobs))
        _queue().enqueue_call(
            func=func,
            args=(payload, task_id),
            job_id=task_id,
            timeout=settings.task_timeout,
            result_ttl=settings.result_ttl,
            failure_ttl=settings.result_ttl,
            description=f"{kind} task with {len(plan.jobs)} job(s)",
        )
    except RedisError:
        logger.exception("could not queue %s task", kind)
        with contextlib.suppress(RedisError):
            store.delete(task_id)
        return _error(_UNAVAILABLE, 503)
    logger.info("queued %s task %s (%d jobs)", kind, task_id, len(plan.jobs))
    return _ok({"job_id": task_id, "task_id": task_id}, 202)


# ---------------------------------------------------------------- runs
@api.get("/keys")
def keys() -> Response:
    return jsonify(_catalog().public_keys())


@api.get("/health")
def health() -> tuple[Response, int]:
    try:
        _queue().connection.ping()
    except Exception as exc:  # noqa: BLE001 - report any Redis failure as unhealthy
        return jsonify({"status": "degraded", "redis": str(type(exc).__name__)}), 503
    return jsonify({"status": "ok"}), 200


def _submit(kind: str) -> tuple[Response, int]:
    settings = _settings()
    task = _validated(TaskRequest, request.get_json())  # 415 unless JSON
    if len(task.data) > settings.max_rows:
        return _error(f"too many rows (limit {settings.max_rows})", 400)
    _check_receipt(task.receipt)
    try:  # plan now so bad requests fail fast; the worker plans again from the payload
        plan = (plan_jobs if kind == "job" else plan_scan)(task, _catalog())
    except ConfigError as exc:
        return _error(str(exc), 400)
    payload = task.model_dump(mode="json")
    return _enqueue(kind, f"nauto.server.tasks.run_{kind}_task", payload, plan)


@api.post("/job")
def run_job() -> tuple[Response, int]:
    return _submit("job")


@api.post("/scan")
def run_scan() -> tuple[Response, int]:
    return _submit("scan")


@api.post("/run")
def run_direct() -> tuple[Response, int]:
    settings = _settings()
    run = _validated(RunRequest, request.get_json())
    if run.script is not None and settings.scripts_dir is None:
        return _error("running unsaved scripts is disabled on this service", 403)
    if len(run.rows) > settings.max_rows:
        return _error(f"too many rows (limit {settings.max_rows})", 400)
    _check_receipt(run.receipt)
    if run.is_python:
        try:
            python_plan = plan_python(resolve_python(run, _catalog()), run)
        except ParseError as exc:
            return _parse_error(exc)
        except (ConfigError, ScriptError) as exc:
            return _error(str(exc), 400)
        payload = run.model_dump(mode="json")
        return _enqueue("run", "nauto.server.tasks.run_python_task", payload, python_plan)
    try:
        workflows = resolve_run(run, _catalog(), internal_envs=settings.internal_envs)
    except ParseError as exc:
        return _parse_error(exc)
    except ConfigError as exc:
        return _error(str(exc), 400)
    plan = plan_direct(workflows, run)
    return _enqueue("run", "nauto.server.tasks.run_direct_task", run.model_dump(mode="json"), plan)


@api.get("/job/<task_id>")
def task_status(task_id: str) -> tuple[Response, int]:
    if not _HEX_ID.match(task_id):
        return _error("unknown task", 404)
    queue = _queue()
    try:
        job = QueueJob.fetch(task_id, connection=queue.connection, serializer=JSONSerializer)
    except NoSuchJobError:
        return _error("unknown task", 404)
    except RedisError:
        return _error(_UNAVAILABLE, 503)
    status = job.get_status()
    data: dict[str, Any] = {
        "job_id": task_id,
        "job_status": getattr(status, "value", status),
        "job_result": job.return_value(),
    }
    return _ok(data)


# ---------------------------------------------------------------- tasks
def _reconcile(record: dict[str, Any]) -> dict[str, Any]:
    """Close tasks whose worker died without reporting (killed, crashed, timed out)."""
    if record.get("status") not in ACTIVE:
        return record
    task_id = record["id"]
    try:
        job = QueueJob.fetch(task_id, connection=_queue().connection, serializer=JSONSerializer)
    except NoSuchJobError:
        if time.time() - (record.get("created") or time.time()) < _LOST_AFTER:
            return record
        message = "the task is no longer in the queue"
        _store().close(task_id, "error", error=message)
        return {**record, "status": "error", "error": message, "finished": time.time()}
    status = job.get_status()
    if status == JobStatus.FINISHED:  # the worker's last update was lost
        result = job.return_value()
        summary = result if isinstance(result, dict) else None
        outcome: TaskStatus = "failed" if summary and summary.get("failed") else "passed"
        _store().close(task_id, outcome, result=summary)
        return {**record, "status": outcome, "result": summary, "finished": time.time()}
    if status in (JobStatus.FAILED, JobStatus.STOPPED, JobStatus.CANCELED):
        message = "the worker stopped before the task finished"
    elif is_stale(record):
        silence = int(time.time() - float(record["heartbeat"]))
        message = f"the worker stopped responding (no heartbeat for {silence} s)"
    else:
        return record
    _store().close(task_id, "error", error=message)
    return {**record, "status": "error", "error": message, "finished": time.time()}


def _timestamp(value: object) -> float | None:
    stamp = getattr(value, "timestamp", None)
    return round(stamp(), 3) if callable(stamp) else None


@api.get("/workers")
def workers() -> tuple[Response, int]:
    found = [
        {
            "name": worker.name,
            "hostname": getattr(worker, "hostname", None),
            "pid": getattr(worker, "pid", None),
            "state": str(worker.get_state()),
            "task_id": worker.get_current_job_id(),
            "birth": _timestamp(getattr(worker, "birth_date", None)),
            "heartbeat": _timestamp(getattr(worker, "last_heartbeat", None)),
        }
        for worker in Worker.all(queue=_queue())
    ]
    return _ok(sorted(found, key=lambda item: (item["hostname"] or "", item["name"])))


def _task_id(task_id: str) -> None:
    if not _HEX_ID.match(task_id):
        raise _RequestError(_error("unknown task", 404))


@api.get("/tasks")
def list_tasks() -> tuple[Response, int]:
    limit = _int_arg("limit", 50, 1, 200)
    records = []
    for record in _store().recent(limit):
        summary = _reconcile(record)
        summary.pop("result", None)  # rows are served by the task detail only
        records.append(summary)
    return _ok(records)


@api.get("/tasks/<task_id>")
def get_task(task_id: str) -> tuple[Response, int]:
    _task_id(task_id)
    store = _store()
    record = store.get(task_id)
    if record is None:
        return _error("unknown task", 404)
    record = _reconcile(record)
    record["jobs"] = store.jobs(task_id)
    return _ok(record)


@api.get("/tasks/<task_id>/events")
def task_events(task_id: str) -> tuple[Response, int]:
    _task_id(task_id)
    after = request.args.get("after", "0")
    if not _CURSOR.match(after):
        return _error("'after' must be an event id", 400)
    limit = _int_arg("limit", 500, 1, 1_000)
    events, cursor = _store().events(task_id, after, limit)
    return _ok({"events": events, "next": cursor})


@api.get("/tasks/<task_id>/frames/<job_id>")
def task_frame(task_id: str, job_id: str) -> Response | tuple[Response, int]:
    _task_id(task_id)
    if not _HEX_ID.match(job_id):
        return _error("unknown job", 404)
    frame = _store().frame(task_id, job_id)
    if frame is None:
        return _error("no live view for this job", 404)
    return Response(frame, mimetype="image/jpeg")


# ---------------------------------------------------------------- scripts
def _tasks(info: ScriptInfo | None) -> list[dict[str, Any]]:
    return [task.to_dict() for task in info.tasks] if info is not None else []


def _script_summary(script: Script, catalog: Catalog) -> dict[str, Any]:
    return {
        "id": script.id,
        "format": script.format,
        "editable": script.editable,
        "modified": script.modified,
        "error": script.error,
        "description": script.info.description if script.info else None,
        "tasks": _tasks(script.info),
        "workflows": [
            {
                "env": workflow.env,
                "name": workflow.name,
                "description": workflow.description,
                "steps": len(workflow.steps),
            }
            for workflow in script.workflows
            if script.editable or catalog.is_public(workflow)
        ],
    }


def _scripts_dir() -> Path:
    directory = _settings().scripts_dir
    if directory is None:
        raise _RequestError(_error("script editing is disabled on this service", 403))
    return directory


def _refresh_catalog() -> Catalog:
    source = _catalog_source()
    if isinstance(source, CatalogCache):
        source.invalidate()
    return _catalog()


@api.get("/config")
def config() -> tuple[Response, int]:
    settings = _settings()
    return _ok(
        {
            "editable": settings.scripts_dir is not None,
            "email": settings.smtp.host is not None,
            "formats": list(SCRIPT_EXTENSIONS),
            "custom_env": CUSTOM_ENV,
            "max_rows": settings.max_rows,
            "auth": settings.api_token is not None,
        }
    )


@api.get("/scripts")
def list_scripts() -> tuple[Response, int]:
    catalog = _catalog()
    return _ok([_script_summary(script, catalog) for script in catalog.visible_scripts()])


@api.get("/scripts/<path:script_id>")
def get_script(script_id: str) -> tuple[Response, int]:
    catalog = _catalog()
    script = next((s for s in catalog.visible_scripts() if s.id == script_id), None)
    if script is None:
        return _error("unknown script", 404)
    try:
        source = script.read()
    except OSError:
        return _error("unknown script", 404)
    return _ok({**_script_summary(script, catalog), "source": source})


@api.post("/scripts/validate")
def validate_script() -> tuple[Response, int]:
    body = _validated(ScriptBody, request.get_json())
    if body.format == "python":
        try:
            info = analyze(body.source, filename=f"{body.name}.py")
        except ParseError as exc:
            return _parse_error(exc)
        return _ok({"workflows": [], "tasks": _tasks(info), "description": info.description})
    try:
        workflows = parse_script(
            body.source,
            format=body.format,
            name=body.name,
            internal_envs=_settings().internal_envs,
            source=f"{body.name}{SCRIPT_EXTENSIONS[body.format]}",
        )
    except ParseError as exc:
        return _parse_error(exc)
    return _ok(
        {
            "workflows": [
                {
                    "env": workflow.env,
                    "name": workflow.name,
                    "description": workflow.description,
                    "steps": len(workflow.steps),
                }
                for workflow in workflows
            ],
            "tasks": [],
        }
    )


@api.put("/scripts/<script_id>")
def put_script(script_id: str) -> tuple[Response, int]:
    directory = _scripts_dir()
    if not is_script_id(script_id):
        return _error("script names use lowercase letters, digits, '-' and '_' (max 64)", 400)
    body = _validated(ScriptBody, request.get_json())
    try:
        if body.format == "python":
            analyze(body.source, filename=f"{script_id}.py")
            workflows = []
        else:
            workflows = parse_script(
                body.source,
                format=body.format,
                name=script_id,
                internal_envs=_settings().internal_envs,
                source=f"{script_id}{SCRIPT_EXTENSIONS[body.format]}",
            )
    except ParseError as exc:
        return _parse_error(exc)
    keys = [(workflow.env or "", workflow.name) for workflow in workflows]
    duplicate = next((key for key in keys if keys.count(key) > 1), None)
    if duplicate is not None:
        return _error(f"the script defines {duplicate[0]}/{duplicate[1]} twice", 400)
    with _WRITE_LOCK:
        catalog = _refresh_catalog()
        existing = catalog.script(script_id)
        if existing is None and sum(s.editable for s in catalog.scripts) >= MAX_SCRIPTS:
            return _error(f"the script library is full ({MAX_SCRIPTS} scripts)", 400)
        for env, name in keys:
            owner = catalog.owner(env, name)
            if owner is not None and owner != script_id:
                return _error(f"workflow {env}/{name} is already defined by {owner}", 409)
        try:
            save_script(directory, script_id, body.format, body.source)
        except OSError:
            logger.exception("could not save script %s", script_id)
            return _error("the script could not be saved", 500)
        catalog = _refresh_catalog()
    logger.info("script %s saved", script_id)
    script = catalog.script(script_id)
    if script is None:  # pragma: no cover - just written
        return _error("the script could not be saved", 500)
    return _ok(_script_summary(script, catalog), 200 if existing else 201)


@api.delete("/scripts/<script_id>")
def remove_script(script_id: str) -> tuple[Response, int]:
    directory = _scripts_dir()
    with _WRITE_LOCK:
        try:
            found = delete_script(directory, script_id)
        except OSError:
            logger.exception("could not delete script %s", script_id)
            return _error("the script could not be deleted", 500)
        _refresh_catalog()
    if not found:
        return _error("unknown script", 404)
    logger.info("script %s deleted", script_id)
    return _ok({"id": script_id})


@api.get("/reference")
def reference() -> tuple[Response, int]:
    return _ok({"python": python_reference(), "workflows": workflow_reference()})


@api.get("/actions")
def actions() -> tuple[Response, int]:
    return _ok(workflow_reference())


# ---------------------------------------------------------------- access
def _session_value(token: str) -> str:
    """The session cookie's value: derived from the token, so rotating the token signs
    every browser out."""
    return hmac.new(token.encode("utf-8"), b"nauto-session-v1", hashlib.sha256).hexdigest()


def _authorized() -> bool:
    token = _settings().api_token
    if token is None:
        return True
    secret = token.get_secret_value()
    header = request.headers.get("Authorization", "")
    scheme, _, given = header.partition(" ")
    if scheme.lower() == "bearer" and hmac.compare_digest(
        given.strip().encode("utf-8"), secret.encode("utf-8")
    ):
        return True
    cookie = request.cookies.get(_SESSION_COOKIE, "")
    return bool(cookie) and hmac.compare_digest(
        cookie.encode("utf-8"), _session_value(secret).encode("utf-8")
    )


@api.get("/session")
def session_state() -> tuple[Response, int]:
    required = _settings().api_token is not None
    return _ok({"required": required, "authenticated": _authorized()})


@api.post("/session")
def sign_in() -> tuple[Response, int]:
    body = request.get_json()  # 415 unless JSON
    token = _settings().api_token
    if token is None:
        return _ok({"required": False, "authenticated": True})
    given = body.get("token") if isinstance(body, dict) else None
    if not isinstance(given, str) or not hmac.compare_digest(
        given.encode("utf-8"), token.get_secret_value().encode("utf-8")
    ):
        time.sleep(_SIGN_IN_DELAY)  # slows down guessing
        return _error("that is not the access token", 401, auth="required")
    response, status = _ok({"required": True, "authenticated": True})
    response.set_cookie(
        _SESSION_COOKIE,
        _session_value(token.get_secret_value()),
        max_age=_settings().session_ttl,
        path="/",
        secure=request.is_secure,
        httponly=True,
        samesite="Strict",
    )
    return response, status


@api.delete("/session")
def sign_out() -> tuple[Response, int]:
    response, status = _ok({"required": _settings().api_token is not None})
    response.delete_cookie(_SESSION_COOKIE, path="/", httponly=True, samesite="Strict")
    return response, status


# ---------------------------------------------------------------- app
def _register_ui(app: Flask, settings: ServerSettings) -> None:
    ui_dir = settings.ui_dir
    if ui_dir is None:
        return
    root = ui_dir.resolve()
    if not (root / "index.html").is_file():
        raise ConfigError(f"NAUTO_UI_DIR has no index.html: {root}")

    @app.get("/")
    def index() -> Response:
        response = send_from_directory(root, "index.html")
        response.headers["Cache-Control"] = "no-cache"  # pick up new deployments at once
        return response

    @app.get("/<path:filename>")
    def asset(filename: str) -> Response:
        response = send_from_directory(root, filename)  # safe_join rejects traversal
        if filename.startswith("assets/"):  # content-hashed names never change
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(
    settings: ServerSettings | None = None,
    *,
    queue: Queue | None = None,
    catalog: Catalog | CatalogCache | None = None,
) -> Flask:
    """Build the Flask application (``queue``/``catalog`` are injectable for tests)."""
    settings = settings or ServerSettings.from_env()
    app = Flask("nauto.server", static_folder=None)
    app.config.update(
        MAX_CONTENT_LENGTH=settings.max_request_bytes,
        TRUSTED_HOSTS=list(settings.trusted_hosts) or None,
        JSON_SORT_KEYS=False,
    )
    app.extensions["nauto.settings"] = settings
    app.extensions["nauto.catalog"] = (
        catalog
        if catalog is not None
        else CatalogCache(
            settings.catalog_dir,
            internal_envs=settings.internal_envs,
            scripts_dir=settings.scripts_dir,
        )
    )
    queue = queue or Queue(
        settings.queue,
        connection=Redis.from_url(settings.redis_url.get_secret_value()),
        serializer=JSONSerializer,
    )
    app.extensions["nauto.queue"] = queue
    app.extensions["nauto.store"] = task_store(queue.connection, settings)
    app.register_blueprint(api)
    _register_ui(app, settings)

    @app.before_request
    def require_access() -> tuple[Response, int] | None:
        path = request.path
        if path.startswith("/api/") and path not in _OPEN_PATHS and not _authorized():
            return _error("sign in with the service's access token", 401, auth="required")
        return None

    @app.errorhandler(_RequestError)
    def bad_request(exc: _RequestError) -> tuple[Response, int]:
        return exc.response

    @app.errorhandler(RedisError)
    def redis_down(exc: RedisError) -> tuple[Response, int]:
        logger.warning("redis unavailable serving %s: %s", request.path, exc)
        return _error(_UNAVAILABLE, 503)

    @app.errorhandler(NautoError)
    def nauto_error(exc: NautoError) -> tuple[Response, int]:
        return _error(str(exc), 400)

    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException) -> tuple[Response, int]:
        return _error(exc.description or exc.name, exc.code or 500)

    @app.errorhandler(Exception)
    def unexpected_error(exc: Exception) -> tuple[Response, int]:
        logger.exception("unhandled error serving %s", request.path)
        return _error("internal server error", 500)  # never leak details to clients

    @app.after_request
    def secure(response: Response) -> Response:
        for header, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
