"""Long-lived, named browser sessions: what AI agents and interactive tools drive.

A :class:`SessionManager` keeps browser sessions open between calls, each a fresh,
isolated context (cookies, storage, tabs) in a browser shared per spec, until it is closed
or has been idle for ``idle_timeout`` seconds. Sessions record their actions by default,
so what an agent did can be exported as a script (``session.browser.export()``)::

    async with SessionManager(RunnerConfig(headless=True)) as sessions:
        session = await sessions.open("chrome", name="checkout")
        await session.page.goto("https://example.com")
        print(await session.page.snapshot())
        session = sessions.get("checkout")        # later, by id or name
        await sessions.close(session.id)

``attach=`` opens a session in a browser that is already running (a Chrome started with
``--remote-debugging-port=9222``: ``attach="http://127.0.0.1:9222"``); closing it leaves
that browser running.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from dataclasses import dataclass, field
from types import TracebackType
from typing import Final, Self

from nauto.api.aio import AsyncBrowser, AsyncPage
from nauto.api.context import RunContext
from nauto.core.artifacts import ArtifactStore
from nauto.core.config import RunnerConfig
from nauto.core.errors import ErrorCode, SessionError
from nauto.core.network import NetworkGuard
from nauto.core.specs import BrowserSpec
from nauto.drivers import get_driver
from nauto.drivers.base import BrowserHandle, Driver
from nauto.engine.sessions import Browsers, Session
from nauto.scripting.secrets import registered

__all__ = ["ManagedSession", "SessionManager"]

logger = logging.getLogger("nauto.sessions")

_REAP_EVERY: Final = 30.0
_CLOSE_TIMEOUT: Final = 10.0


@dataclass(eq=False)
class ManagedSession:
    """One open session: its id, optional name, browser and run context."""

    id: str
    name: str | None
    spec: BrowserSpec
    browser: AsyncBrowser
    context: RunContext
    session: Session
    attached: str | None = None
    """The endpoint of the browser the session was opened in, when nauto attached to it."""
    created: float = field(default_factory=time.monotonic)
    last_used: float = field(default_factory=time.monotonic)

    @property
    def page(self) -> AsyncPage:
        """The session's current first page."""
        return self.browser.page

    def touch(self) -> None:
        self.last_used = time.monotonic()

    def describe(self) -> dict[str, object]:
        """The session as JSON-ready data."""
        pages = self.browser.pages
        return {
            "id": self.id,
            "name": self.name,
            "browser": self.spec.name,
            "attached": self.attached,
            "pages": [page.url for page in pages],
            "idle_seconds": round(time.monotonic() - self.last_used, 1),
            "recording": self.browser.recording,
        }


@dataclass
class _Fleet:
    browsers: Browsers
    handle: BrowserHandle | None = None


class SessionManager:
    """Opens, finds and closes long-lived sessions (see the module documentation)."""

    def __init__(
        self,
        config: RunnerConfig | None = None,
        *,
        driver: Driver | None = None,
        max_sessions: int = 8,
        idle_timeout: float | None = 900.0,
    ) -> None:
        self.config = config or RunnerConfig()
        self.max_sessions = max_sessions
        self.idle_timeout = idle_timeout
        self._driver = driver
        self._drivers: dict[str, Driver] = {}
        self._fleets: dict[tuple[BrowserSpec, str | None], _Fleet] = {}
        self._sessions: dict[str, ManagedSession] = {}
        self._ids = itertools.count(1)
        self._lock = asyncio.Lock()
        self._reaper: asyncio.Task[None] | None = None
        self._guard = NetworkGuard(self.config.network)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close_all()

    # ------------------------------------------------------------ finding
    def sessions(self) -> list[ManagedSession]:
        """Open sessions, oldest first."""
        return list(self._sessions.values())

    def get(self, key: str) -> ManagedSession:
        """The session with this id or name (``SESSION_NOT_FOUND`` otherwise)."""
        session = self._sessions.get(key) or next(
            (s for s in self._sessions.values() if s.name == key), None
        )
        if session is None:
            known = ", ".join(s.name or s.id for s in self._sessions.values()) or "none"
            raise SessionError(
                f"no session {key!r} (open sessions: {known})",
                hint="open one first (browser_open), or list them (browser_sessions)",
            )
        session.touch()
        return session

    # ------------------------------------------------------------ opening
    def _driver_for(self, spec: BrowserSpec) -> Driver:
        if self._driver is not None:
            return self._driver
        driver = self._drivers.get(spec.driver)
        if driver is None:
            driver = self._drivers[spec.driver] = get_driver(spec.driver)
        return driver

    async def _handle(self, spec: BrowserSpec, attach: str | None) -> _Fleet:
        key = (spec, attach)
        fleet = self._fleets.get(key)
        if fleet is None:
            browsers = Browsers(self.config, self._driver_for(spec), spec=spec, owns_driver=False)
            await browsers.start()
            fleet = self._fleets[key] = _Fleet(browsers)
        if fleet.handle is None or not fleet.handle.is_connected():
            if attach is not None:
                fleet.handle = await fleet.browsers.connect(attach)
            else:
                fleet.handle = await fleet.browsers.launch()
        return fleet

    async def open(
        self,
        browser: BrowserSpec | str | None = None,
        *,
        name: str | None = None,
        record: bool = True,
        attach: str | None = None,
    ) -> ManagedSession:
        """Open a session in ``browser`` (a spec or name; the config's browser when
        ``None``), optionally ``name``-d, recording its actions unless ``record=False``."""
        spec = self.config.browser_spec(browser) if isinstance(browser, str) else browser
        spec = spec or self.config.spec
        async with self._lock:
            if len(self._sessions) >= self.max_sessions:
                raise SessionError(
                    f"{len(self._sessions)} sessions are open; the limit is {self.max_sessions}",
                    code=ErrorCode.SESSION_LIMIT,
                    hint="close a session you no longer need (browser_close)",
                )
            if name is not None and any(s.name == name for s in self._sessions.values()):
                raise SessionError(
                    f"a session called {name!r} is already open",
                    code=ErrorCode.SESSION_EXISTS,
                    hint="use it, close it, or choose another name",
                )
            fleet = await self._handle(spec, attach)
            assert fleet.handle is not None  # noqa: S101 - set by _handle
            session_id = f"s{next(self._ids)}"
            ctx = RunContext(
                config=self.config,
                name=name or session_id,
                artifacts=ArtifactStore(self.config.artifacts_dir, f"session-{session_id}"),
                guard=self._guard,
            )
            for value in registered():
                ctx.add_secret(value)
            ctx.bind(asyncio.get_running_loop())
            if record:
                ctx.recording = []
            opened = await fleet.browsers.open_session(fleet.handle, downloads=True)
            managed = ManagedSession(
                session_id, name, spec, opened.automation(ctx), ctx, opened, attached=attach
            )
            self._sessions[session_id] = managed
            if self.idle_timeout is not None and self._reaper is None:
                self._reaper = asyncio.get_running_loop().create_task(self._reap())
            logger.info("opened session %s (%s)", session_id, spec.name)
            return managed

    # ------------------------------------------------------------ closing
    async def close(self, key: str) -> None:
        """Close the session with this id or name (its tabs and context)."""
        session = self.get(key)
        self._sessions.pop(session.id, None)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(session.session.close(), _CLOSE_TIMEOUT)
        logger.info("closed session %s", session.id)

    async def close_all(self) -> None:
        """Close every session and browser, and stop the drivers."""
        if self._reaper is not None:
            self._reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper
            self._reaper = None
        for session_id in list(self._sessions):
            with contextlib.suppress(Exception):
                await self.close(session_id)
        for fleet in self._fleets.values():
            if fleet.handle is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(fleet.handle.close(), _CLOSE_TIMEOUT)
            with contextlib.suppress(Exception):
                await fleet.browsers.stop()
        self._fleets.clear()
        drivers = [self._driver] if self._driver is not None else list(self._drivers.values())
        for driver in drivers:
            with contextlib.suppress(Exception):
                await driver.stop()

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(_REAP_EVERY)
            limit = self.idle_timeout
            if limit is None:
                continue
            now = time.monotonic()
            for session in list(self._sessions.values()):
                if now - session.last_used > limit:
                    logger.info("closing idle session %s", session.id)
                    with contextlib.suppress(Exception):
                        await self.close(session.id)
