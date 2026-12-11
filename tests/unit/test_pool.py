from __future__ import annotations

import asyncio

import pytest

from nauto.engine.pool import BrowserPool, Lease
from nauto.errors import BrowserLaunchError
from tests.support import FakeBackend, FakeBrowser


def make_pool(
    backend: FakeBackend, *, pods: int = 2, capacity: int = 2, recycle: int | None = None
) -> BrowserPool[FakeBrowser]:
    return BrowserPool(backend.launch, pods=pods, contexts_per_pod=capacity, recycle_after=recycle)


async def test_lazy_packed_launches() -> None:
    backend = FakeBackend()
    pool = make_pool(backend)
    assert backend.browsers == []
    first, second = await asyncio.gather(pool.acquire(), pool.acquire())
    assert len(backend.browsers) == 1, "two leases fit in one pod"
    assert first.browser is second.browser
    third = await pool.acquire()
    assert len(backend.browsers) == 2
    assert third.browser is not first.browser
    for lease in (first, second, third):
        await pool.release(lease)
    await pool.close()
    assert all(browser.closed for browser in backend.browsers)


async def test_concurrent_acquires_share_one_slow_launch() -> None:
    backend = FakeBackend(launch_delay=0.05)
    pool = make_pool(backend, pods=3, capacity=4)
    leases = await asyncio.gather(*(pool.acquire() for _ in range(4)))
    assert len(backend.browsers) == 1
    assert pool.active == 4
    for lease in leases:
        await pool.release(lease)
    await pool.close()


async def test_waits_for_capacity() -> None:
    pool = make_pool(FakeBackend(), pods=1, capacity=1)
    held = await pool.acquire()
    waiter = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0.02)
    assert not waiter.done()
    await pool.release(held)
    lease = await asyncio.wait_for(waiter, 1)
    assert lease.browser is held.browser
    await pool.release(lease)
    await pool.close()


async def test_recycling_closes_old_browser_and_launches_a_new_one() -> None:
    backend = FakeBackend()
    pool = make_pool(backend, pods=1, capacity=2, recycle=2)
    a = await pool.acquire()
    b = await pool.acquire()  # second lease: pod reaches its quota and retires
    c_task = asyncio.create_task(pool.acquire())
    c = await asyncio.wait_for(c_task, 1)
    assert c.browser is not a.browser, "a retired pod gets no new leases"
    await pool.release(a)
    closed_too_early = a.browser.closed
    assert not closed_too_early
    await pool.release(b)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert a.browser.closed, "closed once its last lease returned"
    assert pool.stats.recycled == 1
    await pool.release(c)
    await pool.close()


async def test_crashed_browser_is_replaced() -> None:
    backend = FakeBackend()
    pool = make_pool(backend, pods=1, capacity=2)
    lease = await pool.acquire()
    lease.browser.connected = False
    lease.mark_unhealthy()
    await pool.release(lease)
    fresh = await pool.acquire()
    assert fresh.browser is not lease.browser
    assert pool.stats.crashed == 1
    assert len(backend.browsers) == 2
    await pool.release(fresh)
    await pool.close()


async def test_disconnected_pod_is_detected_on_acquire() -> None:
    backend = FakeBackend()
    pool = make_pool(backend, pods=1, capacity=2)
    lease = await pool.acquire()
    await pool.release(lease)
    lease.browser.connected = False  # died while idle
    fresh = await pool.acquire()
    assert fresh.browser is not lease.browser
    await pool.release(fresh)
    await pool.close()


async def test_launch_failure_reaches_every_waiter_and_slot_recovers() -> None:
    backend = FakeBackend(launch_failures=1, launch_delay=0.02)
    pool = make_pool(backend, pods=1, capacity=3)
    results = await asyncio.gather(*(pool.acquire() for _ in range(3)), return_exceptions=True)
    assert all(isinstance(result, BrowserLaunchError) for result in results)
    lease = await pool.acquire()
    assert isinstance(lease, Lease)
    await pool.release(lease)
    await pool.close()


async def test_cancelled_waiter_returns_its_reservation() -> None:
    backend = FakeBackend(launch_delay=0.05)
    pool = make_pool(backend, pods=1, capacity=1)
    first = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0.01)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    lease = await asyncio.wait_for(pool.acquire(), 1)  # capacity was not leaked
    assert pool.active == 1
    await pool.release(lease)
    await pool.close()


async def test_close_rejects_new_work() -> None:
    pool = make_pool(FakeBackend())
    await pool.close()
    with pytest.raises(BrowserLaunchError, match="closed"):
        await pool.acquire()


def test_invalid_sizes() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        BrowserPool(FakeBackend().launch, pods=0, contexts_per_pod=1)
