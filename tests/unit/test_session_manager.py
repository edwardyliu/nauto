"""Long-lived sessions over the fake driver."""

from __future__ import annotations

import asyncio

import pytest

from nauto import RunnerConfig, SessionError, SessionManager
from nauto.drivers.fake import FakeDriver
from nauto.engine import manager as manager_module


async def test_open_find_and_close() -> None:
    driver = FakeDriver()
    async with SessionManager(RunnerConfig(), driver=driver, max_sessions=2) as sessions:
        one = await sessions.open(name="one")
        two = await sessions.open("firefox", name="two", record=False)
        assert [s.id for s in sessions.sessions()] == ["s1", "s2"]
        assert sessions.get("one") is one
        assert sessions.get("s2") is two
        assert one.browser.recording
        assert not two.browser.recording
        assert {b.spec.name for b in driver.browsers} == {"chromium", "firefox"}
        with pytest.raises(SessionError) as full:
            await sessions.open()
        assert full.value.code == "SESSION_LIMIT"
        await sessions.close("one")
        with pytest.raises(SessionError) as gone:
            sessions.get("one")
        assert gone.value.code == "SESSION_NOT_FOUND"
        with pytest.raises(SessionError) as taken:
            await sessions.open(name="two")
        assert taken.value.code == "SESSION_EXISTS"
    assert driver.stopped
    assert all(browser.closed for browser in driver.browsers)


async def test_attaching_and_idle_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager_module, "_REAP_EVERY", 0.05)
    driver = FakeDriver()
    async with SessionManager(RunnerConfig(), driver=driver, idle_timeout=0.1) as sessions:
        attached = await sessions.open(attach="http://127.0.0.1:9222")
        assert attached.attached == "http://127.0.0.1:9222"
        assert driver.endpoints == ["http://127.0.0.1:9222"]
        await asyncio.sleep(0.4)
        assert sessions.sessions() == [], "idle sessions are closed"
