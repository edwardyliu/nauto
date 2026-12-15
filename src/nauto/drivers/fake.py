"""An in-memory driver: no browser, every operation recorded.

Use it to unit-test code built on nauto (and nauto itself) without launching anything::

    driver = FakeDriver(values={"#greeting": "Hello Ada"}, fail={"click": 1})
    async with nauto.Runner(config, driver=driver) as runner:
        report = await runner.run(jobs)
    assert driver.actions[:2] == ["goto", "inner_text"]

* Every port call becomes a :class:`Call` in :attr:`FakeDriver.calls` (and in its page's
  :attr:`FakePage.calls`): the operation's name, the locator it targeted (as text) and its
  arguments.
* ``values`` answers reads (``inner_text``, ``attribute``, ``input_value``) by selector
  (the locator's text without ``nth``); ``counts`` answers ``count``.
* ``fail`` makes an operation raise :class:`~nauto.core.errors.ActionError` (``"click
  failed on purpose"``): a number of times, or always with ``-1``.
* ``delay`` slows every operation down; ``on_call`` sees (and may raise for) each call.
* ``launch_delay`` and ``launch_failures`` slow down or fail launches.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from nauto.core.capabilities import Capabilities
from nauto.core.errors import ActionError, BrowserLaunchError
from nauto.core.locators import HasText, Locator, Nth
from nauto.core.options import ContextOptions, LaunchOptions
from nauto.core.specs import BrowserSpec
from nauto.drivers.base import (
    Condition,
    DialogEvent,
    ElementState,
    FetchResult,
    LoadState,
    Modifier,
    MouseButton,
    ResponseEvent,
    RouteHandler,
    UrlMatcher,
    WaitUntil,
)

__all__ = [
    "FAKE_JPEG",
    "FAKE_PNG",
    "Call",
    "FakeBrowser",
    "FakeContext",
    "FakeDriver",
    "FakePage",
]

FAKE_JPEG: Final = b"\xff\xd8\xff\xe0fake-frame\xff\xd9"
FAKE_PNG: Final = b"\x89PNG fake"
FAKE_PDF: Final = b"%PDF-fake"


@dataclass(frozen=True)
class Call:
    """One recorded driver operation."""

    name: str
    locator: str | None = None
    args: Mapping[str, Any] = field(default_factory=dict)


def _key(locator: Locator) -> str:
    parts = tuple(part for part in locator.parts if not isinstance(part, Nth | HasText))
    return Locator(parts).describe() if parts else locator.describe()


class _Download:
    suggested_filename = "download.txt"

    async def failure(self) -> str | None:
        return None

    async def save_as(self, path: Path) -> None:
        await asyncio.to_thread(path.write_bytes, b"downloaded")

    async def read(self) -> bytes:
        return b"downloaded"


@dataclass(eq=False)
class FakePage:
    """A page that records operations and answers reads from the driver's ``values``."""

    driver: FakeDriver
    context: FakeContext
    url: str = "about:blank"
    closed: bool = False
    calls: list[Call] = field(default_factory=list)
    frames: int = 0

    async def _call(self, operation: str, locator: Locator | None = None, /, **args: Any) -> None:
        call = Call(operation, None if locator is None else locator.describe(), args)
        self.calls.append(call)
        await self.driver._record(call)

    @property
    def capabilities(self) -> Capabilities:
        return self.context.capabilities

    @property
    def native(self) -> FakePage:
        return self

    def is_closed(self) -> bool:
        return self.closed

    async def title(self) -> str:
        return self.driver.title

    async def content(self) -> str:
        await self._call("content")
        return "<html></html>"

    async def close(self) -> None:
        await self._call("close")
        self.closed = True

    async def bring_to_front(self) -> None:
        await self._call("bring_to_front")

    # --- navigation
    async def goto(self, url: str, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._call("goto", url=url, wait_until=wait_until)
        self.url = url

    async def reload(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._call("reload")

    async def back(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._call("back")

    async def forward(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._call("forward")

    async def wait_for_url(
        self, matcher: UrlMatcher, *, wait_until: WaitUntil, timeout_ms: float | None
    ) -> None:
        await self._call("wait_for_url")

    async def wait_for_load_state(self, state: LoadState, *, timeout_ms: float | None) -> None:
        await self._call("wait_for_load_state", state=state)

    async def expect_title(self, title: str | re.Pattern[str], *, timeout_ms: float | None) -> None:
        await self._call("expect_title", title=title)

    # --- JavaScript
    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        await self._call("evaluate", expression=expression)
        return None

    # --- elements: queries
    async def count(self, locator: Locator) -> int:
        await self._call("count", locator)
        return self.driver.counts.get(_key(locator), 1)

    async def is_visible(self, locator: Locator) -> bool:
        await self._call("is_visible", locator)
        return True

    async def evaluate_all(self, locator: Locator, expression: str, arg: Any = None) -> Any:
        await self._call("evaluate_all", locator, expression=expression)
        value = self.driver.values.get(_key(locator), "text")
        return [value] * self.driver.counts.get(_key(locator), 1)

    # --- elements: reads
    async def wait_for(
        self, locator: Locator, *, state: ElementState, timeout_ms: float | None
    ) -> None:
        await self._call("wait_for", locator, state=state)

    async def inner_text(self, locator: Locator, *, timeout_ms: float | None) -> str:
        await self._call("inner_text", locator)
        return self.driver.values.get(_key(locator), "text")

    async def inner_html(self, locator: Locator, *, timeout_ms: float | None) -> str:
        await self._call("inner_html", locator)
        return self.driver.values.get(_key(locator), "<p>text</p>")

    async def attribute(
        self, locator: Locator, name: str, *, timeout_ms: float | None
    ) -> str | None:
        await self._call("attribute", locator, name=name)
        return self.driver.values.get(_key(locator))

    async def input_value(self, locator: Locator, *, timeout_ms: float | None) -> str:
        await self._call("input_value", locator)
        return self.driver.values.get(_key(locator), "")

    async def is_enabled(self, locator: Locator, *, timeout_ms: float | None) -> bool:
        await self._call("is_enabled", locator)
        return True

    async def is_checked(self, locator: Locator, *, timeout_ms: float | None) -> bool:
        await self._call("is_checked", locator)
        return False

    async def bounding_box(
        self, locator: Locator, *, timeout_ms: float | None
    ) -> dict[str, float] | None:
        await self._call("bounding_box", locator)
        return {"x": 10.0, "y": 10.0, "width": 100.0, "height": 20.0}

    async def evaluate_element(
        self, locator: Locator, expression: str, arg: Any = None, *, timeout_ms: float | None
    ) -> Any:
        await self._call("evaluate_element", locator, expression=expression)
        return self.driver.values.get(_key(locator), "text")

    async def screenshot_element(self, locator: Locator, *, timeout_ms: float | None) -> bytes:
        await self._call("screenshot_element", locator)
        return FAKE_PNG

    # --- elements: actions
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
        await self._call(
            "click", locator, button=button, click_count=click_count, modifiers=tuple(modifiers)
        )

    async def dblclick(
        self,
        locator: Locator,
        *,
        button: MouseButton,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None:
        await self._call("dblclick", locator, button=button)

    async def hover(
        self,
        locator: Locator,
        *,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None:
        await self._call("hover", locator)

    async def fill(self, locator: Locator, value: str, *, timeout_ms: float | None) -> None:
        await self._call("fill", locator, value=value)

    async def type(
        self, locator: Locator, text: str, *, delay_ms: float, timeout_ms: float | None
    ) -> None:
        await self._call("type", locator, text=text)

    async def press(self, locator: Locator, key: str, *, timeout_ms: float | None) -> None:
        await self._call("press", locator, key=key)

    async def clear(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._call("clear", locator)

    async def set_checked(
        self, locator: Locator, checked: bool, *, timeout_ms: float | None
    ) -> None:
        await self._call("set_checked", locator, checked=checked)

    async def select_option(
        self,
        locator: Locator,
        *,
        value: str | Sequence[str] | None,
        label: str | Sequence[str] | None,
        index: int | Sequence[int] | None,
        timeout_ms: float | None,
    ) -> list[str]:
        await self._call("select_option", locator, value=value, label=label, index=index)
        chosen = value if value is not None else label
        if chosen is None:
            return []
        return [chosen] if isinstance(chosen, str) else list(chosen)

    async def set_input_files(
        self, locator: Locator, files: Sequence[Path], *, timeout_ms: float | None
    ) -> None:
        await self._call("set_input_files", locator, files=tuple(files))

    async def focus(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._call("focus", locator)

    async def blur(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._call("blur", locator)

    async def scroll_into_view(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._call("scroll_into_view", locator)

    async def drag_to(
        self, source: Locator, target: Locator, *, steps: int, timeout_ms: float | None
    ) -> None:
        await self._call("drag_to", source, target=target.describe())

    async def dispatch_event(
        self,
        locator: Locator,
        event: str,
        init: Mapping[str, Any],
        *,
        timeout_ms: float | None,
    ) -> None:
        await self._call("dispatch_event", locator, event=event, init=dict(init))

    # --- expectations
    async def expect(
        self, locator: Locator, condition: Condition, *, timeout_ms: float | None
    ) -> None:
        await self._call("expect", locator, condition=condition)

    # --- keyboard and mouse
    async def key_press(self, key: str) -> None:
        await self._call("key_press", key=key)

    async def key_type(self, text: str, *, delay_ms: float) -> None:
        await self._call("key_type", text=text)

    async def key_down(self, key: str) -> None:
        await self._call("key_down", key=key)

    async def key_up(self, key: str) -> None:
        await self._call("key_up", key=key)

    async def mouse_move(self, x: float, y: float, *, steps: int) -> None:
        await self._call("mouse_move", x=x, y=y)

    async def mouse_down(self, *, button: MouseButton) -> None:
        await self._call("mouse_down", button=button)

    async def mouse_up(self, *, button: MouseButton) -> None:
        await self._call("mouse_up", button=button)

    async def mouse_click(
        self, x: float, y: float, *, button: MouseButton, click_count: int
    ) -> None:
        await self._call("mouse_click", x=x, y=y, button=button, click_count=click_count)

    async def mouse_wheel(self, dx: float, dy: float) -> None:
        await self._call("mouse_wheel", dx=dx, dy=dy)

    # --- viewport and capture
    async def set_viewport(self, width: int, height: int) -> None:
        await self._call("set_viewport", width=width, height=height)

    async def screenshot(self, *, full_page: bool, timeout_ms: float | None) -> bytes:
        await self._call("screenshot", full_page=full_page)
        return FAKE_PNG

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes:
        self.frames += 1
        return FAKE_JPEG

    async def pdf(self) -> bytes:
        await self._call("pdf")
        return FAKE_PDF

    async def expect_download(
        self, trigger: Callable[[], Awaitable[None]], *, timeout_ms: float
    ) -> _Download:
        await trigger()
        return _Download()

    # --- network and events
    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None:
        await self._call("route")

    async def set_extra_headers(self, headers: Mapping[str, str]) -> None:
        await self._call("set_extra_headers", headers=dict(headers))

    def on_response(self, callback: Callable[[ResponseEvent], None]) -> None:
        return

    def on_dialog(self, callback: Callable[[DialogEvent], Awaitable[None]]) -> None:
        return


@dataclass(eq=False)
class FakeContext:
    """A context that tracks its pages and whether it was closed."""

    driver: FakeDriver
    browser: FakeBrowser
    options: ContextOptions
    capabilities: Capabilities
    closed: bool = False
    tracing: bool = False
    page_list: list[FakePage] = field(default_factory=list)
    _listeners: list[Callable[[FakePage], None]] = field(default_factory=list)

    @property
    def native(self) -> FakeContext:
        return self

    @property
    def pages(self) -> list[FakePage]:
        return [page for page in self.page_list if not page.closed]

    async def new_page(self) -> FakePage:
        if not self.browser.is_connected():
            raise ActionError("Target page, context or browser has been closed")
        page = FakePage(self.driver, self)
        self.page_list.append(page)
        for listener in self._listeners:
            listener(page)
        return page

    def on_page(self, callback: Callable[[FakePage], None]) -> None:
        self._listeners.append(callback)

    async def cookies(self, urls: Sequence[str] | None) -> list[dict[str, Any]]:
        return []

    async def add_cookies(self, cookies: Sequence[Mapping[str, Any]]) -> None:
        return

    async def clear_cookies(self) -> None:
        return

    async def storage_state(self) -> dict[str, Any]:
        return {"cookies": [], "origins": []}

    async def set_extra_headers(self, headers: Mapping[str, str]) -> None:
        return

    async def set_offline(self, offline: bool) -> None:
        return

    async def grant_permissions(self, permissions: Sequence[str], *, origin: str | None) -> None:
        return

    async def set_geolocation(self, latitude: float, longitude: float, accuracy: float) -> None:
        return

    async def add_init_script(self, script: str) -> None:
        return

    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None:
        return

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
        return FetchResult(url=url, status=200, headers={}, body=b"")

    async def start_tracing(self) -> None:
        self.tracing = True

    async def stop_tracing(self, *, keep: bool) -> bytes | None:
        self.tracing = False
        return b"PK fake trace" if keep else None

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.driver.open_contexts -= 1


@dataclass(eq=False)
class FakeBrowser:
    """A browser 'process' that can be disconnected to simulate a crash."""

    driver: FakeDriver
    number: int
    spec: BrowserSpec
    connected: bool = True
    closed: bool = False

    def is_connected(self) -> bool:
        return self.connected and not self.closed

    async def new_context(self, options: ContextOptions) -> FakeContext:
        if not self.is_connected():
            raise ActionError("Target page, context or browser has been closed")
        context = FakeContext(self.driver, self, options, self.driver.capabilities(self.spec))
        self.driver.contexts.append(context)
        self.driver.open_contexts += 1
        self.driver.peak_contexts = max(self.driver.peak_contexts, self.driver.open_contexts)
        return context

    async def close(self) -> None:
        self.closed = True


class FakeDriver:
    """Launches :class:`FakeBrowser` objects; see the module documentation."""

    name: Final = "fake"

    def __init__(
        self,
        *,
        values: Mapping[str, str] | None = None,
        counts: Mapping[str, int] | None = None,
        fail: Mapping[str, int] | None = None,
        delay: float = 0.0,
        launch_delay: float = 0.0,
        launch_failures: int = 0,
        on_call: Callable[[Call], None] | None = None,
        title: str = "Fake page",
    ) -> None:
        self.values: dict[str, str] = dict(values or {})
        self.counts: dict[str, int] = dict(counts or {})
        self.fail: dict[str, int] = dict(fail or {})
        self.delay = delay
        self.launch_delay = launch_delay
        self.launch_failures = launch_failures
        self.on_call = on_call
        self.title = title
        self.calls: list[Call] = []
        self.browsers: list[FakeBrowser] = []
        self.contexts: list[FakeContext] = []
        self.launch_options: list[LaunchOptions] = []
        self.endpoints: list[str] = []
        self.open_contexts = 0
        self.peak_contexts = 0
        self.started = False
        self.stopped = False

    @property
    def actions(self) -> list[str]:
        """The names of every recorded call, in order."""
        return [call.name for call in self.calls]

    def capabilities(self, spec: BrowserSpec) -> Capabilities:
        return Capabilities.everything(self.name, spec.name)

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def launch(self, spec: BrowserSpec, options: LaunchOptions) -> FakeBrowser:
        if self.launch_delay:
            await asyncio.sleep(self.launch_delay)
        if self.launch_failures:
            self.launch_failures -= 1
            raise BrowserLaunchError(f"could not launch a browser: {spec.name} failed on purpose")
        self.launch_options.append(options)
        browser = FakeBrowser(self, len(self.browsers), spec)
        self.browsers.append(browser)
        return browser

    async def connect(self, spec: BrowserSpec, endpoint: str) -> FakeBrowser:
        self.endpoints.append(endpoint)
        return await self.launch(spec, LaunchOptions())

    async def _record(self, call: Call) -> None:
        self.calls.append(call)
        if self.on_call is not None:
            self.on_call(call)
        if self.delay:
            await asyncio.sleep(self.delay)
        remaining = self.fail.get(call.name, 0)
        if remaining:
            if remaining > 0:
                self.fail[call.name] = remaining - 1
            raise ActionError(f"{call.name} failed on purpose")
