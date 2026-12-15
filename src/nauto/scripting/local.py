"""Running tasks locally: the engine behind :func:`nauto.run` for tasks."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from nauto.core.config import RunnerConfig, local_config
from nauto.core.events import EventHandler
from nauto.core.results import RunReport
from nauto.core.specs import BrowserSpec
from nauto.engine.jobs import Job
from nauto.engine.runner import Runner
from nauto.scripting.task import Task

__all__ = ["ensure_no_running_loop", "run_task", "task_jobs"]


def ensure_no_running_loop(name: str) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(
        f"{name} cannot be called from a running event loop; use "
        "'async with nauto.Runner(...) as runner: await runner.run(...)' instead"
    )


def task_jobs(
    task: Task[..., Any],
    rows: Mapping[str, object] | Iterable[Mapping[str, object]] | None,
    *,
    inputs: Mapping[str, object] | None = None,
    secrets: Mapping[str, str] | None = None,
) -> list[Job]:
    """Jobs for ``task``: one per row (a single mapping is one run), inputs checked first
    so a typo fails before any browser starts."""
    if rows is None:
        table: list[Mapping[str, object]] = [{}]
    elif isinstance(rows, Mapping):
        table = [rows]
    else:
        table = list(rows) or [{}]
    base = dict(inputs or {})
    for row in table:
        task.bind({**base, **row})
    return Job.task_matrix(task, table, inputs=base, secrets=secrets)


def run_task(
    task: Task[..., Any],
    rows: Mapping[str, object] | Iterable[Mapping[str, object]] | None = None,
    *,
    inputs: Mapping[str, object] | None = None,
    parallel: int | None = None,
    headless: bool | None = None,
    fail_fast: bool = False,
    secrets: Mapping[str, str] | None = None,
    config: RunnerConfig | None = None,
    on_event: EventHandler | None = None,
    browsers: Sequence[BrowserSpec | str] | None = None,
    **settings: Any,
) -> RunReport:
    """Run ``task`` once per row (and per browser) and wait for every run (see
    :func:`nauto.run`)."""
    ensure_no_running_loop("nauto.run()")
    jobs = task_jobs(task, rows, inputs=inputs, secrets=secrets)
    if browsers:
        jobs = Job.across(jobs, browsers)
    resolved = local_config(base=config, headless=headless, concurrency=parallel, **settings)
    return asyncio.run(Runner(resolved, on_event=on_event).run(jobs, fail_fast=fail_fast))
