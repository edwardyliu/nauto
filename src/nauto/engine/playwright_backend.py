"""Playwright implementation of the engine ports.

* :class:`PlaywrightBackend` launches browser pods and opens one fresh, isolated
  ``BrowserContext`` per job (incognito-like: no shared cookies, storage or cache),
  with downloads disabled, no granted permissions and default timeouts applied. When the
  network policy filters hosts, pods are launched behind :class:`~nauto.engine.egress.EgressProxy`
  so every connection (including redirect hops) is checked.
* :class:`PlaywrightDriver` maps each IR step onto Playwright calls. Element actions use
  Playwright's auto-waiting (the element must be attached, visible, stable, enabled and
  receive events), which is what makes them resilient to timing flakiness. Actions
  target the **first** element matching a selector.

Selectors are Playwright selectors: CSS by default; ``xpath=``, ``text=``, ``role=`` ...
engines; strings starting with ``/``, ``(`` or ``..`` are treated as XPath.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from playwright.async_api import (
    Browser,
    BrowserContext,
    BrowserType,
    Locator,
    Page,
    Playwright,
    Route,
    async_playwright,
    expect,
)
from playwright.async_api import Error as PlaywrightError

from nauto.config import RunnerConfig
from nauto.engine.backend import DriverOutput, PageDriver
from nauto.engine.egress import EgressProxy
from nauto.engine.matching import glob_match
from nauto.engine.network import NetworkGuard
from nauto.errors import BrowserLaunchError
from nauto.ir import (
    AssertCount,
    AssertHidden,
    AssertText,
    AssertTitle,
    AssertUrl,
    AssertValue,
    AssertVisible,
    Back,
    Check,
    Clear,
    Click,
    Dispatch,
    DoubleClick,
    Drag,
    DragAndDrop,
    Extract,
    Fill,
    Focus,
    Forward,
    Goto,
    Hover,
    KeyDown,
    KeyUp,
    MouseDown,
    MouseMove,
    MouseUp,
    Press,
    Reload,
    Screenshot,
    Scroll,
    SelectOption,
    Snapshot,
    Step,
    TypeText,
    Uncheck,
    WaitFor,
    WaitForLoadState,
    WaitForUrl,
)

if TYPE_CHECKING:
    from nauto.automation.aio import AsyncBrowser
    from nauto.automation.context import RunContext

__all__ = ["PlaywrightBackend", "PlaywrightDriver", "PlaywrightSession", "scrubbed_environment"]

logger = logging.getLogger("nauto.playwright")

_TYPED_EVENT_PREFIXES: Final = ("mouse", "pointer", "key", "touch", "drag", "device")
_TYPED_EVENTS: Final = frozenset(
    {"click", "auxclick", "dblclick", "contextmenu", "wheel", "focus", "blur", "drop", "textInput"}
)
_XPATH_START: Final = re.compile(r"^\(*(/|\.\.)")
_ENGINE_PREFIX: Final = re.compile(r"^[a-z][a-z0-9_-]*=", re.IGNORECASE)

_ENV_ALLOW: Final = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS",
        "FONTCONFIG_PATH",
        "FONTCONFIG_FILE",
        # Windows essentials
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "COMMONPROGRAMFILES",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "USERNAME",
        "USERDOMAIN",
        "COMPUTERNAME",
    }
)
_ENV_PREFIXES: Final = ("LC_", "XDG_", "PLAYWRIGHT_")


def scrubbed_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The minimal environment handed to browser processes (no secrets, tokens, keys)."""
    source = os.environ if environ is None else environ
    return {
        key: value
        for key, value in source.items()
        if key.upper() in _ENV_ALLOW or key.upper().startswith(_ENV_PREFIXES)
    }


def normalize_selector(selector: str) -> str:
    """Add ``xpath=`` to bare XPath expressions; leave other selectors untouched."""
    if not _ENGINE_PREFIX.match(selector) and _XPATH_START.match(selector):
        return "xpath=" + selector
    return selector


class PlaywrightSession:
    """An isolated context and its page."""

    def __init__(self, context: BrowserContext, page: Page, *, tracing: bool = False) -> None:
        self._context = context
        self._driver = PlaywrightDriver(page)
        self._tracing = tracing

    @property
    def driver(self) -> PageDriver:
        return self._driver

    @property
    def context(self) -> BrowserContext:
        return self._context

    def automation(self, ctx: RunContext) -> AsyncBrowser:
        """The session as the Python API's :class:`~nauto.automation.aio.AsyncBrowser`."""
        from nauto.automation.aio import AsyncBrowser

        return AsyncBrowser(self._context, ctx)

    async def stop_trace(self, keep: bool) -> bytes | None:
        """Stop the Playwright trace started with the session; its zip if ``keep``."""
        if not self._tracing:
            return None
        self._tracing = False
        if not keep:
            await self._context.tracing.stop()
            return None
        with tempfile.TemporaryDirectory(prefix="nauto-trace-") as scratch:
            path = Path(scratch) / "trace.zip"
            await self._context.tracing.stop(path=path)
            return path.read_bytes()

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes | None:
        page = self._driver.page
        if page.is_closed():
            return None
        # caret="initial" and animations="allow" leave the page's styles and animations
        # alone (other modes restyle the page or fast-forward animations while capturing),
        # so watching a job never changes what the job sees.
        return await page.screenshot(
            type="jpeg",
            quality=quality,
            scale="css",
            caret="initial",
            animations="allow",
            timeout=timeout_ms,
        )

    async def close(self) -> None:
        await self._context.close()


class PlaywrightBackend:
    """Launches pods and opens isolated sessions with Playwright."""

    def __init__(self, config: RunnerConfig) -> None:
        self._config = config
        self._playwright: Playwright | None = None
        # Host filtering is enforced by an egress proxy every pod is launched behind,
        # because route() interception does not see redirect hops.
        self._proxy = (
            EgressProxy(NetworkGuard(config.network)) if config.network.filters_requests else None
        )

    async def start(self) -> None:
        if self._proxy is not None:
            await self._proxy.start()
        if self._playwright is None:
            self._playwright = await async_playwright().start()

    async def stop(self) -> None:
        try:
            if self._playwright is not None:
                playwright, self._playwright = self._playwright, None
                await playwright.stop()
        finally:
            if self._proxy is not None:
                await self._proxy.stop()

    def _browser_type(self) -> BrowserType:
        if self._playwright is None:
            raise RuntimeError("PlaywrightBackend.start() has not been called")
        return getattr(self._playwright, self._config.browser)  # type: ignore[no-any-return]

    def launch_options(self) -> dict[str, Any]:
        """Keyword arguments for ``BrowserType.launch`` (exposed for inspection/tests)."""
        config = self._config
        options: dict[str, Any] = {"headless": config.headless}
        args: list[str] = []
        if config.slow_mo:
            options["slow_mo"] = config.slow_mo
        if config.proxy:
            options["proxy"] = config.proxy_settings()
        if config.channel:
            options["channel"] = config.channel
        if config.browser == "chromium":
            options["chromium_sandbox"] = config.chromium_sandbox
        if config.scrub_browser_env:
            options["env"] = scrubbed_environment()
        if self._proxy is not None:
            options["proxy"] = {"server": self._proxy.url}
            if config.browser == "chromium":
                # Route loopback through the proxy too, keep WebRTC from sending UDP around
                # it, and use TCP-only HTTP so every connection is proxied.
                options["proxy"]["bypass"] = "<-loopback>"
                args += [
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--disable-quic",
                ]
            elif config.browser == "firefox":
                options["firefox_user_prefs"] = {
                    "network.proxy.allow_hijacking_localhost": True,
                    "media.peerconnection.ice.proxy_only": True,
                }
        if args:
            options["args"] = args
        return options

    async def launch(self) -> Browser:
        config = self._config
        try:
            browser = await self._browser_type().launch(**self.launch_options())
        except PlaywrightError as exc:
            raise BrowserLaunchError(_launch_hint(str(exc), config)) from None
        logger.info(
            "launched %s pod (sandbox=%s, headless=%s, egress proxy=%s)",
            config.channel or config.browser,
            config.chromium_sandbox if config.browser == "chromium" else "n/a",
            config.headless,
            self._proxy is not None,
        )
        return browser

    async def open_session(self, browser: Browser, *, downloads: bool = False) -> PlaywrightSession:
        """A fresh isolated context with one page. ``downloads`` lets pages download
        files (Python tasks save them as artifacts); workflows never need it."""
        config = self._config
        blocking = bool(config.block_resources)
        context = await browser.new_context(
            viewport={"width": config.viewport[0], "height": config.viewport[1]},
            accept_downloads=downloads,
            ignore_https_errors=config.ignore_https_errors,
            locale=config.locale,
            timezone_id=config.timezone_id,
            user_agent=config.user_agent,
            permissions=[],
            storage_state=config.storage_state,
            # Service workers could fetch resources without passing through route().
            service_workers="block" if blocking else "allow",
        )
        tracing = config.trace != "off"
        try:
            context.set_default_timeout(config.step_timeout * 1000)
            context.set_default_navigation_timeout(config.navigation_timeout * 1000)
            if blocking:
                await context.route("**/*", self._block_resources)
            if tracing:
                await context.tracing.start(screenshots=True, snapshots=True, sources=False)
            page = await context.new_page()
        except BaseException:
            await context.close()
            raise
        return PlaywrightSession(context, page, tracing=tracing)

    async def _block_resources(self, route: Route) -> None:
        if route.request.resource_type in self._config.block_resources:
            await route.abort("blockedbyclient")
        else:
            await route.fallback()


def _launch_hint(message: str, config: RunnerConfig) -> str:
    first = message.strip().splitlines()[0] if message.strip() else "unknown error"
    hints = []
    if "Executable doesn't exist" in message or "playwright install" in message:
        hints.append(f"run `playwright install {config.browser}` (or set channel=chrome)")
    if (
        config.browser == "chromium"
        and config.chromium_sandbox
        and sys.platform.startswith("linux")
    ):
        hints.append(
            "if this is a sandbox error, run as a non-root user with user namespaces enabled "
            "(see the Docker notes in the README) or, only inside an isolated container, "
            "set NAUTO_CHROMIUM_SANDBOX=false"
        )
    return f"could not launch {config.channel or config.browser}: {first}" + (
        f" (hint: {'; '.join(hints)})" if hints else ""
    )


class PlaywrightDriver:
    """Runs IR steps against one Playwright page."""

    def __init__(self, page: Page) -> None:
        self.page = page

    def _first(self, selector: str) -> Locator:
        return self.page.locator(normalize_selector(selector)).first

    def _all(self, selector: str) -> Locator:
        return self.page.locator(normalize_selector(selector))

    async def run(self, step: Step, *, timeout_ms: float) -> DriverOutput | None:
        page, t = self.page, timeout_ms
        match step:
            # --- navigation
            case Goto():
                await page.goto(step.url, wait_until=step.wait_until, timeout=t)
            case Reload():
                await page.reload(wait_until=step.wait_until, timeout=t)
            case Back():
                await page.go_back(wait_until=step.wait_until, timeout=t)
            case Forward():
                await page.go_forward(wait_until=step.wait_until, timeout=t)
            # --- mouse
            case Click() | DoubleClick():
                await self._click(step, t)
            case Hover():
                position = {"x": step.x, "y": step.y} if step.x is not None else None
                await self._first(step.selector).hover(
                    position=position,  # type: ignore[arg-type]
                    modifiers=list(step.modifiers) or None,
                    timeout=t,
                )
            case MouseMove():
                await page.mouse.move(step.x, step.y, steps=step.steps)
            case MouseDown():
                if step.selector:
                    await self._first(step.selector).hover(timeout=t)
                await page.mouse.down(button=step.button)
            case MouseUp():
                if step.selector:
                    await self._first(step.selector).hover(timeout=t)
                await page.mouse.up(button=step.button)
            case Drag():
                x, y = await self._centre(step.selector, t)
                await page.mouse.move(x, y)
                await page.mouse.down()
                await page.mouse.move(x + step.dx, y + step.dy, steps=step.steps)
                await page.mouse.up()
            case DragAndDrop():
                await self._first(step.source).drag_to(
                    self._first(step.target), steps=step.steps, timeout=t
                )
            case Scroll():
                if step.selector:
                    await self._first(step.selector).scroll_into_view_if_needed(timeout=t)
                if step.dx or step.dy:
                    await page.mouse.wheel(step.dx, step.dy)
            # --- keyboard & input
            case TypeText():
                delay = step.delay * 1000
                if step.selector:
                    await self._first(step.selector).press_sequentially(
                        step.text, delay=delay, timeout=t
                    )
                else:
                    await page.keyboard.type(step.text, delay=delay)
            case Fill():
                await self._first(step.selector).fill(step.value, timeout=t)
            case Clear():
                await self._first(step.selector).clear(timeout=t)
            case Press():
                if step.selector:
                    await self._first(step.selector).press(step.key, timeout=t)
                else:
                    await page.keyboard.press(step.key)
            case KeyDown():
                await page.keyboard.down(step.key)
            case KeyUp():
                await page.keyboard.up(step.key)
            case SelectOption():
                await self._first(step.selector).select_option(
                    value=step.value, label=step.text, index=step.index, timeout=t
                )
            case Check():
                await self._first(step.selector).check(timeout=t)
            case Uncheck():
                await self._first(step.selector).uncheck(timeout=t)
            case Focus():
                await self._first(step.selector).focus(timeout=t)
            case Dispatch():
                await self._dispatch(step, t)
            # --- waits
            case WaitFor():
                await self._first(step.selector).wait_for(state=step.state, timeout=t)
            case WaitForUrl():
                pattern = step.url
                await page.wait_for_url(
                    lambda url: glob_match(pattern, url), wait_until=step.wait_until, timeout=t
                )
            case WaitForLoadState():
                await page.wait_for_load_state(step.state, timeout=t)
            # --- assertions (auto-retrying until the timeout)
            case AssertVisible():
                await expect(self._first(step.selector)).to_be_visible(timeout=t)
            case AssertHidden():
                await expect(self._first(step.selector)).to_be_hidden(timeout=t)
            case AssertText():
                locator = self._first(step.selector)
                if step.exact:
                    await expect(locator).to_have_text(step.text, timeout=t)
                else:
                    await expect(locator).to_contain_text(step.text, timeout=t)
            case AssertValue():
                await expect(self._first(step.selector)).to_have_value(step.value, timeout=t)
            case AssertUrl():
                await self._assert_url(step.url, t)
            case AssertTitle():
                expected = step.title if step.exact else re.compile(re.escape(step.title))
                await expect(page).to_have_title(expected, timeout=t)
            case AssertCount():
                await expect(self._all(step.selector)).to_have_count(step.count, timeout=t)
            # --- data & artifacts
            case Extract():
                return DriverOutput(value=await self._extract(step, t))
            case Snapshot():
                html = await page.content()
                return DriverOutput(data=html.encode("utf-8"), name_hint=await page.title())
            case Screenshot():
                if step.selector:
                    image = await self._first(step.selector).screenshot(timeout=t)
                else:
                    image = await page.screenshot(full_page=step.full_page, timeout=t)
                return DriverOutput(data=image)
            case _:
                raise TypeError(f"{type(step).__name__} is not a browser step")
        return None

    async def _click(self, step: Click | DoubleClick, timeout_ms: float) -> None:
        count = step.click_count if isinstance(step, Click) else 2
        if step.selector is not None:
            locator = self._first(step.selector)
            position = {"x": step.x, "y": step.y} if step.x is not None else None
            modifiers = list(step.modifiers) or None
            if isinstance(step, DoubleClick):
                await locator.dblclick(
                    button=step.button,
                    modifiers=modifiers,
                    position=position,  # type: ignore[arg-type]
                    timeout=timeout_ms,
                )
            else:
                await locator.click(
                    button=step.button,
                    click_count=count,
                    modifiers=modifiers,
                    position=position,  # type: ignore[arg-type]
                    timeout=timeout_ms,
                )
            return
        if step.x is None or step.y is None:  # guaranteed by the IR validator
            raise ValueError("click needs a selector or x and y")
        keyboard = self.page.keyboard
        for key in step.modifiers:
            await keyboard.down(key)
        try:
            if isinstance(step, DoubleClick):
                await self.page.mouse.dblclick(step.x, step.y, button=step.button)
            else:
                await self.page.mouse.click(step.x, step.y, button=step.button, click_count=count)
        finally:
            for key in reversed(step.modifiers):
                await keyboard.up(key)

    async def _dispatch(self, step: Dispatch, timeout_ms: float) -> None:
        """Standard UI events get their proper class from Playwright (MouseEvent, ...);
        anything else is a ``CustomEvent`` so ``detail`` reaches the listener."""
        locator = self._first(step.selector)
        if step.event.startswith(_TYPED_EVENT_PREFIXES) or step.event in _TYPED_EVENTS:
            await locator.dispatch_event(step.event, step.init, timeout=timeout_ms)
            return
        await locator.evaluate(
            "(element, [type, init]) => element.dispatchEvent(new CustomEvent(type, "
            "{bubbles: true, cancelable: true, composed: true, ...init}))",
            [step.event, step.init or {}],
            timeout=timeout_ms,
        )

    async def _centre(self, selector: str, timeout_ms: float) -> tuple[float, float]:
        locator = self._first(selector)
        await locator.scroll_into_view_if_needed(timeout=timeout_ms)
        box = await locator.bounding_box(timeout=timeout_ms)
        if box is None:
            raise PlaywrightError(f"element {selector!r} is not visible")
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    async def _assert_url(self, pattern: str, timeout_ms: float) -> None:
        try:
            await self.page.wait_for_url(
                lambda url: glob_match(pattern, url), wait_until="commit", timeout=timeout_ms
            )
        except PlaywrightError:
            raise AssertionError(f"URL {self.page.url!r} does not match {pattern!r}") from None

    async def _extract(self, step: Extract, timeout_ms: float) -> str:
        first = self._first(step.selector)
        await first.wait_for(state="attached", timeout=timeout_ms)
        if step.all:
            locator = self._all(step.selector)
            if step.attribute:
                values = await locator.evaluate_all(
                    "(elements, name) => elements.map(e => e.getAttribute(name) ?? '')",
                    step.attribute,
                )
            else:
                values = await locator.all_inner_texts()
            return step.separator.join(str(value) for value in values)
        if step.attribute:
            return await first.get_attribute(step.attribute, timeout=timeout_ms) or ""
        return await first.inner_text(timeout=timeout_ms)
