"""A cluster worker (``nauto worker``): takes jobs for the browsers it serves and runs them.

* **Pulls work.** The worker claims jobs from the streams of its browser labels only when
  it has free capacity, so load spreads over every worker and nobody is overloaded.
* **Warm browsers.** One long-lived :class:`~nauto.engine.runner.Runner` keeps its pods
  between jobs; workflow jobs run in it directly.
* **Scripts stay out.** Python jobs run in a separate script host process
  (:mod:`nauto.cluster.hosting`) with a scrubbed environment; jobs of the same run claimed
  together share one host.
* **Leases.** The worker renews the claims of its running jobs; when a worker dies, others
  take its jobs over after ``lease_seconds``, and give up on a job after
  ``max_deliveries``.
* **Sessions.** Remote browser sessions (agents, tools) are opened here and driven
  through the same tools as ``nauto mcp``; the gateway relays each call.
* **Draining.** :meth:`Worker.stop` stops claiming, lets running jobs finish for up to
  ``drain_seconds`` and hands the rest back, so scaling down never loses work.
* **Live view on demand.** Frames are stored only while someone watches the job.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from nauto.cluster.hosting import ScriptHost, ScriptHostError
from nauto.cluster.protocol import JobSpec, SessionCommand
from nauto.cluster.settings import ClusterSettings
from nauto.cluster.store import Delivery, RunStore
from nauto.core.config import RunnerConfig
from nauto.core.errors import NautoError, describe_error
from nauto.core.events import RunEvent
from nauto.core.results import JobResult, RunReport, Status
from nauto.drivers.base import Driver
from nauto.engine.jobs import Job, WorkflowRun
from nauto.engine.runner import Runner
from nauto.scripting.secrets import PREFIX as SECRET_PREFIX
from nauto.workflows.parsers import loads

__all__ = ["Worker"]

logger = logging.getLogger("nauto.worker")

_HEARTBEAT: Final = 5.0
_FLUSH: Final = 0.3
_FINAL: Final = frozenset({"passed", "failed", "skipped"})  # job states events cannot change
_MAX_VALUE: Final = 256 * 1024


@dataclass
class _Running:
    deliveries: list[Delivery]
    task: asyncio.Task[None]
    stop: threading.Event = field(default_factory=threading.Event)


def _state(job: JobSpec) -> dict[str, Any]:
    return {
        "id": job.job_id,
        "name": job.name,
        "browser": job.browser,
        "order": job.index,
        "status": "queued",
        "workflows": [workflow.get("name") for workflow in job.workflows],
        "steps_total": sum(len(w.get("steps", [])) for w in job.workflows) or None,
        "steps_done": 0,
        "step": None,
        "attempt": 0,
        "started": None,
        "finished": None,
        "error": None,
        "frame": False,
        "worker": None,
    }


class Worker:
    """Runs cluster jobs and sessions (see the module documentation)."""

    def __init__(
        self,
        store: RunStore,
        settings: ClusterSettings,
        config: RunnerConfig,
        *,
        worker_id: str | None = None,
        driver: Driver | None = None,
        host_command: list[str] | None = None,
        host_environment: Mapping[str, str] | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        if settings.artifacts_dir is not None:
            config = config.model_copy(update={"artifacts_dir": settings.artifacts_dir})
        self.config = config
        self.id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.labels = tuple(settings.labels) or (config.spec.name,)
        self._driver = driver
        self._host_command = host_command
        self._host_environment = dict(host_environment) if host_environment is not None else None
        self._runner = Runner(config, driver=driver, on_event=self._on_event)
        self._running: dict[str, _Running] = {}
        self._job_runs: dict[str, str] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._dirty: set[str] = set()
        # One flush at a time: concurrent ones could store a job's state out of order
        # (a stale "running" after "passed").
        self._flushing = asyncio.Lock()
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._frames: dict[tuple[str, str], bytes] = {}
        self._watched: dict[str, tuple[float, set[str]]] = {}
        self._sessions: dict[str, dict[str, Any]] = {}
        self._tools: Any = None
        self._manager: Any = None
        self._stopping = asyncio.Event()
        self._closing = asyncio.Event()  # set at shutdown: background loops end
        self._slot = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._background: list[asyncio.Task[None]] = []
        self._commanding: set[asyncio.Task[None]] = set()
        self.started = time.time()

    # ------------------------------------------------------------ lifecycle
    @property
    def inflight(self) -> int:
        return sum(len(running.deliveries) for running in self._running.values()) + len(
            self._sessions
        )

    async def run(self) -> None:
        """Work until :meth:`stop` is called."""
        self._loop = asyncio.get_running_loop()
        await self._runner.start()
        await self._heartbeat()
        self._background = [
            asyncio.create_task(self._every(_HEARTBEAT, self._heartbeat), name="nauto-heartbeat"),
            asyncio.create_task(self._every(_FLUSH, self._flush), name="nauto-flush"),
            asyncio.create_task(self._every(1.0, self._check_cancelled), name="nauto-cancel"),
            asyncio.create_task(
                self._every(max(self.settings.lease_seconds / 2, 1), self._reclaim),
                name="nauto-reclaim",
            ),
            asyncio.create_task(self._commands(), name="nauto-commands"),
        ]
        logger.warning(
            "worker %s serving %s (capacity %d)",
            self.id,
            ", ".join(self.labels),
            self.settings.capacity,
        )
        try:
            await self._claim_loop()
        finally:
            await self._shutdown()

    async def stop(self) -> None:
        """Stop claiming; :meth:`run` returns once running jobs are done or handed back."""
        self._stopping.set()
        self._slot.set()

    async def _shutdown(self) -> None:
        if self._running:
            await asyncio.wait(
                [running.task for running in self._running.values()],
                timeout=self.settings.drain_seconds,
            )
        for running in list(self._running.values()):  # handed back: reclaimed elsewhere
            running.stop.set()
            running.task.cancel()
        await asyncio.gather(*(r.task for r in self._running.values()), return_exceptions=True)
        with contextlib.suppress(Exception):
            await self._flush()
        if self._manager is not None:
            for session_id in list(self._sessions):
                with contextlib.suppress(Exception):
                    await self.store.unroute(session_id)
            with contextlib.suppress(Exception):
                await self._manager.close_all()
        await self._stop_background()
        await self._runner.close()
        with contextlib.suppress(Exception):
            await self.store.leave(self.id)
        logger.warning("worker %s stopped", self.id)

    async def _stop_background(self) -> None:
        # Cancelling alone is not enough: a Redis client may swallow the cancellation
        # (asyncio.wait_for may turn it into a TimeoutError, which the client retries). So the
        # loops also watch _closing, and stragglers are cancelled again until they end.
        self._closing.set()
        pending = {task for task in self._background if not task.done()}
        while pending:
            for task in pending:
                task.cancel()
            _, pending = await asyncio.wait(pending, timeout=1)
        await asyncio.gather(*self._background, return_exceptions=True)

    async def _every(self, seconds: float, action: Any) -> None:
        while not self._closing.is_set():
            await asyncio.sleep(seconds)
            try:
                await action()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - background duties must keep going
                _reraise_cancel(exc)
                logger.warning(
                    "worker %s: %s failed: %s", self.id, getattr(action, "__name__", action), exc
                )

    # ------------------------------------------------------------ claiming
    def _free(self) -> int:
        return max(self.settings.capacity - self.inflight, 0)

    async def _claim_loop(self) -> None:
        while not self._stopping.is_set():
            free = self._free()
            if free <= 0:
                self._slot.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._slot.wait(), 1)
                continue
            try:
                deliveries = await self.store.claim(self.labels, self.id, count=free, block_ms=1000)
            except Exception as exc:  # noqa: BLE001 - Redis hiccup: wait and retry
                _reraise_cancel(exc)
                logger.warning("worker %s: claiming failed: %s", self.id, exc)
                await asyncio.sleep(1)
                continue
            if deliveries:
                await self._dispatch(deliveries)

    async def _reclaim(self) -> None:
        free = self._free()
        if free <= 0 or self._stopping.is_set():
            return
        idle = int(self.settings.lease_seconds * 1000)
        deliveries = await self.store.reclaim(self.labels, self.id, idle_ms=idle, count=free)
        keep = []
        for delivery in deliveries:
            if delivery.deliveries > self.settings.max_deliveries:
                await self._give_up(delivery)
            else:
                logger.warning("worker %s: took over job %s", self.id, delivery.job.job_id)
                keep.append(delivery)
        if keep:
            await self._dispatch(keep)

    async def _give_up(self, delivery: Delivery) -> None:
        job = delivery.job
        reason = (
            f"given up after {delivery.deliveries - 1} deliveries: the workers running it stopped"
        )
        await self._finish(job, self._failed(job, reason))
        await self.store.bury(delivery, reason)

    async def _dispatch(self, deliveries: list[Delivery]) -> None:
        python: dict[str, list[Delivery]] = {}
        for delivery in deliveries:
            job = delivery.job
            if job.kind == "python":
                python.setdefault(job.run_id, []).append(delivery)
            elif job.kind == "session":
                self._start([delivery], self._open_session(delivery))
            else:
                self._start([delivery], self._workflow(delivery))
        for group in python.values():
            stop = threading.Event()
            self._start(group, self._python(group, stop), stop)

    def _start(
        self, deliveries: list[Delivery], work: Any, stop: threading.Event | None = None
    ) -> None:
        key = deliveries[0].entry
        task = asyncio.create_task(self._guard(key, work))
        self._running[key] = _Running(deliveries, task, stop or threading.Event())
        for delivery in deliveries:
            self._job_runs[delivery.job.job_id] = delivery.job.run_id

    async def _guard(self, key: str, work: Any) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("worker %s: a job crashed", self.id)
        finally:
            running = self._running.pop(key, None)
            if running is not None:
                for delivery in running.deliveries:
                    self._job_runs.pop(delivery.job.job_id, None)
            self._slot.set()

    # ------------------------------------------------------------ results
    def _failed(self, job: JobSpec, error: str, status: Status = Status.FAILED) -> dict[str, Any]:
        now = time.time()
        return {
            "job_id": job.job_id,
            "run_id": job.run_id,
            "index": job.index,
            "name": job.name,
            "browser": job.browser,
            "status": status.value,
            "error": error,
            "value": None,
            "started_at": now,
            "finished_at": now,
            "worker": self.id,
        }

    def _result(self, job: JobSpec, result: JobResult) -> dict[str, Any]:
        data = result.model_dump(mode="json")
        text = json.dumps(data.get("value"), default=str)
        if len(text) > _MAX_VALUE:
            data["value"] = {"truncated": True, "size": len(text), "preview": text[:2_000]}
        root = self.settings.artifacts_dir
        if root is not None:
            for artifact in data.get("artifacts", []):
                path = Path(str(artifact.get("path", "")))
                with contextlib.suppress(ValueError):
                    artifact["url"] = (
                        "/api/artifacts/" + path.resolve().relative_to(root.resolve()).as_posix()
                    )
        return {
            **data,
            "job_id": job.job_id,
            "run_id": job.run_id,
            "index": job.index,
            "browser": job.browser,
            "worker": self.id,
        }

    async def _finish(self, job: JobSpec, result: Mapping[str, Any]) -> None:
        status = str(result.get("status"))
        state = self._states.setdefault(job.job_id, _state(job))
        state.update(status=status, finished=time.time(), step=None, error=result.get("error"))
        self._dirty.add(job.job_id)
        self._job_runs[job.job_id] = job.run_id
        await self._flush()
        await self.store.finish_job(job.run_id, job.job_id, dict(result), status)

    async def _begin(self, job: JobSpec) -> bool:
        """Prepare a job; ``False`` when it must not run (cancelled, or already done)."""
        if await self.store.result(job.run_id, job.job_id) is not None:
            return False  # a redelivery of a job that finished
        if job.run_id in await self.store.cancelled([job.run_id]):
            await self._finish(job, self._failed(job, "cancelled", Status.SKIPPED))
            return False
        state = self._states.setdefault(job.job_id, _state(job))
        state.update(worker=self.id)
        self._dirty.add(job.job_id)
        await self.store.start_run(job.run_id)
        return True

    # ------------------------------------------------------------ workflow jobs
    def _secrets(self) -> dict[str, str]:
        return {
            key[len(SECRET_PREFIX) :]: value
            for key, value in os.environ.items()
            if key.startswith(SECRET_PREFIX) and value
        }

    async def _workflow(self, delivery: Delivery) -> None:
        job = delivery.job
        if not await self._begin(job):
            await self.store.ack(delivery)
            return
        try:
            workflows = [
                loads(
                    json.dumps(document), format="json", name=str(document.get("name", "workflow"))
                )[0]
                for document in job.workflows
            ]
            runnable = Job(
                runs=tuple(WorkflowRun(workflow) for workflow in workflows),
                variables=dict(job.variables),
                secrets=self._secrets(),
                id=job.job_id,
                name=job.name,
                browser=self.config.browser_spec(job.browser),
            )
        except (NautoError, ValueError) as exc:
            await self._finish(job, self._failed(job, f"invalid job: {describe_error(exc)}"))
            await self.store.ack(delivery)
            return
        try:
            result = await self._runner.run_job(runnable)
        except asyncio.CancelledError:
            if self._stopping.is_set():
                raise  # handed back: another worker runs it
            await self._finish(job, self._failed(job, "cancelled", Status.SKIPPED))
            await self.store.ack(delivery)
            return
        await self._finish(job, self._result(job, result))
        await self.store.ack(delivery)

    # ------------------------------------------------------------ Python jobs
    async def _python(self, group: list[Delivery], stop: threading.Event) -> None:
        runnable = [d for d in group if await self._begin(d.job)]
        for delivery in group:
            if delivery not in runnable:
                await self.store.ack(delivery)
        if not runnable:
            return
        first = runnable[0].job
        source = await self.store.script(first.script_sha or "")
        if source is None:
            for delivery in runnable:
                await self._finish(
                    delivery.job, self._failed(delivery.job, "the run's script has expired")
                )
                await self.store.ack(delivery)
            return
        loop = asyncio.get_running_loop()
        with tempfile.TemporaryDirectory(prefix="nauto-job-") as scratch:
            workspace = Path(scratch)
            folder = workspace / "script"
            folder.mkdir()
            script = folder / Path(first.filename).name
            script.write_text(source, encoding="utf-8")
            artifacts = self.settings.artifacts_dir or workspace / "artifacts"
            config = self.config.model_copy(update={"artifacts_dir": artifacts})
            spec = {
                "script": str(script),
                "task": first.task,
                "search_path": [str(self.settings.scripts_dir)]
                if self.settings.scripts_dir
                else [],
                "config": config.model_dump(mode="json"),
                "jobs": [
                    {
                        "id": d.job.job_id,
                        "name": d.job.name,
                        "inputs": d.job.inputs,
                        "browser": d.job.browser,
                    }
                    for d in runnable
                ],
            }

            def on_event(event: RunEvent) -> None:
                loop.call_soon_threadsafe(self._on_event_sync, event)

            def on_log(level: str, message: str) -> None:
                loop.call_soon_threadsafe(self._note, first.run_id, level, message)

            host = ScriptHost(
                cwd=workspace, command=self._host_command, environment=self._host_environment
            )
            try:
                report: RunReport | None = await asyncio.to_thread(
                    host.run,
                    spec,
                    on_event=on_event,
                    on_log=on_log,
                    timeout=float(self.settings.task_timeout),
                    stop=stop.is_set,
                )
                error = None
            except ScriptHostError as exc:
                report, error = None, str(exc)
        if self._stopping.is_set() and error is not None and stop.is_set():
            return  # handed back during shutdown: leave the claims for other workers
        results = {result.job_id: result for result in (report.jobs if report else ())}
        cancelled = stop.is_set()
        for delivery in runnable:
            job = delivery.job
            found = results.get(job.job_id)
            if found is not None:
                await self._finish(job, self._result(job, found))
            elif cancelled:
                await self._finish(job, self._failed(job, "cancelled", Status.SKIPPED))
            else:
                await self._finish(
                    job, self._failed(job, error or "the script host gave no result")
                )
            await self.store.ack(delivery)

    # ------------------------------------------------------------ events
    async def _on_event(self, event: RunEvent) -> None:
        self._on_event_sync(event)

    def _on_event_sync(self, event: RunEvent) -> None:
        run_id = self._job_runs.get(event.job_id)
        if run_id is None:
            return
        state = self._states.get(event.job_id)
        if state is None or state.get("status") in _FINAL:
            return  # a late event must not turn a finished job back into a running one
        if event.kind == "frame":
            if event.frame:
                self._frames[(run_id, event.job_id)] = event.frame
            return
        data = event.data
        if event.kind == "job_started":
            state.update(
                status="running",
                started=event.ts,
                attempt=data.get("attempt", 1),
                steps_done=0,
                step=None,
                error=None,
            )
        elif event.kind == "step_started":
            state["step"] = {
                k: data.get(v)
                for k, v in (
                    ("workflow", "workflow"),
                    ("index", "step"),
                    ("action", "action"),
                    ("label", "label"),
                )
            }
        elif event.kind == "step_finished":
            state["steps_done"] = int(state.get("steps_done") or 0) + 1
            if data.get("status") == "failed":
                state["error"] = data.get("error")
        elif (
            event.kind == "workflow_started" and data.get("steps") and not state.get("steps_total")
        ):
            state["steps_total"] = data.get("steps")
        self._dirty.add(event.job_id)
        if event.kind in {
            "job_started",
            "workflow_started",
            "step_finished",
            "log",
            "artifact",
            "job_finished",
        }:
            self._events.setdefault(run_id, []).append(event.to_dict())

    def _note(self, run_id: str, level: str, message: str) -> None:
        self._events.setdefault(run_id, []).append(
            {
                "kind": "log",
                "job_id": "",
                "job": "",
                "ts": round(time.time(), 3),
                "level": level,
                "message": message,
                "source": "worker",
            }
        )

    async def _flush(self) -> None:
        async with self._flushing:
            await self._flush_now()

    async def _flush_now(self) -> None:
        events, self._events = self._events, {}
        dirty, self._dirty = self._dirty, set()
        frames, self._frames = self._frames, {}
        for run_id, batch in events.items():
            await self.store.add_events(run_id, batch)
        for job_id in dirty:
            state = self._states.get(job_id)
            if state is None:
                continue
            # Decide on a copy: the job may finish while the write is awaited, and then its
            # final state must stay for the next flush instead of being dropped unwritten.
            written = dict(state)
            owner = self._job_runs.get(job_id)
            if owner is not None:
                await self.store.update_job(owner, written)
            if written.get("status") in _FINAL:
                self._states.pop(job_id, None)
        by_run: dict[str, list[str]] = {}
        for run_id, job_id in frames:
            by_run.setdefault(run_id, []).append(job_id)
        now = time.monotonic()
        for run_id, job_ids in by_run.items():
            cached = self._watched.get(run_id)
            if cached is None or now - cached[0] > 1:
                cached = (now, await self.store.watched(run_id, job_ids))
                self._watched[run_id] = cached
            for job_id in job_ids:
                if job_id in cached[1]:
                    await self.store.put_frame(run_id, job_id, frames[(run_id, job_id)])
                    state = self._states.get(job_id)
                    if state is not None and not state.get("frame"):
                        state["frame"] = True
                        await self.store.update_job(run_id, state)

    # ------------------------------------------------------------ duties
    async def _heartbeat(self) -> None:
        await self.store.heartbeat(
            self.id,
            {
                "id": self.id,
                "labels": list(self.labels),
                "capacity": self.settings.capacity,
                "inflight": self.inflight,
                "sessions": len(self._sessions),
                "host": socket.gethostname(),
                "pid": os.getpid(),
                "started": self.started,
                "draining": self._stopping.is_set(),
            },
        )
        held = [d for running in self._running.values() for d in running.deliveries]
        if held:
            await self.store.renew(held, self.id)
        for session_id, info in self._sessions.items():
            await self.store.route(session_id, info, ttl=int(self.settings.lease_seconds * 2))

    async def _check_cancelled(self) -> None:
        runs = {
            d.job.run_id: key
            for key, r in self._running.items()
            for d in r.deliveries
            if d.job.kind != "session"
        }
        if not runs:
            return
        for run_id in await self.store.cancelled(runs):
            for running in list(self._running.values()):
                if any(d.job.run_id == run_id for d in running.deliveries):
                    running.stop.set()
                    if running.deliveries[0].job.kind == "workflow":
                        running.task.cancel()

    # ------------------------------------------------------------ sessions
    def _tool_server(self) -> Any:
        if self._tools is None:
            from nauto.engine.manager import SessionManager
            from nauto.mcp.server import ServerOptions, build_server

            self._manager = SessionManager(
                self.config, driver=self._driver, max_sessions=self.settings.capacity
            )
            self._tools = build_server(ServerOptions(config=self.config), manager=self._manager)
        return self._tools

    async def _open_session(self, delivery: Delivery) -> None:
        job = delivery.job
        session = job.session or {}
        session_id, reply = str(session.get("id")), str(session.get("reply"))
        try:
            result = await self._call("browser_open", {"browser": job.browser, "name": session_id})
            if result["ok"]:
                info = {
                    "id": session_id,
                    "name": session.get("name"),
                    "browser": job.browser,
                    "worker": self.id,
                    "created": time.time(),
                }
                self._sessions[session_id] = info
                await self.store.route(session_id, info, ttl=int(self.settings.lease_seconds * 2))
                result["session"] = info
            await self.store.reply(reply, result)
        finally:
            await self.store.ack(delivery)

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        from mcp.server.mcpserver.exceptions import ToolError

        try:
            outcome = await self._tool_server().call_tool(tool, arguments)
        except ToolError as exc:
            text = str(exc)
            try:
                error = json.loads(text[text.index("{") :])
            except ValueError:
                error = {"code": "INVALID_ARGUMENT", "message": text}
            return {"ok": False, "error": error}
        content = [
            block.model_dump(mode="json", exclude_none=True)
            for block in getattr(outcome, "content", [])
        ]
        if getattr(outcome, "is_error", False):
            return {
                "ok": False,
                "error": {
                    "code": "TOOL_ERROR",
                    "message": " ".join(c.get("text", "") for c in content),
                },
            }
        return {
            "ok": True,
            "content": content,
            "structured": getattr(outcome, "structured_content", None),
        }

    async def _commands(self) -> None:
        cursor = "$"
        while not self._closing.is_set():
            try:
                commands, cursor = await self.store.commands(self.id, cursor, block_ms=1000)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep listening
                _reraise_cancel(exc)
                logger.warning("worker %s: reading commands failed: %s", self.id, exc)
                await asyncio.sleep(1)
                continue
            for raw in commands:
                task = asyncio.create_task(self._command(raw))
                self._commanding.add(task)
                task.add_done_callback(self._commanding.discard)

    async def _command(self, raw: str) -> None:
        try:
            command = SessionCommand.model_validate_json(raw)
        except ValueError:
            return
        if command.session not in self._sessions:
            await self.store.reply(
                command.request_id,
                {
                    "ok": False,
                    "error": {
                        "code": "SESSION_NOT_FOUND",
                        "message": f"no session {command.session!r} on this worker",
                    },
                },
            )
            return
        arguments = {**command.arguments, "session": command.session}
        result = await self._call(command.tool, arguments)
        if not result["ok"] and result["error"].get("code") == "SESSION_NOT_FOUND":
            dropped = True  # reaped while idle
        else:
            dropped = command.tool == "browser_close" and result["ok"]
        if dropped:
            self._sessions.pop(command.session, None)
            await self.store.unroute(command.session)
            self._slot.set()
        await self.store.reply(command.request_id, result)


def _reraise_cancel(exc: BaseException) -> None:
    """Re-raise a cancellation that arrived disguised as another error.

    Cancelling a task inside ``asyncio.wait_for`` (as Redis clients use) can surface as
    ``TimeoutError``; a loop that retries on errors would then never stop.
    """
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError from exc
