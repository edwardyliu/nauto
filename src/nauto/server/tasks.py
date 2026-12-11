"""Queue task entry points, executed by ``nauto worker``.

Arguments travel through Redis as JSON (RQ's ``JSONSerializer``), never pickle, so a
compromised queue cannot make workers deserialise arbitrary objects. Payloads are
validated again here; the API's validation is not trusted blindly.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nauto.engine.runner import Runner
from nauto.server.catalog import Catalog
from nauto.server.mailer import send
from nauto.server.planning import Plan, plan_jobs, plan_scan
from nauto.server.report import build_message
from nauto.server.requests import TaskRequest
from nauto.server.settings import ServerSettings, runner_config

__all__ = ["execute_plan", "run_job_task", "run_scan_task"]

logger = logging.getLogger("nauto.server.tasks")


def run_job_task(payload: dict[str, Any], task_id: str) -> dict[str, Any]:
    """``POST /api/job``."""
    settings = ServerSettings.from_env()
    request = TaskRequest.model_validate(payload)
    catalog = Catalog.load(settings.catalog_dir, internal_envs=settings.internal_envs)
    return execute_plan(plan_jobs(request, catalog), request, task_id, settings)


def run_scan_task(payload: dict[str, Any], task_id: str) -> dict[str, Any]:
    """``POST /api/scan``."""
    settings = ServerSettings.from_env()
    request = TaskRequest.model_validate(payload)
    catalog = Catalog.load(settings.catalog_dir, internal_envs=settings.internal_envs)
    return execute_plan(plan_scan(request, catalog), request, task_id, settings)


def execute_plan(
    plan: Plan,
    request: TaskRequest,
    task_id: str,
    settings: ServerSettings,
    *,
    runner: Runner | None = None,
) -> dict[str, Any]:
    """Run the plan's jobs in parallel, email the report and return a summary."""
    opened = datetime.now(UTC)
    with tempfile.TemporaryDirectory(prefix="nauto-task-") as scratch:
        runner = runner or Runner(runner_config(artifacts_dir=Path(scratch)))
        report = asyncio.run(runner.run(plan.jobs))
        lines = plan.report(report)
        snapshots = [
            artifact.path
            for job in report.jobs
            for artifact in job.artifacts
            if artifact.kind == "snapshot" and artifact.path is not None
        ]
        message = build_message(
            sender=settings.smtp.sender,
            recipient=request.receipt,
            task_id=task_id,
            opened=opened,
            closed=datetime.now(UTC),
            lines=lines,
            snapshots=snapshots,
        )
        try:
            emailed = send(message, settings.smtp)
        except OSError as exc:  # SMTP errors are OSErrors; the run itself succeeded
            logger.error("emailing the report for task %s failed: %s", task_id, exc)
            emailed = False
    return {
        "passed": sum(line.status == "passed" for line in lines),
        "failed": sum(line.status == "failed" for line in lines),
        "emailed": emailed,
        "rows": [
            {
                "usrId": line.user,
                "env": line.env,
                "name": line.name,
                "status": line.status,
                "error": line.error,
            }
            for line in lines
        ],
    }
