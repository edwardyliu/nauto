"""Browser sessions outside the runner: :func:`browser` and :func:`async_browser`.

::

    import nauto

    with nauto.browser() as browser:          # a visible browser when a display exists
        page = browser.page
        page.goto("https://example.com")
        print(page.title())

The session uses the same configuration (``NAUTO_*`` variables or keyword arguments),
network policy, artifacts, secrets and step recording as a task, so code written here
works unchanged inside a ``@nauto.task``. Use :func:`async_browser` in async code.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nauto.api.aio import AsyncBrowser
from nauto.api.bridge import Bridge, LoopThread
from nauto.api.context import RunContext
from nauto.api.sync import Browser
from nauto.core.artifacts import ArtifactStore
from nauto.core.config import BrowserName, RunnerConfig, TraceMode, local_config
from nauto.core.errors import describe_error
from nauto.drivers.base import BrowserHandle, Driver
from nauto.engine.sessions import Browsers, Session
from nauto.scripting.secrets import registered

__all__ = ["async_browser", "browser", "connect"]


class _Session:
    """Starts a driver, a browser and one context; closes all of them."""

    def __init__(
        self,
        config: RunnerConfig,
        driver: Driver | None = None,
        *,
        attach: str | None = None,
        record: bool = False,
    ) -> None:
        self.config = config
        self._browsers = Browsers(config, driver)
        self._attach = attach
        self._record = record
        self._handle: BrowserHandle | None = None
        self._session: Session | None = None
        self.context: RunContext | None = None

    async def start(self) -> AsyncBrowser:
        await self._browsers.start()
        try:
            if self._attach is not None:
                self._handle = await self._browsers.connect(self._attach)
            else:
                self._handle = await self._browsers.launch()
            self._session = await self._browsers.open_session(self._handle, downloads=True)
        except BaseException:
            await self.close(failed=True)
            raise
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        context = RunContext(
            config=self.config,
            name="session",
            artifacts=ArtifactStore(self.config.artifacts_dir, f"session-{stamp}"),
        )
        for value in registered():
            context.add_secret(value)
        context.bind(asyncio.get_running_loop())
        if self._record:
            context.recording = []
        self.context = context
        return self._session.automation(context)

    async def close(self, *, failed: bool) -> None:
        try:
            if self._session is not None:
                session, self._session = self._session, None
                await self._keep_trace(session, failed)
                await session.close()
        finally:
            try:
                if self._handle is not None:
                    handle, self._handle = self._handle, None
                    await handle.close()
            finally:
                await self._browsers.stop()

    async def _keep_trace(self, session: Session, failed: bool) -> None:
        if self.config.trace == "off" or self.context is None:
            return
        try:
            data = await session.stop_trace(keep=failed or self.config.trace == "on")
            if data:
                await self.context.save(
                    name="trace",
                    kind="trace",
                    data=data,
                    media_type="application/zip",
                    extension="zip",
                )
        except Exception as exc:  # noqa: BLE001 - a debugging aid, never fatal
            self.context.note("warning", f"could not save the trace: {describe_error(exc)}")


def _config(
    config: RunnerConfig | None,
    *,
    headless: bool | None,
    browser: BrowserName | None,
    channel: str | None,
    slow_mo: float | None,
    viewport: tuple[int, int] | str | None,
    storage_state: str | Path | None,
    artifacts_dir: str | Path | None,
    trace: TraceMode | None,
    settings: dict[str, Any],
) -> RunnerConfig:
    return local_config(
        base=config,
        headless=headless,
        browser=browser,
        channel=channel,
        slow_mo=slow_mo,
        viewport=viewport,
        storage_state=storage_state,
        artifacts_dir=artifacts_dir,
        trace=trace,
        **settings,
    )


@contextlib.asynccontextmanager
async def async_browser(
    *,
    headless: bool | None = None,
    browser: BrowserName | None = None,
    channel: str | None = None,
    slow_mo: float | None = None,
    viewport: tuple[int, int] | str | None = None,
    storage_state: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    trace: TraceMode | None = None,
    config: RunnerConfig | None = None,
    record: bool = False,
    attach: str | None = None,
    **settings: Any,
) -> AsyncIterator[AsyncBrowser]:
    """Open a browser session for async code: ``async with nauto.async_browser() as b:``.

    Takes the same arguments as :func:`browser`.
    """
    session = _Session(
        _config(
            config,
            headless=headless,
            browser=browser,
            channel=channel,
            slow_mo=slow_mo,
            viewport=viewport,
            storage_state=storage_state,
            artifacts_dir=artifacts_dir,
            trace=trace,
            settings=settings,
        ),
        attach=attach,
        record=record,
    )
    opened = await session.start()
    context = session.context
    token = context.activate() if context is not None else None
    failed = False
    try:
        yield opened
    except BaseException:
        failed = True
        raise
    finally:
        if token is not None:
            RunContext.deactivate(token)
        await session.close(failed=failed)


@contextlib.contextmanager
def browser(
    *,
    headless: bool | None = None,
    browser: BrowserName | None = None,
    channel: str | None = None,
    slow_mo: float | None = None,
    viewport: tuple[int, int] | str | None = None,
    storage_state: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    trace: TraceMode | None = None,
    config: RunnerConfig | None = None,
    record: bool = False,
    attach: str | None = None,
    **settings: Any,
) -> Iterator[Browser]:
    """Open a browser session (a fresh, isolated context with one page) and close it on
    exit::

        with nauto.browser(slow_mo=200) as browser:
            browser.page.goto("https://example.com")

    The browser is visible unless ``headless`` (default: hidden in CI and on Linux
    without a display, or as ``NAUTO_HEADLESS`` says). ``browser`` picks the engine
    (``chromium``, ``firefox``, ``webkit``), ``channel`` an installed browser (``chrome``,
    ``msedge``), ``slow_mo`` pauses that many milliseconds per operation,
    ``viewport`` is ``(width, height)`` or ``"1280x720"``, ``storage_state`` starts from a
    file saved with ``Browser.save_state()``, ``artifacts_dir`` (default
    ``./nauto-artifacts``) receives screenshots and downloads, and ``trace`` records a
    Playwright trace. ``record`` keeps every action for ``browser.export()`` (a script,
    a test or a workflow); ``attach`` opens the session in a browser that is already
    running (see :func:`connect`). Any other :class:`~nauto.RunnerConfig` field can be
    passed by keyword, or give a whole ``config``.
    """
    loop = LoopThread()
    bridge = Bridge(loop.loop)
    try:
        session = _Session(
            _config(
                config,
                headless=headless,
                browser=browser,
                channel=channel,
                slow_mo=slow_mo,
                viewport=viewport,
                storage_state=storage_state,
                artifacts_dir=artifacts_dir,
                trace=trace,
                settings=settings,
            ),
            attach=attach,
            record=record,
        )
        opened = bridge.run(session.start())
        context = session.context
        token = context.activate() if context is not None else None
        failed = False
        try:
            yield Browser(opened, bridge)
        except BaseException:
            failed = True
            raise
        finally:
            if token is not None:
                RunContext.deactivate(token)
            bridge.run(session.close(failed=failed))
    finally:
        loop.stop()


def connect(
    endpoint: str,
    *,
    browser: BrowserName = "chromium",
    driver: str = "playwright",
    record: bool = False,
    **settings: Any,
) -> contextlib.AbstractContextManager[Browser]:
    """A session in a browser that is already running, closed (but the browser left
    running) on exit::

        # chrome --remote-debugging-port=9222
        with nauto.connect("http://127.0.0.1:9222") as browser:
            browser.page.goto("https://example.com")

    Chromium-based browsers are reached over the DevTools protocol
    (``http://host:port``), a Playwright server by its ``ws://`` URL, and with
    ``driver="webdriver"`` any browser's WebDriver BiDi WebSocket. The session is a fresh,
    isolated context: it does not see the browser's existing tabs or cookies.
    """
    return browser_session(
        attach=endpoint, browser=browser, driver=driver, record=record, **settings
    )


browser_session = browser
