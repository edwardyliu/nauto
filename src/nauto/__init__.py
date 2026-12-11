"""nauto: parallel browser automation.

Library quick start::

    import nauto

    workflows = nauto.load("examples/search.nauto")
    report = nauto.run(workflows, config=nauto.RunnerConfig(concurrency=4))
    print(report.passed, report.failed)

Async use::

    async with nauto.Runner(nauto.RunnerConfig(concurrency=8)) as runner:
        report = await runner.run(nauto.Job.matrix(workflows, rows))
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from importlib.metadata import PackageNotFoundError, version

from nauto.config import NetworkPolicy, RunnerConfig
from nauto.engine.runner import Runner
from nauto.errors import (
    BrowserCrashedError,
    BrowserLaunchError,
    ConfigError,
    NautoError,
    ParseError,
    PolicyViolationError,
    TemplateError,
)
from nauto.events import EventHandler, RunEvent
from nauto.ir import ACTIONS, Step, Workflow
from nauto.jobs import Job, WorkflowRun
from nauto.parsers import Limits, load, load_rows, loads
from nauto.results import Artifact, JobResult, RunReport, Status, StepResult, WorkflowResult

__all__ = [
    "ACTIONS",
    "Artifact",
    "BrowserCrashedError",
    "BrowserLaunchError",
    "ConfigError",
    "EventHandler",
    "Job",
    "JobResult",
    "Limits",
    "NautoError",
    "NetworkPolicy",
    "ParseError",
    "PolicyViolationError",
    "RunEvent",
    "RunReport",
    "Runner",
    "RunnerConfig",
    "Status",
    "Step",
    "StepResult",
    "TemplateError",
    "Workflow",
    "WorkflowResult",
    "WorkflowRun",
    "__version__",
    "load",
    "load_rows",
    "loads",
    "run",
]

try:
    __version__ = version("nauto")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0+unknown"

logging.getLogger("nauto").addHandler(logging.NullHandler())


def run(
    jobs: Iterable[Job | Workflow],
    *,
    config: RunnerConfig | None = None,
    fail_fast: bool = False,
    on_event: EventHandler | None = None,
) -> RunReport:
    """Synchronously run workflows or jobs and return the report.

    Starts browsers, runs everything with the configured concurrency and always closes
    the browsers. ``on_event`` receives live :class:`RunEvent` objects (see
    :mod:`nauto.events`). Inside async code use :class:`Runner` instead.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "nauto.run() cannot be called from a running event loop; "
            "use 'async with nauto.Runner(...) as runner: await runner.run(...)'"
        )
    return asyncio.run(Runner(config, on_event=on_event).run(jobs, fail_fast=fail_fast))
