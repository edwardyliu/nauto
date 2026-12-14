"""Calling the asynchronous API from synchronous code.

The browser is driven by one asyncio event loop. Synchronous scripts run in other
threads: in a worker thread per job when a task runs under the runner, or in the
caller's thread with :func:`nauto.browser` (whose loop runs in a background thread).
:class:`Bridge` submits each call to the loop and waits for the result, so the
synchronous classes in :mod:`nauto.api.sync` are thin wrappers around the
asynchronous ones and behave identically.

While it waits, the bridge also watches the job's *cancelled* flag: when a job is
stopped (timeout, Ctrl+C, fail-fast) the next call (or the one in flight) raises
:class:`~nauto.core.errors.TaskCancelledError` in the task's thread.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import threading
import time
from collections.abc import Callable, Coroutine
from typing import Any, Final, Generic, TypeVar

from nauto.api.aio import AsyncPage
from nauto.core.errors import TaskCancelledError
from nauto.core.errors import TimeoutError as NautoTimeoutError

__all__ = ["Bridge", "LoopThread", "SyncObject", "SyncPageExtras", "unwrap"]

T = TypeVar("T")
ImplT = TypeVar("ImplT")

_POLL: Final = 0.1
"""Seconds between checks of the cancelled flag (and for Ctrl+C) while waiting."""
_SYNC_IN_ASYNC: Final = (
    "the synchronous nauto API cannot be used inside async code (it would block the event "
    "loop); use the async API instead: 'async def' tasks receive an AsyncPage, and "
    "'async with nauto.async_browser()' opens a session"
)


class Bridge:
    """Runs coroutines on the event loop that owns the browser, for other threads."""

    __slots__ = ("_cancelled", "_loop")

    def __init__(
        self, loop: asyncio.AbstractEventLoop, cancelled: threading.Event | None = None
    ) -> None:
        self._loop = loop
        self._cancelled = cancelled

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def _in_loop_thread(self) -> bool:
        try:
            return asyncio.get_running_loop() is self._loop
        except RuntimeError:
            return False

    def _stopped(self) -> bool:
        return self._cancelled is not None and self._cancelled.is_set()

    def run(self, coro: Coroutine[Any, Any, T]) -> T:
        """Run ``coro`` on the loop and return its result (or raise its exception)."""
        if self._in_loop_thread():
            coro.close()
            raise RuntimeError(_SYNC_IN_ASYNC)
        if self._stopped():
            coro.close()
            raise TaskCancelledError("the task was stopped")
        return self._wait(asyncio.run_coroutine_threadsafe(coro, self._loop))

    def call(self, function: Callable[[], T]) -> T:
        """Run a plain function on the loop thread (to read browser state safely)."""
        if self._in_loop_thread():
            return function()
        future: concurrent.futures.Future[T] = concurrent.futures.Future()

        def invoke() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(function())
            except BaseException as exc:  # noqa: BLE001 - handed to the waiting thread
                future.set_exception(exc)

        self._loop.call_soon_threadsafe(invoke)
        return self._wait(future)

    def sleep(self, seconds: float) -> None:
        """Sleep in the calling thread, stopping early if the job is cancelled."""
        deadline = time.monotonic() + max(seconds, 0)
        while True:
            if self._stopped():
                raise TaskCancelledError("the task was stopped")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, _POLL))

    def _wait(self, future: concurrent.futures.Future[T]) -> T:
        try:
            while True:
                try:
                    return future.result(timeout=_POLL)
                except TimeoutError:
                    if future.done():  # the operation itself raised a TimeoutError
                        return future.result()
                    if self._stopped():
                        future.cancel()
                        raise TaskCancelledError("the task was stopped") from None
        except Exception:
            if self._stopped():  # e.g. "target closed" because the job was stopped
                raise TaskCancelledError("the task was stopped") from None
            raise
        except BaseException:  # KeyboardInterrupt in the main thread
            future.cancel()
            raise


class LoopThread:
    """An event loop running in a daemon thread (behind synchronous sessions)."""

    def __init__(self, name: str = "nauto-loop") -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def stop(self, timeout: float = 15.0) -> None:
        """Cancel what is left on the loop, stop it and close it."""
        if self.loop.is_closed():
            return

        async def shutdown() -> None:
            current = asyncio.current_task()
            tasks = [task for task in asyncio.all_tasks() if task is not current]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.loop.shutdown_asyncgens()

        if self._thread.is_alive():
            with contextlib.suppress(Exception):
                asyncio.run_coroutine_threadsafe(shutdown(), self.loop).result(timeout)
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join(timeout)
        if not self._thread.is_alive():
            self.loop.close()


def unwrap(value: Any) -> Any:
    """The asynchronous object behind a synchronous wrapper (other values unchanged)."""
    return value._impl if isinstance(value, SyncObject) else value


class SyncObject(Generic[ImplT]):
    """Base of the generated synchronous classes: an async object plus its bridge."""

    __slots__ = ("_bridge", "_impl")

    def __init__(self, impl: ImplT, bridge: Bridge) -> None:
        self._impl = impl
        self._bridge = bridge

    def __repr__(self) -> str:
        return self._bridge.call(lambda: repr(self._impl))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SyncObject) and other._impl is self._impl

    def __hash__(self) -> int:
        return id(self._impl)


class SyncPageExtras(SyncObject[AsyncPage]):
    """Methods of the synchronous ``Page`` that cannot simply wrap the async ones."""

    __slots__ = ()

    def wait_until(
        self,
        predicate: Callable[[], Any],
        *,
        timeout: float | None = None,
        interval: float = 0.25,
        message: str | None = None,
    ) -> None:
        """Call ``predicate`` every ``interval`` seconds until it returns something true;
        raise :class:`nauto.TimeoutError` (with ``message``) if it never does::

            page.wait_until(lambda: page.count(".row") >= 10, timeout=20)
        """
        context = self._bridge.call(lambda: self._impl._ctx)
        limit = context.config.step_timeout if timeout is None else timeout
        started = time.monotonic()
        error: str | None = None
        try:
            while True:
                if predicate():
                    return
                if time.monotonic() - started >= limit:
                    error = message or f"condition not met within {limit:g}s"
                    raise NautoTimeoutError(error)
                self._bridge.sleep(interval)
        except Exception as exc:
            error = error or f"{type(exc).__name__}: {exc}"
            raise
        finally:
            # The condition runs in this thread (it may call the page), so the step is
            # recorded once it is decided.
            if not self._bridge.loop.is_closed():
                duration = (time.monotonic() - started) * 1000
                with contextlib.suppress(Exception):
                    self._bridge.run(context.record_step("wait_until", message, duration, error))
