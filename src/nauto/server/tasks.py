"""Queue task entry points, executed by ``nauto worker``.

Arguments travel through Redis as JSON (RQ's ``JSONSerializer``), never pickle, so a
compromised queue cannot make workers deserialise arbitrary objects. Payloads are
validated again here; the API's validation is not trusted blindly.

While a task runs, a :class:`~nauto.server.store.TaskPublisher` streams its progress
(job states, step results, script logs, worker warnings and live-view frames) to Redis,
where the API serves it to the web UI.

Python tasks run in a separate **script host** process (:mod:`nauto.server.hosting`):
the worker writes the script to a private scratch directory, starts the host with a
scrubbed environment and relays what it reports. The worker itself never imports a
submitted script.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from rq import get_current_job

from nauto.engine.backend import Backend
from nauto.engine.runner import Runner
from nauto.server.catalog import Catalog
from nauto.server.hosting import ScriptHost
from nauto.server.mailer import send
from nauto.server.planning import (
    Plan,
    PythonPlan,
    ReportLine,
    plan_direct,
    plan_jobs,
    plan_python,
    plan_scan,
    resolve_python,
    resolve_run,
    summarise_python,
)
from nauto.server.report import build_message
from nauto.server.requests import RunRequest, TaskRequest
from nauto.server.settings import ServerSettings, runner_config
from nauto.server.store import TaskPublisher, task_log_handler, task_store

__all__ = [
    "execute_plan",
    "execute_python",
    "run_direct_task",
    "run_job_task",
    "run_python_task",
    "run_scan_task",
]

logger = logging.getLogger("nauto.server.tasks")


def _catalog(settings: ServerSettings) -> Catalog:
    return Catalog.load(
        settings.catalog_dir,
        internal_envs=settings.internal_envs,
        scripts_dir=settings.scripts_dir,
    )


def _connection(settings: ServerSettings) -> Redis:
    job = get_current_job()
    if job is not None:
        return job.connection
    return Redis.from_url(settings.redis_url.get_secret_value())


def run_job_task(payload: dict[str, Any], task_id: str) -> dict[str, Any]:
    """``POST /api/job``."""

    def prepare(settings: ServerSettings) -> tuple[Plan, str | None]:
        request = TaskRequest.model_validate(payload)
        return plan_jobs(request, _catalog(settings)), request.receipt

    return _run(task_id, prepare)


def run_scan_task(payload: dict[str, Any], task_id: str) -> dict[str, Any]:
    """``POST /api/scan``."""

    def prepare(settings: ServerSettings) -> tuple[Plan, str | None]:
        request = TaskRequest.model_validate(payload)
        return plan_scan(request, _catalog(settings)), request.receipt

    return _run(task_id, prepare)


def run_direct_task(payload: dict[str, Any], task_id: str) -> dict[str, Any]:
    """``POST /api/run``."""

    def prepare(settings: ServerSettings) -> tuple[Plan, str | None]:
        request = RunRequest.model_validate(payload)
        if request.script is not None and settings.scripts_dir is None:
            raise PermissionError("running unsaved scripts is disabled (NAUTO_SCRIPTS_DIR unset)")
        catalog = _catalog(settings)
        workflows = resolve_run(request, catalog, internal_envs=settings.internal_envs)
        return plan_direct(workflows, request), request.receipt

    return _run(task_id, prepare)


def run_python_task(payload: dict[str, Any], task_id: str) -> dict[str, Any]:
    """``POST /api/run`` for a Python script's task."""
    settings = ServerSettings.from_env()
    try:
        request = RunRequest.model_validate(payload)
        if not request.is_python:
            raise ValueError("not a Python task run")
        if request.script is not None and settings.scripts_dir is None:
            raise PermissionError("running unsaved scripts is disabled (NAUTO_SCRIPTS_DIR unset)")
        plan = plan_python(resolve_python(request, _catalog(settings)), request)
    except Exception as exc:  # record why before RQ marks the task failed
        _record_failure(task_id, settings, exc)
        raise
    return execute_python(plan, task_id, settings, receipt=request.receipt)


def _record_failure(task_id: str, settings: ServerSettings, exc: BaseException) -> None:
    try:
        task_store(_connection(settings), settings).close(task_id, "error", error=_describe(exc))
    except RedisError:
        logger.exception("task %s: could not record its failure", task_id)


def _run(
    task_id: str, prepare: Callable[[ServerSettings], tuple[Plan, str | None]]
) -> dict[str, Any]:
    settings = ServerSettings.from_env()
    try:
        plan, receipt = prepare(settings)
    except Exception as exc:  # record why before RQ marks the task failed
        _record_failure(task_id, settings, exc)
        raise
    return execute_plan(plan, task_id, settings, receipt=receipt)


def execute_plan(
    plan: Plan,
    task_id: str,
    settings: ServerSettings,
    *,
    receipt: str | None = None,
    connection: Redis | None = None,
    backend: Backend[Any] | None = None,
) -> dict[str, Any]:
    """Run the plan's jobs in parallel, publish progress, email the report (if a receipt
    was given) and return a summary."""
    store = task_store(connection or _connection(settings), settings)
    publisher = TaskPublisher(store, task_id)
    handler = task_log_handler(publisher)
    package_logger = logging.getLogger("nauto")
    package_logger.addHandler(handler)
    publisher.start(plan.jobs)
    try:
        summary = _execute(plan, task_id, settings, receipt, publisher, backend)
    except BaseException as exc:  # includes RQ's timeout exception; re-raised below
        publisher.finish("error", error=_describe(exc))
        raise
    finally:
        package_logger.removeHandler(handler)
    publisher.finish(
        "failed" if summary["failed"] else "passed",
        result=summary,
        emailed=summary["emailed"],
    )
    return summary


def execute_python(
    plan: PythonPlan,
    task_id: str,
    settings: ServerSettings,
    *,
    receipt: str | None = None,
    connection: Redis | None = None,
    command: list[str] | None = None,
    environment: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run a Python plan in a script host, publish progress, email the report (if a
    receipt was given) and return a summary. ``command``/``environment`` override how the
    host is started (tests)."""
    store = task_store(connection or _connection(settings), settings)
    publisher = TaskPublisher(store, task_id)
    handler = task_log_handler(publisher)
    package_logger = logging.getLogger("nauto")
    package_logger.addHandler(handler)
    publisher.start(plan.infos())
    try:
        summary = _execute_python(plan, task_id, settings, receipt, publisher, command, environment)
    except BaseException as exc:  # includes RQ's timeout exception; re-raised below
        publisher.finish("error", error=_describe(exc))
        raise
    finally:
        package_logger.removeHandler(handler)
    publisher.finish(
        "failed" if summary["failed"] else "passed",
        result=summary,
        emailed=summary["emailed"],
    )
    return summary


def _execute_python(
    plan: PythonPlan,
    task_id: str,
    settings: ServerSettings,
    receipt: str | None,
    publisher: TaskPublisher,
    command: list[str] | None,
    environment: dict[str, str] | None,
) -> dict[str, Any]:
    opened = datetime.now(UTC)
    _note(publisher, f"task started: {plan.task.name} x {len(plan.jobs)} job(s)")
    with tempfile.TemporaryDirectory(prefix="nauto-task-") as scratch:
        workspace = Path(scratch)
        folder = workspace / "script"
        folder.mkdir()
        script_path = folder / plan.script.filename
        script_path.write_text(plan.script.source, encoding="utf-8")
        search_path = [str(settings.scripts_dir)] if settings.scripts_dir is not None else []
        spec = {
            "script": str(script_path),
            "task": plan.task.name,
            "search_path": search_path,
            "config": runner_config(artifacts_dir=workspace / "artifacts").model_dump(mode="json"),
            "jobs": [{"id": job.id, "name": job.name, "inputs": job.inputs} for job in plan.jobs],
        }
        host = ScriptHost(cwd=workspace, command=command, environment=environment)
        report = host.run(
            spec,
            on_event=publisher.handle,
            on_log=publisher.note,
            timeout=float(settings.task_timeout),
        )
        lines = plan.report(report)
        emailed = _email(lines, report, task_id, settings, receipt, opened, publisher)
    rows = summarise_python(plan, report)
    passed = sum(row["status"] == "passed" for row in rows)
    failed = sum(row["status"] == "failed" for row in rows)
    _note(publisher, f"task finished: {passed} passed, {failed} failed")
    return {"kind": "python", "passed": passed, "failed": failed, "emailed": emailed, "rows": rows}


def _email(
    lines: list[ReportLine],
    report: Any,
    task_id: str,
    settings: ServerSettings,
    receipt: str | None,
    opened: datetime,
    publisher: TaskPublisher,
) -> bool:
    if receipt is None:
        return False
    snapshots = [
        artifact.path
        for job in report.jobs
        for artifact in job.artifacts
        if artifact.kind == "snapshot" and artifact.path is not None
    ]
    message = build_message(
        sender=settings.smtp.sender,
        recipient=receipt,
        task_id=task_id,
        opened=opened,
        closed=datetime.now(UTC),
        lines=lines,
        snapshots=snapshots,
    )
    try:
        emailed = send(message, settings.smtp)
    except OSError as exc:  # SMTP errors are OSErrors; the run itself succeeded
        logger.error("emailing the report failed: %s", exc)  # also noted in the task
        return False
    if emailed:
        _note(publisher, "report emailed")
    return emailed


def _note(publisher: TaskPublisher, message: str) -> None:
    """Log ``message`` and add it to the task's log (whatever the log level)."""
    logger.info(message)
    publisher.note("info", message)


def _describe(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{type(exc).__name__}: {text}"[:500] if text else type(exc).__name__


def _execute(
    plan: Plan,
    task_id: str,
    settings: ServerSettings,
    receipt: str | None,
    publisher: TaskPublisher,
    backend: Backend[Any] | None,
) -> dict[str, Any]:
    opened = datetime.now(UTC)
    _note(publisher, f"task started: {len(plan.jobs)} job(s)")
    with tempfile.TemporaryDirectory(prefix="nauto-task-") as scratch:
        runner = Runner(
            runner_config(artifacts_dir=Path(scratch)), backend=backend, on_event=publisher.handle
        )
        report = asyncio.run(runner.run(plan.jobs))
        lines = plan.report(report)
        emailed = _email(lines, report, task_id, settings, receipt, opened, publisher)
    passed = sum(line.status == "passed" for line in lines)
    failed = sum(line.status == "failed" for line in lines)
    _note(publisher, f"task finished: {passed} passed, {failed} failed")
    return {
        "passed": passed,
        "failed": failed,
        "emailed": emailed,
        "rows": [
            {
                "usrId": line.user,
                "env": line.env,
                "name": line.name,
                "status": line.status,
                "orderId": line.order_id,
                "memos": line.memos,
                "error": line.error,
            }
            for line in lines
        ],
    }
