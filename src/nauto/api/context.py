"""Per-run state shared by the automation API.

A :class:`RunContext` belongs to one job (or one standalone :func:`nauto.browser`
session). Every :class:`~nauto.api.aio.AsyncPage`, ``AsyncElement`` and
``AsyncBrowser`` of that run holds it and uses it to:

* record browser **actions as steps** (``step_started``/``step_finished`` run events and
  :class:`~nauto.core.results.StepResult` objects), see :func:`action`;
* name the failed action in error messages (drivers already raise nauto's own
  :class:`~nauto.core.errors.ActionError`, :class:`~nauto.core.errors.TimeoutError` and
  :class:`~nauto.core.errors.CheckError`) and keep secrets out of them;
* write **logs** (``nauto.log``) and save **artifacts**;
* redact **secrets** from everything it reports;
* know whether the run was **cancelled**, so a synchronous task stops at its next action.

The context of the job whose task is running is available through :func:`current`
(a context variable, so it follows the task into its worker thread).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import logging
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from typing import Any, Concatenate, Final, ParamSpec, Protocol, TypeVar
from urllib.parse import urljoin, urlsplit

from nauto.core.artifacts import ArtifactStore
from nauto.core.config import RunnerConfig
from nauto.core.errors import ActionError, CheckError, NautoError, describe_error
from nauto.core.events import JobEvents
from nauto.core.network import NetworkGuard
from nauto.core.redact import Redactor
from nauto.core.results import Artifact, ArtifactKind, Status, StepResult

__all__ = ["LogLevel", "RunContext", "action", "current", "locate_error"]

logger = logging.getLogger("nauto.api")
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


def locate_error(exc: BaseException, where: str, label: str | None = None) -> BaseException:
    """Name the action that failed in a browser error (``click #save: timed out after
    5s``), unless the message already does or is the step's ``label`` itself (a
    ``wait_until`` message). Plain assertion errors become :class:`CheckError`; others are
    unchanged."""
    if isinstance(exc, ActionError | CheckError):
        if exc.message.startswith(f"{where}:") or (label and exc.message == label):
            return exc
        return exc.with_message(f"{where}: {exc.message}")
    if isinstance(exc, AssertionError) and not isinstance(exc, NautoError):
        detail = describe_error(exc).removeprefix("assertion failed: ")
        return CheckError(f"{where}: {detail}")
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
        strict: bool | None = None,
        saved: list[Artifact] | None = None,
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
        self.strict = config.strict_selectors if strict is None else strict
        """Whether actions fail when a selector matches several elements (workflows use the
        first match instead)."""
        self.cancelled = threading.Event()
        """Set when the job is stopped; synchronous tasks then stop at their next action."""
        self.steps: deque[StepResult] = deque(maxlen=MAX_RECORDED_STEPS)
        self.outputs: list[str] = []
        self.saved: list[Artifact] = saved if saved is not None else []
        self.recording: list[Any] | None = None
        """Recorded actions (:class:`~nauto.api.recording.RecordedAction`) when the run
        records them, for exporting as a script; ``None`` when it does not."""
        self.browser: Any = None
        """The :class:`~nauto.api.aio.AsyncBrowser` using this context (set by it)."""
        """Artifacts saved by this run (a list shared with the job when given)."""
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

    def resolve_url(self, url: str) -> str:
        """``url`` made absolute against the run's ``base_url`` (if it is relative)."""
        base = self.config.base_url
        if base is None or urlsplit(url).scheme:
            return url
        return urljoin(base, url)

    @staticmethod
    @contextlib.contextmanager
    def unrecorded() -> Iterator[None]:
        """Run API actions without recording them as steps (the workflow executor records
        its own steps)."""
        token = _IN_STEP.set(True)
        try:
            yield
        finally:
            _IN_STEP.reset(token)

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
            error = locate_error(exc, where, shown)
            code = hint = None
            if isinstance(error, NautoError):
                error = self.redact_error(error)
                message = str(error)[:MAX_ERROR]
                code, hint = error.code, error.hint
            else:
                message = self.redact(describe_error(error))
            self._record(index, action, shown, Status.FAILED, started, message, code, hint)
            await self._finished(index, action, shown, Status.FAILED, started, message, code)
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

    def redact_error(self, error: NautoError) -> NautoError:
        """``error`` with secrets masked in its message and hint (a copy if needed)."""
        message = self.redact(error.message)
        hint = self.redact.optional(error.hint)
        if message == error.message and hint == error.hint:
            return error
        clean = error.with_message(message)
        clean.hint = hint
        clean.details = {}  # details may quote the page; drop them rather than leak
        return clean

    def _record(
        self,
        index: int,
        action: str,
        label: str | None,
        status: Status,
        started: float,
        error: str | None,
        code: str | None = None,
        hint: str | None = None,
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
                code=code,
                hint=hint,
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
        code: str | None = None,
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
            code=code,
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

    async def _record(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any: ...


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
            outermost = not _IN_STEP.get()
            result = await self._ctx.step(
                step_name, self._step_label(args, kwargs), method, self, *args, **kwargs
            )
            recording = self._ctx.recording
            if outermost and recording is not None:
                try:
                    recording.append(await self._record(step_name, args, kwargs))
                except Exception as exc:  # noqa: BLE001 - recording never breaks a run
                    logger.debug("could not record %s: %s", step_name, exc)
            return result

        return wrapper

    return decorate
