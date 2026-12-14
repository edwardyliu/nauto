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

from nauto.api.aio import (
    AsyncBrowser,
    AsyncElement,
    AsyncFrame,
    AsyncPage,
    Response,
    each,
)
from nauto.api.expect import expect
from nauto.api.sync import Browser, Element, Frame, Page
from nauto.core.capabilities import Capabilities, Capability
from nauto.core.config import NetworkPolicy, RunnerConfig
from nauto.core.errors import (
    ActionError,
    BrowserCrashedError,
    BrowserLaunchError,
    CheckError,
    ConfigError,
    ErrorCode,
    InputError,
    NautoError,
    ParseError,
    PolicyViolationError,
    ScriptError,
    SessionError,
    TaskCancelledError,
    TaskFailedError,
    TemplateError,
    TimeoutError,
    UnsupportedError,
)
from nauto.core.events import EventHandler, RunEvent
from nauto.core.locators import Locator
from nauto.core.results import Artifact, JobResult, RunReport, Status, StepResult, WorkflowResult
from nauto.core.specs import BrowserSpec
from nauto.engine.jobs import Job, TaskRun, WorkflowRun
from nauto.engine.manager import ManagedSession, SessionManager
from nauto.engine.runner import Runner
from nauto.engine.standalone import async_browser, browser, connect
from nauto.scripting.loader import load_script
from nauto.scripting.local import ensure_no_running_loop, run_task
from nauto.scripting.log import log
from nauto.scripting.secrets import secret
from nauto.scripting.task import Task, task
from nauto.workflows.ir import ACTIONS, Step, Workflow
from nauto.workflows.parsers import Limits, load, load_rows, loads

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
    "BrowserSpec",
    "Capabilities",
    "Capability",
    "CheckError",
    "ConfigError",
    "Element",
    "ErrorCode",
    "EventHandler",
    "Frame",
    "InputError",
    "Job",
    "JobResult",
    "Limits",
    "Locator",
    "ManagedSession",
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
    "SessionError",
    "SessionManager",
    "Status",
    "Step",
    "StepResult",
    "Task",
    "TaskCancelledError",
    "TaskFailedError",
    "TaskRun",
    "TemplateError",
    "TimeoutError",
    "UnsupportedError",
    "Workflow",
    "WorkflowResult",
    "WorkflowRun",
    "__version__",
    "async_browser",
    "browser",
    "connect",
    "each",
    "expect",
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
    browsers: Sequence[BrowserSpec | str] | None = None,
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
    browsers: Sequence[BrowserSpec | str] | None = None,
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
    browsers: Sequence[BrowserSpec | str] | None = None,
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

    ``browsers`` runs everything in each browser (``["chrome", "firefox", "webkit"]``);
    results then say which browser each run used (``JobResult.browser``) and job names end
    in ``@<browser>``.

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
            browsers=browsers,
            **settings,
        )
    if rows is not None or inputs is not None or settings:
        raise TypeError("rows, inputs and runner settings apply to tasks; pass config=")
    ensure_no_running_loop("nauto.run()")
    runner = Runner(config, on_event=on_event)
    jobs: list[Job | Workflow] = list(target)
    if browsers:
        jobs = list(
            Job.across([item if isinstance(item, Job) else Job.of(item) for item in jobs], browsers)
        )
    return asyncio.run(runner.run(jobs, fail_fast=fail_fast))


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
