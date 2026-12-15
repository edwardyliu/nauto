"""The driver port: what nauto needs from a browser automation backend.

The API (:mod:`nauto.api`) and the engine talk to browsers only through these protocols.
A driver adapts one backend to them: :mod:`nauto.drivers.playwright` (Playwright) and
:mod:`nauto.drivers.fake` (in memory, for tests).

Rules every driver follows:

* **Locators, not strings.** Element operations take a
  :class:`~nauto.core.locators.Locator`; the driver compiles it.
* **Auto-waiting.** Element actions wait until the element is attached, visible, stable,
  enabled and receives events (or ``force``); reads wait until it is attached. Unless the
  locator ends with ``nth``, an element operation that matches several elements fails
  with code ``AMBIGUOUS_LOCATOR``.
* **Milliseconds.** Every ``timeout_ms`` is in milliseconds; ``None`` uses the context's
  defaults (:class:`~nauto.core.options.ContextOptions`).
* **nauto errors only.** Failures raise :class:`~nauto.core.errors.ActionError`,
  :class:`~nauto.core.errors.TimeoutError` or, for expectations,
  :class:`~nauto.core.errors.CheckError`, with a short message and a precise ``code``.
  A backend's own exceptions never escape.
* **Capabilities.** Optional features are declared in :class:`~nauto.core.capabilities.
  Capabilities`; the API checks them before calling.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from nauto.core.capabilities import Capabilities
from nauto.core.locators import Locator
from nauto.core.options import ContextOptions, LaunchOptions
from nauto.core.specs import BrowserSpec

__all__ = [
    "BrowserHandle",
    "Checked",
    "Condition",
    "ContextHandle",
    "Count",
    "DialogEvent",
    "Download",
    "Driver",
    "ElementState",
    "FetchResult",
    "Hidden",
    "InterceptedRequest",
    "LoadState",
    "Modifier",
    "MouseButton",
    "PageHandle",
    "ResponseEvent",
    "RouteHandler",
    "TextMatches",
    "UrlMatcher",
    "ValueMatches",
    "Visible",
    "WaitUntil",
    "is_ui_event",
]

MouseButton = Literal["left", "right", "middle"]
Modifier = Literal["Alt", "Control", "ControlOrMeta", "Meta", "Shift"]
ElementState = Literal["attached", "detached", "visible", "hidden"]
WaitUntil = Literal["load", "domcontentloaded", "networkidle", "commit"]
LoadState = Literal["load", "domcontentloaded", "networkidle"]
UrlMatcher = Callable[[str], bool]
"""Decides whether a URL is matched (patterns are compiled by the API)."""

_UI_EVENT_PREFIXES: Final = ("mouse", "pointer", "key", "touch", "drag", "device")
_UI_EVENTS: Final = frozenset(
    {"click", "auxclick", "dblclick", "contextmenu", "wheel", "focus", "blur", "drop", "textInput"}
)


def is_ui_event(name: str) -> bool:
    """Whether a DOM event of this name is a standard UI event that drivers fire with its
    own class (``MouseEvent``, ``KeyboardEvent`` ...); other names become a
    ``CustomEvent`` whose ``detail`` comes from the init dict."""
    return name.startswith(_UI_EVENT_PREFIXES) or name in _UI_EVENTS


# ---------------------------------------------------------------- expectations
@dataclass(frozen=True, slots=True)
class Visible:
    """The element is visible."""


@dataclass(frozen=True, slots=True)
class Hidden:
    """The element is hidden or absent."""


@dataclass(frozen=True, slots=True)
class TextMatches:
    """The element's text contains ``text`` (equals it with ``exact``), or matches a
    regex."""

    text: str | re.Pattern[str]
    exact: bool = False


@dataclass(frozen=True, slots=True)
class ValueMatches:
    """The input's value equals ``value`` (or matches a regex)."""

    value: str | re.Pattern[str]


@dataclass(frozen=True, slots=True)
class Checked:
    """The checkbox is checked (or unchecked)."""

    checked: bool = True


@dataclass(frozen=True, slots=True)
class Count:
    """Exactly ``count`` elements match."""

    count: int


Condition = Visible | Hidden | TextMatches | ValueMatches | Checked | Count
"""What :meth:`PageHandle.expect` waits for (retrying until its timeout)."""


# ---------------------------------------------------------------- events and network
class InterceptedRequest(Protocol):
    """A request paused by a route handler; the handler must settle it exactly once."""

    @property
    def url(self) -> str: ...

    @property
    def method(self) -> str: ...

    @property
    def resource_type(self) -> str: ...

    async def abort(self) -> None:
        """Fail the request (as if blocked by the client)."""
        ...

    async def fulfill(
        self, *, status: int, headers: Mapping[str, str], body: bytes, content_type: str
    ) -> None:
        """Answer with this response instead of the network."""
        ...

    async def fallback(self) -> None:
        """Leave it to the next handler, or the network."""
        ...


RouteHandler = Callable[[InterceptedRequest], Awaitable[None]]


class ResponseEvent(Protocol):
    """A response the page received."""

    @property
    def url(self) -> str: ...

    @property
    def status(self) -> int: ...

    @property
    def method(self) -> str: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    async def body(self) -> bytes:
        """The body; empty for redirects and aborted requests."""
        ...


class DialogEvent(Protocol):
    """An ``alert``, ``confirm``, ``prompt`` or ``beforeunload`` dialog."""

    @property
    def type(self) -> str: ...

    @property
    def message(self) -> str: ...

    async def accept(self, text: str = "") -> None: ...

    async def dismiss(self) -> None: ...


class Download(Protocol):
    """A finished download."""

    @property
    def suggested_filename(self) -> str: ...

    async def failure(self) -> str | None: ...

    async def save_as(self, path: Path) -> None: ...

    async def read(self) -> bytes: ...


@dataclass(frozen=True, slots=True)
class FetchResult:
    """One HTTP response from :meth:`ContextHandle.fetch` (redirects not followed)."""

    url: str
    status: int
    headers: Mapping[str, str]
    body: bytes


# ---------------------------------------------------------------- handles
class PageHandle(Protocol):
    """One tab."""

    @property
    def capabilities(self) -> Capabilities: ...

    @property
    def url(self) -> str: ...

    @property
    def native(self) -> Any:
        """The backend's own page object (for escape hatches)."""
        ...

    def is_closed(self) -> bool: ...

    async def title(self) -> str: ...

    async def content(self) -> str: ...

    async def close(self) -> None: ...

    async def bring_to_front(self) -> None: ...

    # --- navigation
    async def goto(self, url: str, *, wait_until: WaitUntil, timeout_ms: float | None) -> None: ...

    async def reload(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None: ...

    async def back(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None: ...

    async def forward(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None: ...

    async def wait_for_url(
        self, matcher: UrlMatcher, *, wait_until: WaitUntil, timeout_ms: float | None
    ) -> None: ...

    async def wait_for_load_state(self, state: LoadState, *, timeout_ms: float | None) -> None: ...

    async def expect_title(self, title: str | re.Pattern[str], *, timeout_ms: float | None) -> None:
        """Wait until the title equals ``title`` (or matches a regex); else CheckError."""
        ...

    # --- JavaScript
    async def evaluate(self, expression: str, arg: Any = None) -> Any: ...

    # --- elements: queries (no waiting)
    async def count(self, locator: Locator) -> int: ...

    async def is_visible(self, locator: Locator) -> bool: ...

    async def evaluate_all(self, locator: Locator, expression: str, arg: Any = None) -> Any:
        """Run ``expression`` with the list of matching elements as its first argument."""
        ...

    # --- elements: reads (wait for the element to be attached)
    async def wait_for(
        self, locator: Locator, *, state: ElementState, timeout_ms: float | None
    ) -> None: ...

    async def inner_text(self, locator: Locator, *, timeout_ms: float | None) -> str: ...

    async def inner_html(self, locator: Locator, *, timeout_ms: float | None) -> str: ...

    async def attribute(
        self, locator: Locator, name: str, *, timeout_ms: float | None
    ) -> str | None: ...

    async def input_value(self, locator: Locator, *, timeout_ms: float | None) -> str: ...

    async def is_enabled(self, locator: Locator, *, timeout_ms: float | None) -> bool: ...

    async def is_checked(self, locator: Locator, *, timeout_ms: float | None) -> bool: ...

    async def bounding_box(
        self, locator: Locator, *, timeout_ms: float | None
    ) -> dict[str, float] | None: ...

    async def evaluate_element(
        self, locator: Locator, expression: str, arg: Any = None, *, timeout_ms: float | None
    ) -> Any: ...

    async def screenshot_element(self, locator: Locator, *, timeout_ms: float | None) -> bytes:
        """A PNG of the element."""
        ...

    # --- elements: actions (wait until actionable)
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
    ) -> None: ...

    async def dblclick(
        self,
        locator: Locator,
        *,
        button: MouseButton,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None: ...

    async def hover(
        self,
        locator: Locator,
        *,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None: ...

    async def fill(self, locator: Locator, value: str, *, timeout_ms: float | None) -> None: ...

    async def type(
        self, locator: Locator, text: str, *, delay_ms: float, timeout_ms: float | None
    ) -> None:
        """Focus the element and type ``text`` key by key."""
        ...

    async def press(self, locator: Locator, key: str, *, timeout_ms: float | None) -> None: ...

    async def clear(self, locator: Locator, *, timeout_ms: float | None) -> None: ...

    async def set_checked(
        self, locator: Locator, checked: bool, *, timeout_ms: float | None
    ) -> None: ...

    async def select_option(
        self,
        locator: Locator,
        *,
        value: str | Sequence[str] | None,
        label: str | Sequence[str] | None,
        index: int | Sequence[int] | None,
        timeout_ms: float | None,
    ) -> list[str]: ...

    async def set_input_files(
        self, locator: Locator, files: Sequence[Path], *, timeout_ms: float | None
    ) -> None: ...

    async def focus(self, locator: Locator, *, timeout_ms: float | None) -> None: ...

    async def blur(self, locator: Locator, *, timeout_ms: float | None) -> None: ...

    async def scroll_into_view(self, locator: Locator, *, timeout_ms: float | None) -> None: ...

    async def drag_to(
        self, source: Locator, target: Locator, *, steps: int, timeout_ms: float | None
    ) -> None: ...

    async def dispatch_event(
        self,
        locator: Locator,
        event: str,
        init: Mapping[str, Any],
        *,
        timeout_ms: float | None,
    ) -> None:
        """Fire ``event`` with its proper event class (``MouseEvent`` for ``click`` ...)."""
        ...

    # --- expectations
    async def expect(
        self, locator: Locator, condition: Condition, *, timeout_ms: float | None
    ) -> None:
        """Wait until ``condition`` holds for ``locator``; else :class:`CheckError`."""
        ...

    # --- keyboard and mouse
    async def key_press(self, key: str) -> None: ...

    async def key_type(self, text: str, *, delay_ms: float) -> None: ...

    async def key_down(self, key: str) -> None: ...

    async def key_up(self, key: str) -> None: ...

    async def mouse_move(self, x: float, y: float, *, steps: int) -> None: ...

    async def mouse_down(self, *, button: MouseButton) -> None: ...

    async def mouse_up(self, *, button: MouseButton) -> None: ...

    async def mouse_click(
        self, x: float, y: float, *, button: MouseButton, click_count: int
    ) -> None: ...

    async def mouse_wheel(self, dx: float, dy: float) -> None: ...

    # --- viewport and capture
    async def set_viewport(self, width: int, height: int) -> None: ...

    async def screenshot(self, *, full_page: bool, timeout_ms: float | None) -> bytes:
        """A PNG of the viewport (or the whole page)."""
        ...

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes:
        """A JPEG of the viewport that leaves the page's styles and animations alone."""
        ...

    async def pdf(self) -> bytes: ...

    async def expect_download(
        self, trigger: Callable[[], Awaitable[None]], *, timeout_ms: float
    ) -> Download:
        """Run ``trigger`` and return the download it starts."""
        ...

    # --- network and events
    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None: ...

    async def set_extra_headers(self, headers: Mapping[str, str]) -> None: ...

    def on_response(self, callback: Callable[[ResponseEvent], None]) -> None: ...

    def on_dialog(self, callback: Callable[[DialogEvent], Awaitable[None]]) -> None:
        """Handle every dialog with ``callback`` (which must accept or dismiss it)."""
        ...


class ContextHandle(Protocol):
    """One isolated context: cookies, storage, cache and its pages."""

    @property
    def capabilities(self) -> Capabilities: ...

    @property
    def native(self) -> Any:
        """The backend's own context object (for escape hatches)."""
        ...

    @property
    def pages(self) -> Sequence[PageHandle]:
        """Open pages, oldest first (the same handle object for the same page)."""
        ...

    async def new_page(self) -> PageHandle: ...

    def on_page(self, callback: Callable[[PageHandle], None]) -> None:
        """Called for every page the context opens (also popups and new tabs)."""
        ...

    async def cookies(self, urls: Sequence[str] | None) -> list[dict[str, Any]]: ...

    async def add_cookies(self, cookies: Sequence[Mapping[str, Any]]) -> None: ...

    async def clear_cookies(self) -> None: ...

    async def storage_state(self) -> dict[str, Any]:
        """Cookies and local storage, in the ``storage_state`` file format."""
        ...

    async def set_extra_headers(self, headers: Mapping[str, str]) -> None: ...

    async def set_offline(self, offline: bool) -> None: ...

    async def grant_permissions(
        self, permissions: Sequence[str], *, origin: str | None
    ) -> None: ...

    async def set_geolocation(self, latitude: float, longitude: float, accuracy: float) -> None: ...

    async def add_init_script(self, script: str) -> None: ...

    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None: ...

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
        """One HTTP request with the context's cookies; redirects are returned, not
        followed (the API checks every hop against the network policy)."""
        ...

    async def start_tracing(self) -> None: ...

    async def stop_tracing(self, *, keep: bool) -> bytes | None:
        """Stop tracing; the trace (a zip) if ``keep``."""
        ...

    async def close(self) -> None: ...


class BrowserHandle(Protocol):
    """A running browser process."""

    def is_connected(self) -> bool: ...

    async def new_context(self, options: ContextOptions) -> ContextHandle: ...

    async def close(self) -> None: ...


class Driver(Protocol):
    """Launches browsers of the specs it supports."""

    @property
    def name(self) -> str: ...

    def capabilities(self, spec: BrowserSpec) -> Capabilities: ...

    async def start(self) -> None:
        """Prepare the backend (idempotent)."""
        ...

    async def stop(self) -> None: ...

    async def launch(self, spec: BrowserSpec, options: LaunchOptions) -> BrowserHandle:
        """Start a browser; :class:`~nauto.core.errors.BrowserLaunchError` on failure."""
        ...

    async def connect(self, spec: BrowserSpec, endpoint: str) -> BrowserHandle:
        """Attach to a browser that is already running at ``endpoint`` (a CDP or
        Playwright URL, or a WebDriver BiDi WebSocket). Closing the handle disconnects
        without stopping that browser."""
        ...
