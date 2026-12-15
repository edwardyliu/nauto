"""Runs Python tasks inside the runner's jobs.

For a :class:`~nauto.jobs.TaskRun` the runner hands the job's isolated session to
:class:`TaskExecutor`, which:

1. checks and converts the run's inputs (:meth:`~nauto.scripting.task.Task.bind`);
2. wraps the session in the automation API and makes the job's
   :class:`~nauto.automation.context.RunContext` current (``nauto.log``, ``nauto.secret``);
3. calls the task: ``async def`` tasks on the event loop with an ``AsyncPage``; plain
   functions in a **worker thread** with a synchronous ``Page`` whose calls are bridged to
   the loop, so one loop still drives every browser while scripts read like ordinary
   code;
4. converts the return value to JSON-compatible data, or records the exception (a short
   message plus the script's part of the traceback, written to the job's log) and saves
   a failure screenshot.

Cancellation (job timeout, Ctrl+C, fail-fast) sets the context's cancelled flag: a
synchronous task stops with :class:`~nauto.errors.TaskCancelledError` at its next browser
call. A task stuck in pure Python cannot be interrupted; its daemon thread is abandoned
when the job ends (the job service runs tasks in a separate process it can kill).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from pydantic_core import to_jsonable_python

from nauto.automation.bridge import Bridge
from nauto.automation.context import RunContext
from nauto.automation.sync import Page
from nauto.config import RunnerConfig
from nauto.engine.backend import Session
from nauto.engine.executor import JobState, describe_error
from nauto.engine.network import NetworkGuard
from nauto.engine.redact import Redactor
from nauto.errors import InputError, TaskCancelledError
from nauto.jobs import Job, TaskRun
from nauto.results import Status, WorkflowResult
from nauto.scripting.secrets import registered

__all__ = ["TaskExecutor", "TaskRecorder", "jsonable", "script_traceback"]

logger = logging.getLogger("nauto.tasks")

_MAX_TRACEBACK: Final = 6_000
_FAILURE_SHOT_TIMEOUT: Final = 10.0
_INTERNAL: Final = (
    str(Path(__file__).resolve().parents[1]),  # the nauto package
    *(
        str(Path(module.__file__).resolve().parent)
        for module in (asyncio, threading)
        if module.__file__ is not None
    ),
)


def _internal(filename: str) -> bool:
    try:
        resolved = str(Path(filename).resolve())
    except (OSError, ValueError):
        return False
    return resolved.startswith(_INTERNAL) or "playwright" in Path(resolved).parts


def script_traceback(exc: BaseException) -> str:
    """The traceback of ``exc`` without nauto's, Playwright's and asyncio's frames."""
    report = traceback.TracebackException.from_exception(exc)
    pending: list[traceback.TracebackException] = [report]
    while pending:
        current = pending.pop()
        current.stack = traceback.StackSummary.from_list(
            [frame for frame in current.stack if not _internal(frame.filename)]
        )
        pending.extend(
            linked for linked in (current.__cause__, current.__context__) if linked is not None
        )
    text = "".join(report.format()).rstrip()
    return text if len(text) <= _MAX_TRACEBACK else "…" + text[-_MAX_TRACEBACK:]


def _describe(exc: BaseException) -> str:
    """``Type: message (script.py:12)`` for a task's exception."""
    message = describe_error(exc)
    where = ""
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if not _internal(f.filename)]
    if frames:
        where = f" ({Path(frames[-1].filename).name}:{frames[-1].lineno})"
    kind = type(exc).__name__
    return f"{kind}: {message}{where}" if not message.startswith(kind) else message + where


def _redact_tree(value: Any, redact: Redactor) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_tree(item, redact) for item in value]
    if isinstance(value, dict):
        return {redact(str(key)): _redact_tree(item, redact) for key, item in value.items()}
    return value


def jsonable(value: Any, redact: Redactor | None = None) -> Any:
    """A task's return value as JSON-compatible data, secrets masked."""
    data = to_jsonable_python(value, serialize_unknown=True, bytes_mode="base64")
    return _redact_tree(data, redact) if redact else data


class TaskRecorder:
    """Collects one task run's outcome; partial results survive cancellation."""

    def __init__(self, run: TaskRun) -> None:
        self.run = run
        self.context: RunContext | None = None
        self.started = time.perf_counter()
        self.value: Any = None
        self.error: str | None = None
        self.traceback: str | None = None
        self.finished = False

    @property
    def failed(self) -> bool:
        return self.error is not None

    def result(self, *, interrupted: str | None = None) -> WorkflowResult:
        failed = self.failed or interrupted is not None or not self.finished
        steps = tuple(self.context.steps) if self.context is not None else ()
        outputs = tuple(self.context.outputs) if self.context is not None else ()
        return WorkflowResult(
            name=self.run.name,
            status=Status.FAILED if failed else Status.PASSED,
            duration_ms=round((time.perf_counter() - self.started) * 1000, 1),
            steps=steps,
            outputs=outputs,
        )


class TaskExecutor:
    """Calls a job's task with the job's browser session."""

    def __init__(self, config: RunnerConfig, guard: NetworkGuard) -> None:
        self._config = config
        self._guard = guard

    async def run(
        self, run: TaskRun, session: Session, state: JobState, recorder: TaskRecorder, *, job: Job
    ) -> None:
        task = run.task
        context = RunContext(
            config=self._config,
            name=task.name,
            artifacts=state.artifacts,
            redact=state.redact,
            events=state.events,
            guard=self._guard,
            secrets=dict(job.secrets),
        )
        for value in registered():
            context.add_secret(value)
        context.bind(asyncio.get_running_loop())
        recorder.context = context
        await state.events("workflow_started", workflow=task.name, env=None, steps=None)
        try:
            inputs = task.bind(run.inputs)
        except InputError as exc:
            recorder.error = state.redact(str(exc))
            context.note("error", recorder.error)
            await self._wrap_up(context, state)
            return
        browser = session.automation(context)
        token = context.activate()
        try:
            if task.is_async:
                value = await task.function(browser.page, **inputs)
            else:
                page = Page(browser.page, Bridge(context.loop, context.cancelled))
                value = await self._in_thread(task.function, page, inputs, context)
            recorder.value = jsonable(value, state.redact)
            recorder.finished = True
        except TaskCancelledError:
            raise asyncio.CancelledError from None
        except asyncio.CancelledError:
            context.cancelled.set()
            raise
        except Exception as exc:  # noqa: BLE001 - the script failed; record why
            await self._failed(exc, recorder, context, browser)
        except SystemExit as exc:
            await self._failed(
                RuntimeError(f"the task called sys.exit({exc.code!r})"), recorder, context, browser
            )
        finally:
            RunContext.deactivate(token)
            await self._wrap_up(context, state)

    async def _failed(
        self, exc: BaseException, recorder: TaskRecorder, context: RunContext, browser: Any
    ) -> None:
        recorder.error = context.redact(_describe(exc))
        recorder.traceback = context.redact(script_traceback(exc))
        context.note("error", recorder.traceback)
        if self._config.screenshot_on_failure:
            await self._failure_screenshot(context, browser)

    async def _failure_screenshot(self, context: RunContext, browser: Any) -> None:
        try:
            async with asyncio.timeout(_FAILURE_SHOT_TIMEOUT):
                page = browser.page.playwright_page
                data = await page.screenshot(type="png", timeout=5_000)
                await context.save(
                    name=f"failure-{context.name}",
                    kind="screenshot",
                    data=data,
                    media_type="image/png",
                    extension="png",
                )
        except Exception as exc:  # noqa: BLE001 - best effort; the page may be gone
            logger.debug("failure screenshot skipped: %s", describe_error(exc))

    @staticmethod
    async def _wrap_up(context: RunContext, state: JobState) -> None:
        await context.drain()
        state.outputs.extend(context.outputs)
        state.saved.extend(context.saved)

    @staticmethod
    async def _in_thread(
        function: Callable[..., Any], page: Page, inputs: Mapping[str, object], context: RunContext
    ) -> Any:
        """Call a synchronous task in a daemon thread and wait for it on the loop."""
        loop = asyncio.get_running_loop()
        done: asyncio.Future[Any] = loop.create_future()
        copied = contextvars.copy_context()

        def settle(error: BaseException | None, value: Any) -> None:
            if done.done():
                return
            if error is None:
                done.set_result(value)
            else:
                done.set_exception(error)

        def target() -> None:
            try:
                value = copied.run(function, page, **inputs)
            except BaseException as exc:  # noqa: BLE001 - handed to the loop
                outcome: tuple[BaseException | None, Any] = (exc, None)
            else:
                outcome = (None, value)
            with contextlib.suppress(RuntimeError):  # the loop is gone: the job was abandoned
                loop.call_soon_threadsafe(settle, *outcome)

        thread = threading.Thread(target=target, name=f"nauto-task-{context.name}", daemon=True)
        thread.start()
        try:
            return await done
        except asyncio.CancelledError:
            context.cancelled.set()
            raise
