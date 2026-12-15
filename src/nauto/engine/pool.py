"""A pool of browser processes ("pods") that host isolated contexts.

* **Lazy, packed launches.** A pod is launched only when no running (or launching) pod has
  spare capacity, so a run uses as few browser processes as its concurrency needs. Pods
  launch concurrently when several are needed at once.
* **Bounded capacity.** Each pod hosts at most ``contexts_per_pod`` leases; callers wait
  for capacity instead of oversubscribing.
* **Recycling.** After ``recycle_after`` leases a pod stops taking work, and its browser is
  closed when the last lease returns; the slot is relaunched on demand. This bounds the
  memory growth long-lived browsers accumulate.
* **Crash handling.** A pod whose browser disconnected (or whose lease was returned as
  unhealthy) is retired immediately; in-flight leases fail on their own and the runner
  retries their jobs.
* **Deterministic shutdown.** :meth:`BrowserPool.close` closes every browser, including
  ones still draining, with a timeout per browser.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import TypeVar

from nauto.core.errors import BrowserLaunchError
from nauto.drivers.base import BrowserHandle

__all__ = ["BrowserPool", "BrowserT", "Lease", "PoolStats"]

BrowserT = TypeVar("BrowserT", bound=BrowserHandle)

logger = logging.getLogger("nauto.pool")


@dataclass
class PoolStats:
    launched: int = 0
    recycled: int = 0
    crashed: int = 0
    peak_active: int = 0


@dataclass(eq=False)
class _Pod[BrowserT: BrowserHandle]:
    browser: BrowserT
    slot: int
    active: int = 0
    served: int = 0
    retiring: bool = False
    dead: bool = False


@dataclass(eq=False)
class _Slot[BrowserT: BrowserHandle]:
    index: int
    pod: _Pod[BrowserT] | None = None
    launch: asyncio.Future[_Pod[BrowserT]] | None = None
    reserved: int = 0


@dataclass(eq=False)
class Lease[BrowserT: BrowserHandle]:
    """Permission to open one context in :attr:`browser` until released."""

    browser: BrowserT
    pod: int
    _pod: _Pod[BrowserT] = field(repr=False)
    healthy: bool = True
    released: bool = False

    def mark_unhealthy(self) -> None:
        """Retire the pod when this lease is released (e.g. after a crash)."""
        self.healthy = False


class BrowserPool[BrowserT: BrowserHandle]:
    def __init__(
        self,
        launch: Callable[[], Awaitable[BrowserT]],
        *,
        pods: int,
        contexts_per_pod: int,
        recycle_after: int | None = None,
        close_timeout: float = 10.0,
    ) -> None:
        if pods < 1 or contexts_per_pod < 1:
            raise ValueError("pods and contexts_per_pod must be at least 1")
        self._launch = launch
        self._capacity = contexts_per_pod
        self._recycle_after = recycle_after
        self._close_timeout = close_timeout
        self._slots = [_Slot[BrowserT](index) for index in range(pods)]
        self._retired: set[_Pod[BrowserT]] = set()
        self._closers: set[asyncio.Task[None]] = set()
        self._cond = asyncio.Condition()
        self._closed = False
        self.stats = PoolStats()

    # ------------------------------------------------------------ public API
    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has been called."""
        return self._closed

    @property
    def active(self) -> int:
        """Leases currently held."""
        pods = [slot.pod for slot in self._slots if slot.pod] + list(self._retired)
        return sum(pod.active for pod in pods)

    @property
    def running(self) -> int:
        """Browser processes currently open (including draining ones)."""
        return sum(1 for slot in self._slots if slot.pod) + len(self._retired)

    @contextlib.asynccontextmanager
    async def lease(self) -> AsyncIterator[Lease[BrowserT]]:
        """Acquire a lease for the duration of the ``async with`` block."""
        lease = await self.acquire()
        try:
            yield lease
        finally:
            await self.release(lease)

    async def acquire(self) -> Lease[BrowserT]:
        """Wait for capacity and return a lease, launching a pod if needed."""
        async with self._cond:
            while True:
                if self._closed:
                    raise BrowserLaunchError("the browser pool is closed")
                pod = self._pick_ready()
                if pod is not None:
                    return self._grant(pod)
                slot = self._pick_launching() or self._start_launch()
                if slot is not None and slot.launch is not None:
                    slot.reserved += 1
                    pending = slot.launch
                    break
                await self._cond.wait()

        # The launch runs in its own task, so cancelling one waiter never cancels the
        # launch other waiters depend on. A cancelled waiter hands its reservation back.
        try:
            pod = await asyncio.shield(pending)
        except asyncio.CancelledError:
            async with self._cond:
                if not pending.done():
                    slot.reserved -= 1
                elif not pending.cancelled() and pending.exception() is None:
                    await self._release_pod(pending.result())
            raise
        lease = Lease(browser=pod.browser, pod=pod.slot, _pod=pod)
        self.stats.peak_active = max(self.stats.peak_active, self.active)
        return lease

    async def release(self, lease: Lease[BrowserT]) -> None:
        """Return a lease; retires the pod if it is unhealthy or due for recycling."""
        if lease.released:
            return
        lease.released = True
        async with self._cond:
            pod = lease._pod
            if not lease.healthy or not pod.browser.is_connected():
                self._retire(pod, crashed=True)
            await self._release_pod(pod)

    async def close(self) -> None:
        """Close every browser. Leases still held become invalid."""
        async with self._cond:
            self._closed = True
            pods = [slot.pod for slot in self._slots if slot.pod] + list(self._retired)
            for slot in self._slots:
                slot.pod = None
            self._retired.clear()
            self._cond.notify_all()
        await asyncio.gather(*(self._close_browser(pod) for pod in pods))
        # In-flight launches notice the pool is closed and close their browser themselves.
        while self._closers:
            await asyncio.gather(*list(self._closers), return_exceptions=True)

    # ------------------------------------------------------------ internals (lock held)
    def _pick_ready(self) -> _Pod[BrowserT] | None:
        candidates: list[_Pod[BrowserT]] = []
        for slot in self._slots:
            pod = slot.pod
            if pod is None:
                continue
            if not pod.browser.is_connected():
                self._retire(pod, crashed=True)
                self._schedule_close_if_idle(pod)
                continue
            if pod.active < self._capacity and not pod.retiring:
                candidates.append(pod)
        return min(candidates, key=lambda pod: pod.active, default=None)

    def _pick_launching(self) -> _Slot[BrowserT] | None:
        for slot in self._slots:
            if slot.launch is not None and slot.reserved < self._capacity:
                return slot
        return None

    def _start_launch(self) -> _Slot[BrowserT] | None:
        """Begin launching a pod in a free slot; ``None`` when every slot is in use."""
        slot = next((s for s in self._slots if s.pod is None and s.launch is None), None)
        if slot is not None:
            slot.launch = asyncio.get_running_loop().create_future()
            slot.reserved = 0
            self._track(asyncio.get_running_loop().create_task(self._launch_into(slot)))
        return slot

    def _track(self, task: asyncio.Task[None]) -> None:
        self._closers.add(task)
        task.add_done_callback(self._closers.discard)

    def _grant(self, pod: _Pod[BrowserT]) -> Lease[BrowserT]:
        pod.active += 1
        pod.served += 1
        if self._recycle_after is not None and pod.served >= self._recycle_after:
            self._retire(pod, crashed=False)
        lease = Lease(browser=pod.browser, pod=pod.slot, _pod=pod)
        self.stats.peak_active = max(self.stats.peak_active, self.active)
        return lease

    def _retire(self, pod: _Pod[BrowserT], *, crashed: bool) -> None:
        """Stop giving out leases on ``pod`` and free its slot for a replacement."""
        if crashed and not pod.dead:
            pod.dead = True
            self.stats.crashed += 1
            logger.warning("browser pod %d disconnected; it will be replaced", pod.slot)
        if pod.retiring:
            return
        pod.retiring = True
        if not crashed:
            self.stats.recycled += 1
            logger.info("recycling browser pod %d after %d jobs", pod.slot, pod.served)
        slot = self._slots[pod.slot]
        if slot.pod is pod:
            slot.pod = None
        self._retired.add(pod)

    async def _release_pod(self, pod: _Pod[BrowserT]) -> None:
        pod.active -= 1
        self._schedule_close_if_idle(pod)
        self._cond.notify_all()

    def _schedule_close_if_idle(self, pod: _Pod[BrowserT]) -> None:
        if pod.retiring and pod.active == 0 and pod in self._retired:
            self._retired.discard(pod)
            self._track(asyncio.get_running_loop().create_task(self._close_browser(pod)))

    # ------------------------------------------------------------ launching (lock not held)
    async def _launch_into(self, slot: _Slot[BrowserT]) -> None:
        future = slot.launch
        if future is None:  # pragma: no cover - set by _start_launch under the lock
            raise RuntimeError("launch future missing")
        try:
            browser = await self._launch()
        except Exception as exc:  # noqa: BLE001 - surfaced to every waiter below
            error = (
                exc
                if isinstance(exc, BrowserLaunchError)
                else BrowserLaunchError(f"could not launch a browser: {exc}")
            )
            async with self._cond:
                slot.launch, slot.reserved = None, 0
                future.set_exception(error)
                future.exception()  # mark as retrieved; waiters re-raise it
                self._cond.notify_all()
            return
        async with self._cond:
            pod = _Pod(browser=browser, slot=slot.index, active=slot.reserved, served=slot.reserved)
            slot.launch, slot.reserved = None, 0
            self.stats.launched += 1
            if self._closed:
                future.set_exception(BrowserLaunchError("the browser pool is closed"))
                future.exception()
                self._track(asyncio.get_running_loop().create_task(self._close_browser(pod)))
            else:
                slot.pod = pod
                if self._recycle_after is not None and pod.served >= self._recycle_after:
                    self._retire(pod, crashed=False)
                future.set_result(pod)
            self._cond.notify_all()

    async def _close_browser(self, pod: _Pod[BrowserT]) -> None:
        try:
            await asyncio.wait_for(pod.browser.close(), timeout=self._close_timeout)
        except Exception as exc:  # noqa: BLE001 - a dead browser may fail to close; nothing to do
            logger.debug("closing browser pod %d failed: %s", pod.slot, exc)
