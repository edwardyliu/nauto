"""Per-run state shared by the automation API.

A :class:`RunContext` belongs to one job (or one standalone :func:`nauto.browser`
session). Every :class:`~nauto.automation.aio.AsyncPage`, ``AsyncElement`` and
``AsyncBrowser`` of that run holds it and uses it to:

* record browser **actions as steps** (``step_started``/``step_finished`` run events and
  :class:`~nauto.results.StepResult` objects), see :func:`action`;
* turn Playwright exceptions into nauto's (:class:`~nauto.errors.ActionError`,
  :class:`~nauto.errors.TimeoutError`, :class:`~nauto.errors.CheckError`) with short,
  redacted messages;
* write **logs** (``nauto.log``) and save **artifacts**;
* redact **secrets** from everything it reports;
* know whether the run was **cancelled**, so a synchronous task stops at its next action.

The context of the job whose task is running is available through :func:`current`
(a context variable, so it follows the task into its worker thread).
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any, Concatenate, Final, ParamSpec, Protocol, TypeVar

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from nauto.config import RunnerConfig
from nauto.engine.artifacts import ArtifactStore
from nauto.engine.executor import describe_error
from nauto.engine.network import NetworkGuard
from nauto.engine.redact import Redactor
from nauto.errors import ActionError, CheckError, NautoError
from nauto.errors import TimeoutError as NautoTimeoutError
from nauto.events import JobEvents
from nauto.results import Artifact, ArtifactKind, Status, StepResult

__all__ = ["LogLevel", "RunContext", "action", "current", "translate_error"]

logger = logging.getLogger("nauto.automation")
script_logger = logging.getLogger("nauto.script")

T = TypeVar("T")
P = ParamSpec("P")

LogLevel = str
MAX_RECORDED_STEPS: Final = 2_000
"""Steps kept per run in results (the most recent ones); events cover every step."""
MAX_LABEL: Final = 200
MAX_ERROR: Final = 2_000
_LEVELS: Final = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}

_CURRENT: contextvars.ContextVar[RunContext | None] = contextvars.ContextVar(
    "nauto_run_context", default=None
)
_IN_STEP: contextvars.ContextVar[bool] = contextvars.ContextVar("nauto_in_step", default=False)


def current() -> RunContext | None:
    """The context of the run whose task is executing here, if any."""
    return _CURRENT.get()


_API_PREFIX: Final = re.compile(
    r"^(?:Locator|Page|Frame|ElementHandle|BrowserContext|Browser|APIRequestContext|Keyboard"
    r"|Mouse|Download|Route)\.\w+: "
)
_TIMEOUT: Final = re.compile(r"^Timeout (\d+(?:\.\d+)?)ms exceeded\.?")


def _playwright_message(exc: BaseException) -> str:
    """A Playwright error's first line, without its ``Locator.click:`` prefix."""
    text = _API_PREFIX.sub("", describe_error(exc))
    match = _TIMEOUT.match(text)
    if match:
        seconds = float(match[1]) / 1000
        text = f"timed out after {seconds:g}s" + text[match.end() :]
    return text


def translate_error(exc: BaseException, where: str) -> BaseException:
    """Map a Playwright exception to nauto's; anything else is returned unchanged."""
    if not isinstance(exc, Exception) or isinstance(exc, NautoError):
        return exc
    if isinstance(exc, PlaywrightTimeoutError):
        return NautoTimeoutError(f"{where}: {_playwright_message(exc)}")
    if isinstance(exc, AssertionError):  # raised by Playwright's expect()
        return CheckError(f"{where}: {_playwright_message(exc)}")
    if isinstance(exc, PlaywrightError):
        return ActionError(f"{where}: {_playwright_message(exc)}")
    return exc


def _short(label: str | None) -> str | None:
    if label is None:
        return None
    text = " ".join(label.split())
    return text if len(text) <= MAX_LABEL else text[: MAX_LABEL - 1] + "…"


class RunContext:
    """State of one run: configuration, events, artifacts, secrets and recorded steps."""

    def __init__(
        self,
        *,
        config: RunnerConfig,
        name: str,
        artifacts: ArtifactStore,
        redact: Redactor | None = None,
        events: JobEvents | None = None,
        guard: NetworkGuard | None = None,
        secrets: dict[str, str] | None = None,
    ) -> None:
        self.config = config
        self.name = name
        """Name reported as the ``workflow`` of step events (the task's name)."""
        self.artifacts = artifacts
        self.redact = redact if redact is not None else Redactor()
        self.events = events if events is not None else JobEvents.disabled()
        self.guard = guard if guard is not None else NetworkGuard(config.network)
        self.secrets: dict[str, str] = dict(secrets or {})
        """Secrets given to the job (``nauto.secret()`` looks here before the environment)."""
        self.cancelled = threading.Event()
        """Set when the job is stopped; synchronous tasks then stop at their next action."""
        self.steps: deque[StepResult] = deque(maxlen=MAX_RECORDED_STEPS)
        self.outputs: list[str] = []
        self.saved: list[Artifact] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._index = 0
        self._lock = threading.Lock()
        self._pending: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------ binding
    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None:
            raise RuntimeError("the run context is not bound to an event loop")
        return self._loop

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Attach the event loop that drives this run's browser."""
        self._loop = loop

    def activate(self) -> contextvars.Token[RunContext | None]:
        """Make this the :func:`current` context (until the token is reset)."""
        return _CURRENT.set(self)

    @staticmethod
    def deactivate(token: contextvars.Token[RunContext | None]) -> None:
        _CURRENT.reset(token)

    # ------------------------------------------------------------ steps
    @property
    def step_count(self) -> int:
        return self._index

    def _next_index(self) -> int:
        with self._lock:
            index = self._index
            self._index += 1
            return index

    async def step(
        self,
        action: str,
        label: str | None,
        operation: Callable[P, Awaitable[T]],
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Run ``operation`` as one recorded step (nested calls are not recorded again)."""
        if _IN_STEP.get():
            return await operation(*args, **kwargs)
        token = _IN_STEP.set(True)
        try:
            return await self._recorded(action, label, operation, *args, **kwargs)
        finally:
            _IN_STEP.reset(token)

    async def _recorded(
        self,
        action: str,
        label: str | None,
        operation: Callable[P, Awaitable[T]],
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        index = self._next_index()
        shown = _short(self.redact.optional(label))
        await self.events(
            "step_started", workflow=self.name, step=index, action=action, label=shown
        )
        started = time.perf_counter()
        try:
            result = await operation(*args, **kwargs)
        except asyncio.CancelledError:
            self._record(index, action, shown, Status.FAILED, started, "interrupted")
            raise
        except BaseException as exc:
            where = f"{action} {shown}" if shown else action
            error = translate_error(exc, where)
            if isinstance(error, NautoError):
                message = self.redact(str(error))[:MAX_ERROR]
                if message != str(error):
                    error = type(error)(message)  # never let a secret escape in the message
            else:
                message = self.redact(describe_error(error))
            self._record(index, action, shown, Status.FAILED, started, message)
            await self._finished(index, action, shown, Status.FAILED, started, message)
            if error is exc:
                raise
            raise error from None
        self._record(index, action, shown, Status.PASSED, started, None)
        await self._finished(index, action, shown, Status.PASSED, started, None)
        return result

    async def record_step(
        self, action: str, label: str | None, duration_ms: float, error: str | None
    ) -> None:
        """Record a step that ran outside :meth:`step` (in a script's thread)."""
        index = self._next_index()
        shown = _short(self.redact.optional(label))
        message = self.redact.optional(error)
        status = Status.PASSED if error is None else Status.FAILED
        started = time.perf_counter() - duration_ms / 1000
        await self.events(
            "step_started", workflow=self.name, step=index, action=action, label=shown
        )
        self._record(index, action, shown, status, started, message)
        await self._finished(index, action, shown, status, started, message)

    def _record(
        self,
        index: int,
        action: str,
        label: str | None,
        status: Status,
        started: float,
        error: str | None,
    ) -> None:
        self.steps.append(
            StepResult(
                index=index,
                action=action,
                label=label,
                status=status,
                attempts=1,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
                error=error,
            )
        )

    async def _finished(
        self,
        index: int,
        action: str,
        label: str | None,
        status: Status,
        started: float,
        error: str | None,
    ) -> None:
        await self.events(
            "step_finished",
            workflow=self.name,
            step=index,
            action=action,
            label=label,
            status=status.value,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            attempts=1,
            error=error,
        )

    # ------------------------------------------------------------ logs
    def log(self, level: LogLevel, message: object) -> str:
        """Record a log line from the script (thread-safe); it also becomes one of the
        job's ``outputs``. Returns the redacted text."""
        text = self.note(level, message)
        self.outputs.append(text)
        return text

    def note(self, level: LogLevel, message: object) -> str:
        """Add a line to the job's log without making it an output (thread-safe)."""
        if level not in _LEVELS:
            raise ValueError(f"unknown log level {level!r}; use debug, info, warning or error")
        text = self.redact(str(message))
        script_logger.log(
            _LEVELS[level], "%s", text, extra={"nauto": {"job": self.events.job_id or None}}
        )
        self._emit_soon("log", workflow=self.name, step=None, level=level, message=text)
        return text

    def _emit_soon(self, kind: Any, **data: object) -> None:
        """Emit an event from any thread without waiting for it."""
        if not self.events.enabled or self._loop is None or self._loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._spawn(kind, data)
        else:
            self._loop.call_soon_threadsafe(self._spawn, kind, data)

    def _spawn(self, kind: Any, data: dict[str, Any]) -> None:
        emit: Any = self.events
        task = asyncio.ensure_future(emit(kind, **data))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def drain(self) -> None:
        """Wait for events emitted with :meth:`log` (also from other threads)."""
        while True:
            # Yield first: call_soon_threadsafe() spawns and done-callbacks run on the loop
            # (gather() over finished tasks completes without yielding to it).
            await asyncio.sleep(0)
            pending = [task for task in self._pending if not task.done()]
            if not pending:
                return
            await asyncio.gather(*pending, return_exceptions=True)

    # ------------------------------------------------------------ artifacts
    async def save(
        self, *, name: str, kind: ArtifactKind, data: bytes, media_type: str, extension: str
    ) -> Artifact:
        """Save bytes as an artifact of this run and announce it."""
        artifact = await self.artifacts.save(
            name=name, kind=kind, data=data, media_type=media_type, extension=extension
        )
        await self.add_artifact(artifact)
        return artifact

    async def add_artifact(self, artifact: Artifact) -> None:
        """Record an artifact written elsewhere (downloads, traces)."""
        self.saved.append(artifact)
        await self.events("artifact", name=artifact.name, type=artifact.kind, size=artifact.size)

    # ------------------------------------------------------------ secrets
    def add_secret(self, value: str) -> None:
        self.redact.add(value)


class _Recorded(Protocol):
    """What :func:`action` needs from the object whose method it wraps."""

    @property
    def _ctx(self) -> RunContext: ...

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None: ...


S = TypeVar("S", bound=_Recorded)


def action(
    name: str | None = None,
) -> Callable[
    [Callable[Concatenate[S, P], Awaitable[T]]], Callable[Concatenate[S, P], Coroutine[Any, Any, T]]
]:
    """Record every call of the decorated coroutine method as a step named ``name``.

    The step label comes from the object (``_step_label``): the selector, URL or element
    description, never a typed or filled value.
    """

    def decorate(
        method: Callable[Concatenate[S, P], Awaitable[T]],
    ) -> Callable[Concatenate[S, P], Coroutine[Any, Any, T]]:
        step_name = name or method.__name__

        @functools.wraps(method)
        async def wrapper(self: S, /, *args: P.args, **kwargs: P.kwargs) -> T:
            return await self._ctx.step(
                step_name, self._step_label(args, kwargs), method, self, *args, **kwargs
            )

        return wrapper

    return decorate
