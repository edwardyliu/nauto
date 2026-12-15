"""The sync bridge: calling coroutines on the browser's loop from other threads."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator

import pytest

from nauto.api.bridge import Bridge, LoopThread
from nauto.core.errors import TaskCancelledError
from nauto.core.errors import TimeoutError as NautoTimeoutError


@pytest.fixture
def loop_thread() -> Iterator[LoopThread]:
    thread = LoopThread()
    yield thread
    thread.stop()


async def _double(value: int) -> int:
    await asyncio.sleep(0)
    return value * 2


async def _timeout() -> None:
    raise NautoTimeoutError("click #a: timed out after 1s")


def test_runs_coroutines_and_functions_on_the_loop(loop_thread: LoopThread) -> None:
    bridge = Bridge(loop_thread.loop)
    assert bridge.run(_double(21)) == 42
    assert bridge.call(threading.current_thread) is not threading.current_thread()


def test_exceptions_propagate_even_timeouts(loop_thread: LoopThread) -> None:
    bridge = Bridge(loop_thread.loop)
    with pytest.raises(NautoTimeoutError, match="timed out after 1s"):
        bridge.run(_timeout())
    with pytest.raises(ZeroDivisionError):
        bridge.call(lambda: 1 / 0)


def test_cancellation_stops_waiting_and_refuses_new_calls(loop_thread: LoopThread) -> None:
    cancelled = threading.Event()
    bridge = Bridge(loop_thread.loop, cancelled)
    threading.Timer(0.2, cancelled.set).start()
    started = time.monotonic()
    with pytest.raises(TaskCancelledError):
        bridge.run(asyncio.sleep(30))
    assert time.monotonic() - started < 5
    with pytest.raises(TaskCancelledError):
        bridge.run(_double(1))
    with pytest.raises(TaskCancelledError):
        bridge.sleep(1)


def test_failures_after_cancellation_become_cancellations(loop_thread: LoopThread) -> None:
    cancelled = threading.Event()
    bridge = Bridge(loop_thread.loop, cancelled)

    async def fails_once_stopped() -> None:
        cancelled.set()
        raise RuntimeError("target closed")

    with pytest.raises(TaskCancelledError):
        bridge.run(fails_once_stopped())


def test_sync_api_inside_async_code_is_refused() -> None:
    async def misuse() -> None:
        bridge = Bridge(asyncio.get_running_loop())
        with pytest.raises(RuntimeError, match="cannot be used inside async code"):
            bridge.run(_double(1))
        assert bridge.call(lambda: 7) == 7  # plain reads are fine on the loop thread

    asyncio.run(misuse())


def test_loop_thread_cleans_up() -> None:
    thread = LoopThread()
    Bridge(thread.loop).run(_double(1))
    thread.stop()
    assert thread.loop.is_closed()
    thread.stop()  # idempotent
