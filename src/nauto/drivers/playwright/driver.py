"""The Playwright driver: Chromium (bundled, or installed Chrome and Edge through
``channel``), Playwright's Firefox build and WebKit.

Element actions use Playwright's own auto-waiting (attached, visible, stable, enabled,
receives events) and strict locators. Every Playwright exception is translated into
nauto's (:mod:`nauto.drivers.playwright.errors`) before it leaves this module.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import sys
import tempfile
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from pathlib import Path
from typing import Any, Concatenate, Final, ParamSpec, TypeVar, cast

from playwright.async_api import (
    Browser,
    BrowserContext,
    Dialog,
    FrameLocator,
    Page,
    Playwright,
    Route,
    async_playwright,
    expect,
)
from playwright.async_api import Download as PlaywrightDownload
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator as PlaywrightLocator
from playwright.async_api import Response as PlaywrightResponse

from nauto.core.capabilities import Capabilities, Capability
from nauto.core.errors import BrowserLaunchError, ConfigError, ErrorCode
from nauto.core.locators import (
    Css,
    Engine,
    Frame,
    HasText,
    Label,
    Locator,
    Nth,
    Placeholder,
    Ref,
    Role,
    TestId,
    Text,
    XPath,
    is_plain_css,
)
from nauto.core.options import ContextOptions, LaunchOptions
from nauto.core.specs import BrowserSpec
from nauto.drivers.base import (
    Checked,
    Condition,
    Count,
    DialogEvent,
    ElementState,
    FetchResult,
    Hidden,
    LoadState,
    Modifier,
    MouseButton,
    ResponseEvent,
    RouteHandler,
    TextMatches,
    UrlMatcher,
    ValueMatches,
    Visible,
    WaitUntil,
    is_ui_event,
)
from nauto.drivers.playwright.errors import translate

__all__ = ["PlaywrightBrowser", "PlaywrightContext", "PlaywrightDriver", "PlaywrightPage"]

logger = logging.getLogger("nauto.playwright")

S = TypeVar("S")
P = ParamSpec("P")
T = TypeVar("T")

_CUSTOM_EVENT: Final = (
    "(element, [type, init]) => element.dispatchEvent(new CustomEvent(type, "
    "{bubbles: true, cancelable: true, composed: true, ...init}))"
)


def _translated[S, **P, T](
    method: Callable[Concatenate[S, P], Awaitable[T]],
) -> Callable[Concatenate[S, P], Coroutine[Any, Any, T]]:
    """Translate Playwright exceptions raised by ``method`` into nauto's."""

    @functools.wraps(method)
    async def wrapper(self: S, /, *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await method(self, *args, **kwargs)
        except Exception as exc:
            error = translate(exc)
            if error is exc:
                raise
            raise error from None

    return wrapper


# ---------------------------------------------------------------- locators
def _css(selector: str) -> str:
    """CSS as Playwright reads a bare string, prefixed only where it could be misread."""
    return selector if is_plain_css(selector) else f"css={selector}"


def compile_locator(page: Page, locator: Locator) -> PlaywrightLocator:
    """The Playwright locator for a nauto :class:`~nauto.core.locators.Locator`."""
    current: Page | PlaywrightLocator | FrameLocator = page
    for part in locator.parts:
        match part:
            case Css(selector=selector):
                current = current.locator(_css(selector))
            case XPath(expression=expression):
                current = current.locator(f"xpath={expression}")
            case Engine(name=name, body=body):
                current = current.locator(
                    body if name == "text" and body[:1] in "\"'" else f"{name}={body}"
                )
            case Text(text=text, exact=exact):
                current = current.get_by_text(text, exact=exact)
            case Role(role=role, name=name, exact=exact):
                current = current.get_by_role(cast(Any, role), name=name, exact=exact)
            case Label(text=text, exact=exact):
                current = current.get_by_label(text, exact=exact)
            case Placeholder(text=text, exact=exact):
                current = current.get_by_placeholder(text, exact=exact)
            case TestId(value=value):
                current = current.get_by_test_id(value)
            case Ref(ref=ref):
                current = current.locator(f'css=[data-nauto-ref="{ref}"]')
            case HasText(text=text):
                current = _element_locator(current, part).filter(has_text=text)
            case Nth(index=index):
                matched = _element_locator(current, part)
                current = matched.last if index == -1 else matched.nth(index)
            case Frame():
                current = _element_locator(current, part).content_frame
    return _element_locator(current, None)


def _element_locator(
    current: Page | PlaywrightLocator | FrameLocator, part: object
) -> PlaywrightLocator:
    if isinstance(current, PlaywrightLocator):
        return current
    where = "at the start of a locator" if isinstance(current, Page) else "right after frame()"
    what = f"{type(part).__name__}()" if part is not None else "a locator"
    raise ConfigError(f"{what} cannot come {where}: it needs elements to apply to")


# ---------------------------------------------------------------- events
class _Request:
    __slots__ = ("_route",)

    def __init__(self, route: Route) -> None:
        self._route = route

    @property
    def url(self) -> str:
        return self._route.request.url

    @property
    def method(self) -> str:
        return self._route.request.method

    @property
    def resource_type(self) -> str:
        return self._route.request.resource_type

    @_translated
    async def abort(self) -> None:
        await self._route.abort("blockedbyclient")

    @_translated
    async def fulfill(
        self, *, status: int, headers: Mapping[str, str], body: bytes, content_type: str
    ) -> None:
        await self._route.fulfill(
            status=status, headers=dict(headers), body=body, content_type=content_type
        )

    @_translated
    async def fallback(self) -> None:
        await self._route.fallback()


class _Response:
    __slots__ = ("_response",)

    def __init__(self, response: PlaywrightResponse) -> None:
        self._response = response

    @property
    def url(self) -> str:
        return self._response.url

    @property
    def status(self) -> int:
        return self._response.status

    @property
    def method(self) -> str:
        return self._response.request.method

    @property
    def headers(self) -> Mapping[str, str]:
        return self._response.headers

    async def body(self) -> bytes:
        try:
            return await self._response.body()
        except PlaywrightError:  # redirects and aborted requests have no body
            return b""


class _Dialog:
    __slots__ = ("_dialog",)

    def __init__(self, dialog: Dialog) -> None:
        self._dialog = dialog

    @property
    def type(self) -> str:
        return self._dialog.type

    @property
    def message(self) -> str:
        return self._dialog.message

    @_translated
    async def accept(self, text: str = "") -> None:
        await self._dialog.accept(text)

    @_translated
    async def dismiss(self) -> None:
        await self._dialog.dismiss()


class _Download:
    __slots__ = ("_download",)

    def __init__(self, download: PlaywrightDownload) -> None:
        self._download = download

    @property
    def suggested_filename(self) -> str:
        return self._download.suggested_filename

    @_translated
    async def failure(self) -> str | None:
        return await self._download.failure()

    @_translated
    async def save_as(self, path: Path) -> None:
        await self._download.save_as(path)

    @_translated
    async def read(self) -> bytes:
        location = await self._download.path()
        return await asyncio.to_thread(location.read_bytes)


# ---------------------------------------------------------------- pages
class PlaywrightPage:
    """A Playwright page behind the :class:`~nauto.drivers.base.PageHandle` port."""

    __slots__ = ("_capabilities", "_page")

    def __init__(self, page: Page, capabilities: Capabilities) -> None:
        self._page = page
        self._capabilities = capabilities

    def __repr__(self) -> str:
        return f"<PlaywrightPage {self._page.url}>"

    def _locate(self, locator: Locator) -> PlaywrightLocator:
        return compile_locator(self._page, locator)

    @property
    def capabilities(self) -> Capabilities:
        return self._capabilities

    @property
    def url(self) -> str:
        return self._page.url

    @property
    def native(self) -> Page:
        return self._page

    def is_closed(self) -> bool:
        return self._page.is_closed()

    @_translated
    async def title(self) -> str:
        return await self._page.title()

    @_translated
    async def content(self) -> str:
        return await self._page.content()

    @_translated
    async def close(self) -> None:
        await self._page.close()

    @_translated
    async def bring_to_front(self) -> None:
        await self._page.bring_to_front()

    # --- navigation
    @_translated
    async def goto(self, url: str, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._page.goto(url, wait_until=wait_until, timeout=timeout_ms)

    @_translated
    async def reload(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._page.reload(wait_until=wait_until, timeout=timeout_ms)

    @_translated
    async def back(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._page.go_back(wait_until=wait_until, timeout=timeout_ms)

    @_translated
    async def forward(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._page.go_forward(wait_until=wait_until, timeout=timeout_ms)

    @_translated
    async def wait_for_url(
        self, matcher: UrlMatcher, *, wait_until: WaitUntil, timeout_ms: float | None
    ) -> None:
        await self._page.wait_for_url(matcher, wait_until=wait_until, timeout=timeout_ms)

    @_translated
    async def wait_for_load_state(self, state: LoadState, *, timeout_ms: float | None) -> None:
        await self._page.wait_for_load_state(state, timeout=timeout_ms)

    @_translated
    async def expect_title(self, title: str | Any, *, timeout_ms: float | None) -> None:
        await expect(self._page).to_have_title(title, timeout=timeout_ms)

    # --- JavaScript
    @_translated
    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        return await self._page.evaluate(expression, arg)

    # --- elements: queries
    @_translated
    async def count(self, locator: Locator) -> int:
        return await self._locate(locator).count()

    @_translated
    async def is_visible(self, locator: Locator) -> bool:
        return await self._locate(locator).is_visible()

    @_translated
    async def evaluate_all(self, locator: Locator, expression: str, arg: Any = None) -> Any:
        return await self._locate(locator).evaluate_all(expression, arg)

    # --- elements: reads
    @_translated
    async def wait_for(
        self, locator: Locator, *, state: ElementState, timeout_ms: float | None
    ) -> None:
        await self._locate(locator).wait_for(state=state, timeout=timeout_ms)

    @_translated
    async def inner_text(self, locator: Locator, *, timeout_ms: float | None) -> str:
        return await self._locate(locator).inner_text(timeout=timeout_ms)

    @_translated
    async def inner_html(self, locator: Locator, *, timeout_ms: float | None) -> str:
        return await self._locate(locator).inner_html(timeout=timeout_ms)

    @_translated
    async def attribute(
        self, locator: Locator, name: str, *, timeout_ms: float | None
    ) -> str | None:
        return await self._locate(locator).get_attribute(name, timeout=timeout_ms)

    @_translated
    async def input_value(self, locator: Locator, *, timeout_ms: float | None) -> str:
        return await self._locate(locator).input_value(timeout=timeout_ms)

    @_translated
    async def is_enabled(self, locator: Locator, *, timeout_ms: float | None) -> bool:
        return await self._locate(locator).is_enabled(timeout=timeout_ms)

    @_translated
    async def is_checked(self, locator: Locator, *, timeout_ms: float | None) -> bool:
        return await self._locate(locator).is_checked(timeout=timeout_ms)

    @_translated
    async def bounding_box(
        self, locator: Locator, *, timeout_ms: float | None
    ) -> dict[str, float] | None:
        box = await self._locate(locator).bounding_box(timeout=timeout_ms)
        if box is None:
            return None
        return {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]}

    @_translated
    async def evaluate_element(
        self, locator: Locator, expression: str, arg: Any = None, *, timeout_ms: float | None
    ) -> Any:
        return await self._locate(locator).evaluate(expression, arg, timeout=timeout_ms)

    @_translated
    async def screenshot_element(self, locator: Locator, *, timeout_ms: float | None) -> bytes:
        return await self._locate(locator).screenshot(type="png", timeout=timeout_ms)

    # --- elements: actions
    @_translated
    async def click(
        self,
        locator: Locator,
        *,
        button: MouseButton,
        click_count: int,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        force: bool,
        timeout_ms: float | None,
    ) -> None:
        await self._locate(locator).click(
            button=button,
            click_count=click_count,
            modifiers=list(modifiers) or None,
            position=_position(position),
            force=force,
            timeout=timeout_ms,
        )

    @_translated
    async def dblclick(
        self,
        locator: Locator,
        *,
        button: MouseButton,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None:
        await self._locate(locator).dblclick(
            button=button,
            modifiers=list(modifiers) or None,
            position=_position(position),
            timeout=timeout_ms,
        )

    @_translated
    async def hover(
        self,
        locator: Locator,
        *,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None:
        await self._locate(locator).hover(
            modifiers=list(modifiers) or None, position=_position(position), timeout=timeout_ms
        )

    @_translated
    async def fill(self, locator: Locator, value: str, *, timeout_ms: float | None) -> None:
        await self._locate(locator).fill(value, timeout=timeout_ms)

    @_translated
    async def type(
        self, locator: Locator, text: str, *, delay_ms: float, timeout_ms: float | None
    ) -> None:
        await self._locate(locator).press_sequentially(text, delay=delay_ms, timeout=timeout_ms)

    @_translated
    async def press(self, locator: Locator, key: str, *, timeout_ms: float | None) -> None:
        await self._locate(locator).press(key, timeout=timeout_ms)

    @_translated
    async def clear(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._locate(locator).clear(timeout=timeout_ms)

    @_translated
    async def set_checked(
        self, locator: Locator, checked: bool, *, timeout_ms: float | None
    ) -> None:
        element = self._locate(locator)
        if checked:
            await element.check(timeout=timeout_ms)
        else:
            await element.uncheck(timeout=timeout_ms)

    @_translated
    async def select_option(
        self,
        locator: Locator,
        *,
        value: str | Sequence[str] | None,
        label: str | Sequence[str] | None,
        index: int | Sequence[int] | None,
        timeout_ms: float | None,
    ) -> list[str]:
        return await self._locate(locator).select_option(
            value=value, label=label, index=index, timeout=timeout_ms
        )

    @_translated
    async def set_input_files(
        self, locator: Locator, files: Sequence[Path], *, timeout_ms: float | None
    ) -> None:
        await self._locate(locator).set_input_files(list(files), timeout=timeout_ms)

    @_translated
    async def focus(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._locate(locator).focus(timeout=timeout_ms)

    @_translated
    async def blur(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._locate(locator).blur(timeout=timeout_ms)

    @_translated
    async def scroll_into_view(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._locate(locator).scroll_into_view_if_needed(timeout=timeout_ms)

    @_translated
    async def drag_to(
        self, source: Locator, target: Locator, *, steps: int, timeout_ms: float | None
    ) -> None:
        await self._locate(source).drag_to(self._locate(target), steps=steps, timeout=timeout_ms)

    @_translated
    async def dispatch_event(
        self,
        locator: Locator,
        event: str,
        init: Mapping[str, Any],
        *,
        timeout_ms: float | None,
    ) -> None:
        element = self._locate(locator)
        if is_ui_event(event):
            await element.dispatch_event(event, dict(init), timeout=timeout_ms)
        else:
            await element.evaluate(_CUSTOM_EVENT, [event, dict(init)], timeout=timeout_ms)

    # --- expectations
    @_translated
    async def expect(
        self, locator: Locator, condition: Condition, *, timeout_ms: float | None
    ) -> None:
        check = expect(self._locate(locator))
        match condition:
            case Visible():
                await check.to_be_visible(timeout=timeout_ms)
            case Hidden():
                await check.to_be_hidden(timeout=timeout_ms)
            case TextMatches(text=text, exact=exact):
                if exact:
                    await check.to_have_text(text, timeout=timeout_ms)
                else:
                    await check.to_contain_text(text, timeout=timeout_ms)
            case ValueMatches(value=value):
                await check.to_have_value(value, timeout=timeout_ms)
            case Checked(checked=checked):
                await check.to_be_checked(checked=checked, timeout=timeout_ms)
            case Count(count=count):
                await check.to_have_count(count, timeout=timeout_ms)

    # --- keyboard and mouse
    @_translated
    async def key_press(self, key: str) -> None:
        await self._page.keyboard.press(key)

    @_translated
    async def key_type(self, text: str, *, delay_ms: float) -> None:
        await self._page.keyboard.type(text, delay=delay_ms)

    @_translated
    async def key_down(self, key: str) -> None:
        await self._page.keyboard.down(key)

    @_translated
    async def key_up(self, key: str) -> None:
        await self._page.keyboard.up(key)

    @_translated
    async def mouse_move(self, x: float, y: float, *, steps: int) -> None:
        await self._page.mouse.move(x, y, steps=steps)

    @_translated
    async def mouse_down(self, *, button: MouseButton) -> None:
        await self._page.mouse.down(button=button)

    @_translated
    async def mouse_up(self, *, button: MouseButton) -> None:
        await self._page.mouse.up(button=button)

    @_translated
    async def mouse_click(
        self, x: float, y: float, *, button: MouseButton, click_count: int
    ) -> None:
        await self._page.mouse.click(x, y, button=button, click_count=click_count)

    @_translated
    async def mouse_wheel(self, dx: float, dy: float) -> None:
        await self._page.mouse.wheel(dx, dy)

    # --- viewport and capture
    @_translated
    async def set_viewport(self, width: int, height: int) -> None:
        await self._page.set_viewport_size({"width": width, "height": height})

    @_translated
    async def screenshot(self, *, full_page: bool, timeout_ms: float | None) -> bytes:
        return await self._page.screenshot(type="png", full_page=full_page, timeout=timeout_ms)

    @_translated
    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes:
        # caret="initial" and animations="allow" leave the page's styles and animations
        # alone (other modes restyle the page or fast-forward animations while capturing),
        # so watching a job never changes what the job sees.
        return await self._page.screenshot(
            type="jpeg",
            quality=quality,
            scale="css",
            caret="initial",
            animations="allow",
            timeout=timeout_ms,
        )

    @_translated
    async def pdf(self) -> bytes:
        return await self._page.pdf(print_background=True)

    @_translated
    async def expect_download(
        self, trigger: Callable[[], Awaitable[None]], *, timeout_ms: float
    ) -> _Download:
        async with self._page.expect_download(timeout=timeout_ms) as info:
            await trigger()
        return _Download(await info.value)

    # --- network and events
    @_translated
    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None:
        async def handle(route: Route) -> None:
            await handler(_Request(route))

        await self._page.route(matcher, handle)

    @_translated
    async def set_extra_headers(self, headers: Mapping[str, str]) -> None:
        await self._page.set_extra_http_headers(dict(headers))

    def on_response(self, callback: Callable[[ResponseEvent], None]) -> None:
        self._page.on("response", lambda response: callback(_Response(response)))

    def on_dialog(self, callback: Callable[[DialogEvent], Awaitable[None]]) -> None:
        async def handle(dialog: Dialog) -> None:
            await callback(_Dialog(dialog))

        self._page.on("dialog", handle)


def _position(position: tuple[float, float] | None) -> Any:
    return {"x": position[0], "y": position[1]} if position is not None else None


# ---------------------------------------------------------------- contexts
class PlaywrightContext:
    """A Playwright browser context behind the
    :class:`~nauto.drivers.base.ContextHandle` port."""

    __slots__ = ("_capabilities", "_context", "_handles", "_tracing")

    def __init__(self, context: BrowserContext, capabilities: Capabilities) -> None:
        self._context = context
        self._capabilities = capabilities
        self._handles: dict[Page, PlaywrightPage] = {}
        self._tracing = False

    def _wrap(self, page: Page) -> PlaywrightPage:
        handle = self._handles.get(page)
        if handle is None:
            handle = PlaywrightPage(page, self._capabilities)
            self._handles[page] = handle
        return handle

    @property
    def capabilities(self) -> Capabilities:
        return self._capabilities

    @property
    def native(self) -> BrowserContext:
        return self._context

    @property
    def pages(self) -> list[PlaywrightPage]:
        return [self._wrap(page) for page in self._context.pages if not page.is_closed()]

    @_translated
    async def new_page(self) -> PlaywrightPage:
        return self._wrap(await self._context.new_page())

    def on_page(self, callback: Callable[[PlaywrightPage], None]) -> None:
        self._context.on("page", lambda page: callback(self._wrap(page)))

    @_translated
    async def cookies(self, urls: Sequence[str] | None) -> list[dict[str, Any]]:
        return [dict(cookie) for cookie in await self._context.cookies(urls)]

    @_translated
    async def add_cookies(self, cookies: Sequence[Mapping[str, Any]]) -> None:
        await self._context.add_cookies([cast(Any, dict(cookie)) for cookie in cookies])

    @_translated
    async def clear_cookies(self) -> None:
        await self._context.clear_cookies()

    @_translated
    async def storage_state(self) -> dict[str, Any]:
        return dict(await self._context.storage_state())

    @_translated
    async def set_extra_headers(self, headers: Mapping[str, str]) -> None:
        await self._context.set_extra_http_headers(dict(headers))

    @_translated
    async def set_offline(self, offline: bool) -> None:
        await self._context.set_offline(offline)

    @_translated
    async def grant_permissions(self, permissions: Sequence[str], *, origin: str | None) -> None:
        await self._context.grant_permissions(list(permissions), origin=origin)

    @_translated
    async def set_geolocation(self, latitude: float, longitude: float, accuracy: float) -> None:
        await self._context.set_geolocation(
            {"latitude": latitude, "longitude": longitude, "accuracy": accuracy}
        )

    @_translated
    async def add_init_script(self, script: str) -> None:
        await self._context.add_init_script(script)

    @_translated
    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None:
        async def handle(route: Route) -> None:
            await handler(_Request(route))

        await self._context.route(matcher, handle)

    @_translated
    async def fetch(
        self,
        url: str,
        *,
        method: str,
        headers: Mapping[str, str],
        body: bytes | None,
        form: Mapping[str, str] | None,
        timeout_ms: float | None,
    ) -> FetchResult:
        options: dict[str, Any] = {
            "method": method,
            "headers": dict(headers),
            "timeout": timeout_ms,
            "max_redirects": 0,
            "fail_on_status_code": False,
        }
        if form is not None:
            options["form"] = dict(form)
        elif body is not None:
            options["data"] = body
        reply = await self._context.request.fetch(url, **options)
        try:
            return FetchResult(
                url=reply.url,
                status=reply.status,
                headers=dict(reply.headers),
                body=await reply.body(),
            )
        finally:
            await reply.dispose()

    @_translated
    async def start_tracing(self) -> None:
        await self._context.tracing.start(screenshots=True, snapshots=True, sources=False)
        self._tracing = True

    @_translated
    async def stop_tracing(self, *, keep: bool) -> bytes | None:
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

    @_translated
    async def close(self) -> None:
        await self._context.close()


# ---------------------------------------------------------------- browsers
class PlaywrightBrowser:
    """A running Playwright browser behind the :class:`~nauto.drivers.base.BrowserHandle`
    port."""

    __slots__ = ("_browser", "_capabilities")

    def __init__(self, browser: Browser, capabilities: Capabilities) -> None:
        self._browser = browser
        self._capabilities = capabilities

    def is_connected(self) -> bool:
        return self._browser.is_connected()

    @_translated
    async def new_context(self, options: ContextOptions) -> PlaywrightContext:
        context = await self._browser.new_context(
            viewport={"width": options.viewport[0], "height": options.viewport[1]},
            accept_downloads=options.accept_downloads,
            ignore_https_errors=options.ignore_https_errors,
            locale=options.locale,
            timezone_id=options.timezone_id,
            user_agent=options.user_agent,
            permissions=[],
            storage_state=options.storage_state,
            service_workers="block" if options.block_service_workers else "allow",
        )
        context.set_default_timeout(options.timeout_ms)
        context.set_default_navigation_timeout(options.navigation_timeout_ms)
        return PlaywrightContext(context, self._capabilities)

    @_translated
    async def close(self) -> None:
        await self._browser.close()


class PlaywrightDriver:
    """Launches Chromium, Firefox and WebKit with Playwright."""

    name: Final = "playwright"

    def __init__(self) -> None:
        self._playwright: Playwright | None = None

    def capabilities(self, spec: BrowserSpec) -> Capabilities:
        supported = set(Capability)
        if spec.browser != "chromium":
            supported.discard(Capability.PDF)
        return Capabilities(self.name, spec.name, frozenset(supported))

    async def start(self) -> None:
        if self._playwright is None:
            self._playwright = await async_playwright().start()

    async def stop(self) -> None:
        if self._playwright is not None:
            playwright, self._playwright = self._playwright, None
            await playwright.stop()

    @staticmethod
    def launch_arguments(spec: BrowserSpec, options: LaunchOptions) -> dict[str, Any]:
        """Keyword arguments for Playwright's ``BrowserType.launch`` (for inspection)."""
        arguments: dict[str, Any] = {"headless": options.headless}
        args = list(options.args)
        if options.slow_mo_ms:
            arguments["slow_mo"] = options.slow_mo_ms
        if spec.channel:
            arguments["channel"] = spec.channel
        if spec.executable is not None:
            arguments["executable_path"] = spec.executable
        if spec.browser == "chromium":
            arguments["chromium_sandbox"] = options.sandbox
        if options.env is not None:
            arguments["env"] = dict(options.env)
        proxy = options.proxy
        if proxy is not None:
            settings: dict[str, str] = {"server": proxy.server}
            if proxy.username:
                settings["username"] = proxy.username
                settings["password"] = proxy.password or ""
            if proxy.bypass:
                settings["bypass"] = proxy.bypass
            if proxy.enforce and spec.browser == "chromium":
                # Route loopback through the proxy too, keep WebRTC from sending UDP around
                # it, and use TCP-only HTTP so every connection is proxied.
                settings["bypass"] = "<-loopback>"
                args += [
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--disable-quic",
                ]
            elif proxy.enforce and spec.browser == "firefox":
                arguments["firefox_user_prefs"] = {
                    "network.proxy.allow_hijacking_localhost": True,
                    "media.peerconnection.ice.proxy_only": True,
                }
            arguments["proxy"] = settings
        if args:
            arguments["args"] = args
        return arguments

    async def launch(self, spec: BrowserSpec, options: LaunchOptions) -> PlaywrightBrowser:
        if spec.browser == "safari":
            raise ConfigError(
                "the playwright driver cannot drive Safari",
                hint="use 'webkit' for Safari's engine on any OS",
            )
        if spec.channel and spec.browser != "chromium":
            raise ConfigError("channel is only supported with browser='chromium'")
        await self.start()
        if self._playwright is None:  # pragma: no cover - start() sets it
            raise RuntimeError("Playwright did not start")
        browser_type = getattr(self._playwright, spec.browser)
        try:
            browser = await browser_type.launch(**self.launch_arguments(spec, options))
        except PlaywrightError as exc:
            raise _launch_error(str(exc), spec, options) from None
        logger.info(
            "launched %s pod (sandbox=%s, headless=%s, egress proxy=%s)",
            spec.name,
            options.sandbox if spec.browser == "chromium" else "n/a",
            options.headless,
            bool(options.proxy and options.proxy.enforce),
        )
        return PlaywrightBrowser(browser, self.capabilities(spec))

    async def connect(self, spec: BrowserSpec, endpoint: str) -> PlaywrightBrowser:
        """Attach over the Chrome DevTools Protocol (Chromium-based browsers started with
        ``--remote-debugging-port``) or to a Playwright server (``ws://``, any engine)."""
        await self.start()
        if self._playwright is None:  # pragma: no cover - start() sets it
            raise RuntimeError("Playwright did not start")
        browser_type = getattr(
            self._playwright, spec.browser if spec.browser != "safari" else "webkit"
        )
        try:
            cdp = spec.browser == "chromium" and not endpoint.startswith("ws://")
            if cdp or "/devtools/" in endpoint:
                browser = await browser_type.connect_over_cdp(endpoint)
            else:
                browser = await browser_type.connect(endpoint)
        except PlaywrightError as exc:
            raise BrowserLaunchError(
                f"could not connect to {endpoint}: {str(exc).splitlines()[0]}",
                hint="start the browser with --remote-debugging-port=9222 and pass "
                "http://127.0.0.1:9222",
            ) from None
        # close() on a connected browser drops nauto's contexts and disconnects; the
        # browser itself keeps running.
        return PlaywrightBrowser(browser, self.capabilities(spec))


def _launch_error(message: str, spec: BrowserSpec, options: LaunchOptions) -> BrowserLaunchError:
    first = message.strip().splitlines()[0] if message.strip() else "unknown error"
    first = first.removeprefix("BrowserType.launch: ")
    hints = []
    missing = "Executable doesn't exist" in message or "playwright install" in message
    if missing:
        install = f"playwright install {spec.channel or spec.browser}"
        hints.append(
            f"run `{install}`"
            + (" (or use an installed browser: channel=chrome)" if not spec.channel else "")
        )
    if spec.browser == "chromium" and options.sandbox and sys.platform.startswith("linux"):
        hints.append(
            "if this is a sandbox error, run as a non-root user with user namespaces enabled "
            "(see the Docker notes in the README) or, only inside an isolated container, "
            "set NAUTO_CHROMIUM_SANDBOX=false"
        )
    return BrowserLaunchError(
        f"could not launch {spec.name}: {first}",
        code=ErrorCode.BROWSER_NOT_INSTALLED if missing else None,
        hint="; ".join(hints) or None,
        details={"browser": spec.name},
    )
