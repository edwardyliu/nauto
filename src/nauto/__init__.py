"""nauto: browser automation in plain Python, from one script on your laptop to many
browsers in parallel on a cluster.

Write a task::

    import nauto

    @nauto.task
    def search(page: nauto.Page, query: str = "playwright") -> list[str]:
        page.goto("https://duckduckgo.com/html/")
        page.fill("input[name=q]", query)
        page.press("input[name=q]", "Enter")
        return page.texts(".result__title")

    if __name__ == "__main__":
        nauto.main()          # python search.py --var query=nauto

Run it: ``python search.py`` or ``nauto run search.py`` (a browser window opens), from
Python with ``nauto.run(search, {"query": "nauto"})`` (one dict per run: pass a list to
run many in parallel), or on the job service, unchanged, with ``nauto submit search.py``.

Outside tasks, ``with nauto.browser() as browser:`` opens a session directly. JSON, XML
and CSV workflows (``nauto.load``) and the async :class:`Runner` remain available.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Iterable, Mapping, Sequence
from importlib.metadata import PackageNotFoundError, version
from typing import Any, NoReturn, overload

from nauto.automation.aio import (
    AsyncBrowser,
    AsyncElement,
    AsyncFrame,
    AsyncPage,
    Response,
    each,
)
from nauto.automation.standalone import async_browser, browser
from nauto.automation.sync import Browser, Element, Frame, Page
from nauto.config import NetworkPolicy, RunnerConfig
from nauto.engine.runner import Runner
from nauto.errors import (
    ActionError,
    BrowserCrashedError,
    BrowserLaunchError,
    CheckError,
    ConfigError,
    InputError,
    NautoError,
    ParseError,
    PolicyViolationError,
    ScriptError,
    TaskCancelledError,
    TaskFailedError,
    TemplateError,
    TimeoutError,
)
from nauto.events import EventHandler, RunEvent
from nauto.ir import ACTIONS, Step, Workflow
from nauto.jobs import Job, TaskRun, WorkflowRun
from nauto.parsers import Limits, load, load_rows, loads
from nauto.results import Artifact, JobResult, RunReport, Status, StepResult, WorkflowResult
from nauto.scripting.loader import load_script
from nauto.scripting.local import ensure_no_running_loop, run_task
from nauto.scripting.log import log
from nauto.scripting.secrets import secret
from nauto.scripting.task import Task, task

__all__ = [
    "ACTIONS",
    "ActionError",
    "Artifact",
    "AsyncBrowser",
    "AsyncElement",
    "AsyncFrame",
    "AsyncPage",
    "Browser",
    "BrowserCrashedError",
    "BrowserLaunchError",
    "CheckError",
    "ConfigError",
    "Element",
    "EventHandler",
    "Frame",
    "InputError",
    "Job",
    "JobResult",
    "Limits",
    "NautoError",
    "NetworkPolicy",
    "Page",
    "ParseError",
    "PolicyViolationError",
    "Response",
    "RunEvent",
    "RunReport",
    "Runner",
    "RunnerConfig",
    "ScriptError",
    "Status",
    "Step",
    "StepResult",
    "Task",
    "TaskCancelledError",
    "TaskFailedError",
    "TaskRun",
    "TemplateError",
    "TimeoutError",
    "Workflow",
    "WorkflowResult",
    "WorkflowRun",
    "__version__",
    "async_browser",
    "browser",
    "each",
    "load",
    "load_rows",
    "load_script",
    "loads",
    "log",
    "main",
    "run",
    "secret",
    "task",
]

try:
    __version__ = version("nauto")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0+unknown"

logging.getLogger("nauto").addHandler(logging.NullHandler())


@overload
def run(
    target: Task[..., Any],
    rows: Mapping[str, object] | Iterable[Mapping[str, object]] | None = None,
    /,
    *,
    inputs: Mapping[str, object] | None = None,
    parallel: int | None = None,
    headless: bool | None = None,
    fail_fast: bool = False,
    secrets: Mapping[str, str] | None = None,
    config: RunnerConfig | None = None,
    on_event: EventHandler | None = None,
    **settings: Any,
) -> RunReport: ...


@overload
def run(
    target: Iterable[Job | Workflow],
    /,
    *,
    config: RunnerConfig | None = None,
    fail_fast: bool = False,
    on_event: EventHandler | None = None,
) -> RunReport: ...


def run(
    target: Task[..., Any] | Iterable[Job | Workflow],
    rows: Mapping[str, object] | Iterable[Mapping[str, object]] | None = None,
    /,
    *,
    inputs: Mapping[str, object] | None = None,
    parallel: int | None = None,
    headless: bool | None = None,
    fail_fast: bool = False,
    secrets: Mapping[str, str] | None = None,
    config: RunnerConfig | None = None,
    on_event: EventHandler | None = None,
    **settings: Any,
) -> RunReport:
    """Run a task (or workflows) locally, wait for everything and return the report.

    **A task**: ``rows`` is one dict of inputs (a single run) or a list of dicts (one
    run per row, ``parallel`` at a time), merged over ``inputs``. The browser is visible
    unless ``headless`` (hidden in CI and on Linux without a display); other
    :class:`RunnerConfig` fields can be passed by keyword (``slow_mo=200``,
    ``trace="on"``) or as ``config``. ``report.value`` is what a single run returned and
    ``report.values`` what each run returned::

        greeting = nauto.run(sign_up, {"name": "Ada"}).value
        report = nauto.run(sign_up, [{"name": "Ada"}, {"name": "Alan"}], parallel=2)

    **Workflows or jobs** (from :func:`load`, :class:`Job`): run with ``config``
    (default :class:`RunnerConfig`, headless) as before.

    ``on_event`` receives live :class:`RunEvent` objects. Inside async code use
    :class:`Runner` instead.
    """
    if isinstance(target, Task):
        return run_task(
            target,
            rows,
            inputs=inputs,
            parallel=parallel,
            headless=headless,
            fail_fast=fail_fast,
            secrets=secrets,
            config=config,
            on_event=on_event,
            **settings,
        )
    if rows is not None or inputs is not None or settings:
        raise TypeError("rows, inputs and runner settings apply to tasks; pass config=")
    ensure_no_running_loop("nauto.run()")
    runner = Runner(config, on_event=on_event)
    return asyncio.run(runner.run(target, fail_fast=fail_fast))


def main(
    argv: Sequence[str] | None = None, *, tasks: Iterable[Task[..., Any]] | None = None
) -> NoReturn:
    """The command line of the script that calls it, so ``python script.py`` runs it::

        if __name__ == "__main__":
            nauto.main()

    It takes the options of ``nauto run`` (``--task``, ``--var name=value``, ``--data
    rows.csv``, ``-j 4``, ``--headless``, ``--slow-mo 250``, ``--trace on`` ...) and exits
    with ``nauto run``'s status. ``tasks`` defaults to the tasks of ``__main__``.
    """
    from nauto.cli import run_script_tasks
    from nauto.scripting.loader import find_tasks

    if tasks is None:
        found = list(find_tasks(vars(sys.modules["__main__"])).values())
    else:
        found = list(tasks)
    raise SystemExit(run_script_tasks(found, argv))
