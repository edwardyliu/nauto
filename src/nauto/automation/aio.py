"""The asynchronous automation API.

These classes are the implementation; :mod:`nauto.automation.sync` holds the
synchronous classes scripts normally use (``Browser``, ``Page``, ``Frame``, ``Element``),
generated from this module with identical methods and documentation.

* :class:`AsyncBrowser` is a browser **session**: an isolated context with its own
  cookies, storage and cache, holding one or more pages (tabs).
* :class:`AsyncPage` is a tab. Most methods take a **selector** and act on the first
  element it matches, after waiting for that element to be ready (attached, visible,
  stable, enabled), so scripts rarely need explicit waits.
* :class:`AsyncFrame` gives the same selector-based methods inside an ``<iframe>``.
* :class:`AsyncElement` is a handle to one element (looked up again on every use), with
  the same actions without a selector, plus ``find``/``all`` to search inside it.

Selectors are Playwright selectors: CSS by default (``#id``, ``.class``, ``a[href]``);
``text=Sign in``, ``role=button[name="Save"]``, ``xpath=//td[2]`` and the other engines;
strings starting with ``/``, ``(`` or ``..`` are XPath. Chain them with ``>>``.

Every action is recorded as a step (shown live in the job service and in reports) and
fails with :class:`nauto.ActionError`, :class:`nauto.TimeoutError` or, for ``assert_*``
checks, :class:`nauto.CheckError`. Timeouts are in **seconds**; ``None`` uses the run's
defaults (``step_timeout``, ``navigation_timeout``).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, TypeGuard, cast
from urllib.parse import urljoin

from playwright.async_api import BrowserContext, Dialog, FrameLocator, Locator, Route, expect
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page as PlaywrightPage
from playwright.async_api import Response as PlaywrightResponse

from nauto.automation.context import RunContext, action
from nauto.engine.matching import glob_match
from nauto.engine.playwright_backend import normalize_selector
from nauto.errors import ActionError
from nauto.errors import TimeoutError as NautoTimeoutError
from nauto.results import Artifact

__all__ = [
    "AsyncBrowser",
    "AsyncElement",
    "AsyncFrame",
    "AsyncPage",
    "DialogAction",
    "Each",
    "ElementState",
    "FormValue",
    "LoadState",
    "Modifier",
    "MouseButton",
    "ResourceType",
    "Response",
    "UrlPattern",
    "WaitUntil",
    "each",
]

MouseButton = Literal["left", "right", "middle"]
Modifier = Literal["Alt", "Control", "ControlOrMeta", "Meta", "Shift"]
ElementState = Literal["attached", "detached", "visible", "hidden"]
WaitUntil = Literal["load", "domcontentloaded", "networkidle", "commit"]
LoadState = Literal["load", "domcontentloaded", "networkidle"]
ResourceType = Literal[
    "document",
    "stylesheet",
    "image",
    "media",
    "font",
    "script",
    "xhr",
    "fetch",
    "websocket",
    "other",
]
DialogAction = Literal["accept", "dismiss"]
UrlPattern = str | re.Pattern[str]
"""A URL pattern: a string where ``*`` matches any characters, or a compiled regex
(``re.compile(...)``, matched anywhere in the URL)."""
FormValue = str | int | float | bool | Path | Sequence[str]
"""A value for :meth:`AsyncPage.fill_form`: text (or a number) for inputs and text areas,
``True``/``False`` for checkboxes and radio buttons, an option value (or a list of them)
for ``<select>``, a path (or list of paths) for file inputs."""

MAX_CAPTURED: Final = 500
"""Responses kept per page by :meth:`AsyncPage.capture_responses`."""
MAX_CAPTURED_BODY: Final = 10 * 1024 * 1024
MAX_REDIRECTS: Final = 10
_EXTRACT_SUFFIX: Final = re.compile(
    r"^(?P<selector>.*?)::(?:attr\((?P<attr>[A-Za-z_:][-A-Za-z0-9_:.]*)\)|(?P<kind>text|html))$"
)
_TYPED_EVENT_PREFIXES: Final = ("mouse", "pointer", "key", "touch", "drag", "device")
_TYPED_EVENTS: Final = frozenset(
    {"click", "auxclick", "dblclick", "contextmenu", "wheel", "focus", "blur", "drop", "textInput"}
)

_JS_KIND: Final = """element => {
  const tag = element.tagName.toLowerCase();
  if (tag === 'input') return (element.getAttribute('type') || 'text').toLowerCase();
  return tag;
}"""
_JS_TABLE: Final = """table => {
  const rows = Array.from(table.querySelectorAll(
    ':scope > thead > tr, :scope > tbody > tr, :scope > tr, :scope > tfoot > tr'));
  return rows.map(row => Array.from(row.cells).map(cell => cell.innerText.trim()));
}"""
_JS_READ_ALL: Final = """(elements, how) => elements.map(element => {
  if (how.attr !== null) return element.getAttribute(how.attr);
  if (how.kind === 'html') return element.innerHTML;
  return (element.innerText ?? element.textContent ?? '').trim();
})"""
_JS_LINKS: Final = """elements => elements.map(element => ({
  text: (element.innerText ?? element.textContent ?? '').trim(),
  url: element.href ? String(element.href) : (element.getAttribute('href') || ''),
}))"""


@dataclass(frozen=True, slots=True)
class Response:
    """An HTTP response: from :meth:`AsyncPage.fetch` or captured from the page's own
    requests (:meth:`AsyncPage.capture_responses`)."""

    url: str
    status: int
    headers: Mapping[str, str]
    body: bytes = field(repr=False)
    method: str = "GET"

    @property
    def ok(self) -> bool:
        """True for 2xx statuses."""
        return 200 <= self.status < 300

    def text(self, encoding: str = "utf-8") -> str:
        """The body decoded as text."""
        return self.body.decode(encoding, errors="replace")

    def json(self) -> Any:
        """The body parsed as JSON."""
        return json.loads(self.body)


@dataclass(frozen=True, slots=True)
class Each:
    """Marks a repeated group in an :meth:`AsyncPage.extract` schema."""

    selector: str
    schema: Mapping[str, Any]


def each(selector: str, schema: Mapping[str, Any]) -> Each:
    """In :meth:`AsyncPage.extract`, extract ``schema`` for every element matching
    ``selector`` (selectors in the schema are relative to that element)::

        page.extract({"products": nauto.each(".product", {"name": "h2", "url": "a::attr(href)"})})
    """
    return Each(selector, schema)


def _ms(seconds: float | None) -> float | None:
    return None if seconds is None else seconds * 1000


def _url_matcher(pattern: UrlPattern) -> Callable[[str], bool]:
    if isinstance(pattern, re.Pattern):
        regex = pattern
        return lambda url: regex.search(url) is not None
    text = pattern
    return lambda url: glob_match(text, url)


def _split_extract(spec: str) -> tuple[str, dict[str, str | None]]:
    """``"a::attr(href)"`` -> (``"a"``, attr href); ``"h1::html"``; default is text."""
    match = _EXTRACT_SUFFIX.match(spec)
    if match is None:
        return spec, {"attr": None, "kind": "text"}
    return match["selector"] or ":scope", {"attr": match["attr"], "kind": match["kind"] or "text"}


def _rows_to_dicts(cells: list[list[str]]) -> list[dict[str, str]]:
    if not cells:
        return []
    names: list[str] = []
    seen: dict[str, int] = {}
    for position, heading in enumerate(cells[0], start=1):
        name = heading or f"column_{position}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        names.append(name)
    return [
        {name: (row[index] if index < len(row) else "") for index, name in enumerate(names)}
        for row in cells[1:]
    ]


# ====================================================================== elements
class AsyncElement:
    """One element on the page, found by a selector and looked up again on every use.

    Get one with ``page.find(selector)``, ``page.all(selector)`` or the ``get_by_*``
    methods. Its actions are those of the page without the selector argument; ``find``,
    ``all`` and ``extract`` search inside the element.
    """

    __slots__ = ("_ctx", "_description", "_locator")

    def __init__(self, locator: Locator, ctx: RunContext, description: str) -> None:
        self._locator = locator
        self._ctx = ctx
        self._description = description

    def __repr__(self) -> str:
        return f"<Element {self._description}>"

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        return self._description

    @property
    def locator(self) -> Locator:
        """The underlying Playwright ``Locator`` (async API), for anything nauto lacks."""
        return self._locator

    # ------------------------------------------------------------ searching inside
    def find(self, selector: str) -> AsyncElement:
        """The first element matching ``selector`` inside this element."""
        locator = self._locator.locator(normalize_selector(selector)).first
        return AsyncElement(locator, self._ctx, f"{self._description} >> {selector}")

    async def all(self, selector: str) -> list[AsyncElement]:
        """Every element matching ``selector`` inside this element right now."""
        locators = await self._locator.locator(normalize_selector(selector)).all()
        return [
            AsyncElement(locator, self._ctx, f"{self._description} >> {selector} >> nth={n}")
            for n, locator in enumerate(locators)
        ]

    async def count(self, selector: str) -> int:
        """How many elements inside this element match ``selector`` (no waiting)."""
        return await self._locator.locator(normalize_selector(selector)).count()

    async def texts(self, selector: str) -> list[str]:
        """The visible text of every element matching ``selector`` inside this one."""
        return await _read_all(self._locator.locator(normalize_selector(selector)), None, "text")

    async def extract(self, schema: Mapping[str, Any]) -> dict[str, Any]:
        """Extract structured data from inside this element; see :meth:`AsyncPage.extract`."""
        return await _extract(self._locator, schema)

    # ------------------------------------------------------------ reading
    async def text(self, *, timeout: float | None = None) -> str:
        """The element's visible text (``innerText``), trimmed; waits for it to exist."""
        return (await self._locator.inner_text(timeout=_ms(timeout))).strip()

    async def html(self, *, timeout: float | None = None) -> str:
        """The element's inner HTML."""
        return await self._locator.inner_html(timeout=_ms(timeout))

    async def attr(self, name: str, *, timeout: float | None = None) -> str | None:
        """An attribute's value, or ``None`` if the element does not have it."""
        return await self._locator.get_attribute(name, timeout=_ms(timeout))

    async def value(self, *, timeout: float | None = None) -> str:
        """The current value of an ``<input>``, ``<textarea>`` or ``<select>``."""
        return await self._locator.input_value(timeout=_ms(timeout))

    async def exists(self, *, timeout: float = 0) -> bool:
        """Whether the element is in the page; with ``timeout``, waits up to that long."""
        return await _appears(self._locator, "attached", timeout)

    async def is_visible(self, *, timeout: float = 0) -> bool:
        """Whether the element is visible; with ``timeout``, waits up to that long."""
        return await _appears(self._locator, "visible", timeout)

    async def is_enabled(self, *, timeout: float | None = None) -> bool:
        """Whether the element is enabled (waits for it to exist)."""
        return await self._locator.is_enabled(timeout=_ms(timeout))

    async def is_checked(self, *, timeout: float | None = None) -> bool:
        """Whether a checkbox or radio button is checked (waits for it to exist)."""
        return await self._locator.is_checked(timeout=_ms(timeout))

    async def box(self, *, timeout: float | None = None) -> dict[str, float] | None:
        """The element's position and size (``x``, ``y``, ``width``, ``height`` in CSS
        pixels), or ``None`` if it is not visible."""
        box = await self._locator.bounding_box(timeout=_ms(timeout))
        if box is None:
            return None
        return {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]}

    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        """Run a JavaScript function with the element as its first argument and return
        the (JSON-serialisable) result: ``element.evaluate("e => e.dataset.id")``."""
        return await self._locator.evaluate(expression, arg)

    # ------------------------------------------------------------ actions
    @action()
    async def click(
        self,
        *,
        button: MouseButton = "left",
        count: int = 1,
        modifiers: Sequence[Modifier] = (),
        position: tuple[float, float] | None = None,
        force: bool = False,
        timeout: float | None = None,
    ) -> None:
        """Click the element (``count=2`` double-clicks; ``position`` is relative to its
        top-left corner; ``force`` skips the actionability checks)."""
        await self._locator.click(
            button=button,
            click_count=count,
            modifiers=list(modifiers) or None,
            position=cast(Any, {"x": position[0], "y": position[1]}) if position else None,
            force=force,
            timeout=_ms(timeout),
        )

    @action()
    async def double_click(
        self,
        *,
        button: MouseButton = "left",
        modifiers: Sequence[Modifier] = (),
        timeout: float | None = None,
    ) -> None:
        """Double-click the element."""
        await self._locator.dblclick(
            button=button, modifiers=list(modifiers) or None, timeout=_ms(timeout)
        )

    @action()
    async def right_click(self, *, timeout: float | None = None) -> None:
        """Right-click the element (opens its context menu)."""
        await self._locator.click(button="right", timeout=_ms(timeout))

    @action()
    async def hover(self, *, timeout: float | None = None) -> None:
        """Move the mouse over the element."""
        await self._locator.hover(timeout=_ms(timeout))

    @action()
    async def fill(self, value: str, *, timeout: float | None = None) -> None:
        """Replace the value of an input, text area or editable element in one go.

        The value is never logged."""
        await self._locator.fill(str(value), timeout=_ms(timeout))

    @action()
    async def type(self, text: str, *, delay: float = 0.03, timeout: float | None = None) -> None:
        """Type ``text`` key by key, like a person (``delay`` seconds between keys), for
        pages that react to each keystroke. The text is never logged."""
        await self._locator.press_sequentially(text, delay=delay * 1000, timeout=_ms(timeout))

    @action()
    async def press(self, key: str, *, timeout: float | None = None) -> None:
        """Focus the element and press a key or chord: ``Enter``, ``Tab``, ``Control+A``,
        ``Shift+ArrowDown``, ``Meta+V``."""
        await self._locator.press(key, timeout=_ms(timeout))

    @action()
    async def clear(self, *, timeout: float | None = None) -> None:
        """Empty an input or text area."""
        await self._locator.clear(timeout=_ms(timeout))

    @action()
    async def check(self, *, timeout: float | None = None) -> None:
        """Check a checkbox or select a radio button."""
        await self._locator.check(timeout=_ms(timeout))

    @action()
    async def uncheck(self, *, timeout: float | None = None) -> None:
        """Uncheck a checkbox."""
        await self._locator.uncheck(timeout=_ms(timeout))

    @action()
    async def set_checked(self, checked: bool, *, timeout: float | None = None) -> None:
        """Check or uncheck a checkbox."""
        await self._locator.set_checked(checked, timeout=_ms(timeout))

    @action()
    async def select(
        self,
        value: str | Sequence[str] | None = None,
        *,
        label: str | Sequence[str] | None = None,
        index: int | Sequence[int] | None = None,
        timeout: float | None = None,
    ) -> list[str]:
        """Choose options of a ``<select>`` by value, visible ``label`` or ``index``;
        returns the selected values."""
        if value is None and label is None and index is None:
            raise ValueError("select() needs a value, label or index")
        return await self._locator.select_option(
            value=value, label=label, index=index, timeout=_ms(timeout)
        )

    @action()
    async def upload(
        self, files: str | Path | Sequence[str | Path], *, timeout: float | None = None
    ) -> None:
        """Set the file(s) of an ``<input type=file>``; an empty list clears it."""
        await self._locator.set_input_files(files, timeout=_ms(timeout))

    @action()
    async def focus(self, *, timeout: float | None = None) -> None:
        """Focus the element."""
        await self._locator.focus(timeout=_ms(timeout))

    @action()
    async def blur(self, *, timeout: float | None = None) -> None:
        """Remove focus from the element."""
        await self._locator.blur(timeout=_ms(timeout))

    @action()
    async def scroll_into_view(self, *, timeout: float | None = None) -> None:
        """Scroll the page (and any scrollable parents) until the element is visible."""
        await self._locator.scroll_into_view_if_needed(timeout=_ms(timeout))

    @action()
    async def drag_to(
        self, target: AsyncElement | str, *, steps: int = 5, timeout: float | None = None
    ) -> None:
        """Drag this element onto ``target`` (an element or a selector), firing mouse and
        HTML5 drag-and-drop events."""
        if isinstance(target, str):
            destination = self._locator.page.locator(normalize_selector(target)).first
        else:
            destination = target._locator
        await self._locator.drag_to(destination, steps=steps, timeout=_ms(timeout))

    @action()
    async def dispatch(
        self,
        event: str,
        detail: Any = None,
        *,
        init: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Fire a DOM event on the element. Standard events (``change``, ``input``,
        ``click``, ``keydown`` ...) get their proper class and the fields of ``init``; any
        other name is sent as a ``CustomEvent`` whose ``detail`` is ``detail`` (any
        JSON-serialisable value)."""
        if event.startswith(_TYPED_EVENT_PREFIXES) or event in _TYPED_EVENTS:
            await self._locator.dispatch_event(event, dict(init or {}), timeout=_ms(timeout))
            return
        await self._locator.evaluate(
            "(element, [type, detail, init]) => element.dispatchEvent(new CustomEvent(type, "
            "{bubbles: true, cancelable: true, composed: true, ...init, detail}))",
            [event, detail, dict(init or {})],
            timeout=_ms(timeout),
        )

    @action()
    async def wait_for(
        self, state: ElementState = "visible", *, timeout: float | None = None
    ) -> None:
        """Wait until the element is ``visible`` (default), ``hidden``, ``attached`` (in
        the page) or ``detached`` (gone)."""
        await self._locator.wait_for(state=state, timeout=_ms(timeout))

    @action()
    async def screenshot(self, name: str = "element", *, timeout: float | None = None) -> Artifact:
        """Save a PNG of just this element as an artifact."""
        data = await self._locator.screenshot(type="png", timeout=_ms(timeout))
        return await self._ctx.save(
            name=name, kind="screenshot", data=data, media_type="image/png", extension="png"
        )

    # ------------------------------------------------------------ checks
    @action()
    async def assert_visible(self, *, timeout: float | None = None) -> None:
        """Fail unless the element becomes visible within the timeout."""
        await expect(self._locator).to_be_visible(timeout=_ms(timeout))

    @action()
    async def assert_hidden(self, *, timeout: float | None = None) -> None:
        """Fail unless the element is hidden or absent within the timeout."""
        await expect(self._locator).to_be_hidden(timeout=_ms(timeout))

    @action()
    async def assert_text(
        self, text: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None
    ) -> None:
        """Fail unless the element's text contains ``text`` (equals it with ``exact``, or
        matches a regex) within the timeout."""
        if exact:
            await expect(self._locator).to_have_text(text, timeout=_ms(timeout))
        else:
            await expect(self._locator).to_contain_text(text, timeout=_ms(timeout))

    @action()
    async def assert_value(
        self, value: str | re.Pattern[str], *, timeout: float | None = None
    ) -> None:
        """Fail unless the input's value equals ``value`` (or matches a regex)."""
        await expect(self._locator).to_have_value(value, timeout=_ms(timeout))

    @action()
    async def assert_checked(self, checked: bool = True, *, timeout: float | None = None) -> None:
        """Fail unless the checkbox is checked (or unchecked with ``checked=False``)."""
        await expect(self._locator).to_be_checked(checked=checked, timeout=_ms(timeout))

    # ------------------------------------------------------------ internals
    async def _kind(self, timeout: float | None) -> str:
        return cast(str, await self._locator.evaluate(_JS_KIND, timeout=_ms(timeout)))


async def _appears(locator: Locator, state: ElementState, timeout: float) -> bool:
    if timeout <= 0:
        if state == "attached":
            return await locator.count() > 0
        return await locator.is_visible()
    try:
        await locator.wait_for(state=state, timeout=timeout * 1000)
    except PlaywrightError:
        return False
    return True


async def _read_all(locator: Locator, attr: str | None, kind: str) -> list[Any]:
    values = await locator.evaluate_all(_JS_READ_ALL, {"attr": attr, "kind": kind})
    return list(values)


async def _read_one(scope: Locator, spec: str) -> Any:
    selector, how = _split_extract(spec)
    values = await _read_all(
        scope.locator(normalize_selector(selector)).first, how["attr"], how["kind"] or "text"
    )
    return values[0] if values else None


async def _extract(scope: Locator, schema: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, spec in schema.items():
        if isinstance(spec, str):
            result[key] = await _read_one(scope, spec)
        elif isinstance(spec, Each):
            matches = await scope.locator(normalize_selector(spec.selector)).all()
            result[key] = [await _extract(match, spec.schema) for match in matches]
        elif isinstance(spec, list) and len(spec) == 1 and isinstance(spec[0], str):
            selector, how = _split_extract(spec[0])
            locator = scope.locator(normalize_selector(selector))
            result[key] = await _read_all(locator, how["attr"], how["kind"] or "text")
        elif isinstance(spec, Mapping):
            result[key] = await _extract(scope, spec)
        else:
            raise TypeError(
                f"extract(): {key!r} must be a selector string, [selector], nauto.each(...) "
                f"or a nested dict, not {type(spec).__name__}"
            )
    return result


# ====================================================================== scopes
class _Scope:
    """Selector-based methods shared by :class:`AsyncPage` and :class:`AsyncFrame`."""

    __slots__ = ()
    _ctx: RunContext

    def _matches(self, selector: str) -> Locator:
        raise NotImplementedError

    def _frame_locator(self, selector: str) -> FrameLocator:
        raise NotImplementedError

    def _by(self) -> PlaywrightPage | FrameLocator:
        raise NotImplementedError

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        first = args[0] if args else kwargs.get("selector", kwargs.get("url"))
        return first if isinstance(first, str) else None

    def _element(self, selector: str) -> AsyncElement:
        return AsyncElement(self._matches(selector).first, self._ctx, selector)

    def _root(self) -> Locator:
        return self._matches(":root")

    # ------------------------------------------------------------ finding
    def find(self, selector: str) -> AsyncElement:
        """The first element matching ``selector``, as an element handle.

        Nothing is looked up until the element is used, and it is looked up again on
        every use, so it keeps working while the page changes."""
        return self._element(selector)

    async def all(self, selector: str) -> list[AsyncElement]:
        """Every element matching ``selector`` right now, in document order (no waiting:
        wait for the content first if it loads late)::

            for card in page.all(".product"):
                print(card.find("h2").text())
        """
        locators = await self._matches(selector).all()
        return [
            AsyncElement(locator, self._ctx, f"{selector} >> nth={n}")
            for n, locator in enumerate(locators)
        ]

    def frame(self, selector: str) -> AsyncFrame:
        """The content of the ``<iframe>`` matching ``selector``, with the same
        selector-based methods (``frame("#payment").fill("#card", ...)``)."""
        return AsyncFrame(self._frame_locator(selector), self._ctx, selector)

    def get_by_text(self, text: str, *, exact: bool = False) -> AsyncElement:
        """The first element whose text contains ``text`` (equals it with ``exact``)."""
        locator = self._by().get_by_text(text, exact=exact).first
        return AsyncElement(locator, self._ctx, f"text={text!r}")

    def get_by_role(
        self, role: str, *, name: str | None = None, exact: bool = False
    ) -> AsyncElement:
        """The first element with an ARIA ``role`` (``button``, ``link``, ``textbox``,
        ``checkbox``, ``heading`` ...) and optionally an accessible ``name``."""
        locator = self._by().get_by_role(cast(Any, role), name=name, exact=exact).first
        described = f"role={role}" + (f"[name={name!r}]" if name is not None else "")
        return AsyncElement(locator, self._ctx, described)

    def get_by_label(self, text: str, *, exact: bool = False) -> AsyncElement:
        """The first form control whose ``<label>`` (or ``aria-label``) matches ``text``."""
        locator = self._by().get_by_label(text, exact=exact).first
        return AsyncElement(locator, self._ctx, f"label={text!r}")

    def get_by_placeholder(self, text: str, *, exact: bool = False) -> AsyncElement:
        """The first input whose placeholder matches ``text``."""
        locator = self._by().get_by_placeholder(text, exact=exact).first
        return AsyncElement(locator, self._ctx, f"placeholder={text!r}")

    def get_by_test_id(self, test_id: str) -> AsyncElement:
        """The first element with ``data-testid="<test_id>"``."""
        locator = self._by().get_by_test_id(test_id).first
        return AsyncElement(locator, self._ctx, f"test-id={test_id!r}")

    # ------------------------------------------------------------ actions
    @action()
    async def click(
        self,
        selector: str,
        *,
        button: MouseButton = "left",
        count: int = 1,
        modifiers: Sequence[Modifier] = (),
        position: tuple[float, float] | None = None,
        force: bool = False,
        timeout: float | None = None,
    ) -> None:
        """Click the first element matching ``selector`` once it is visible, stable and
        enabled. ``button`` may be ``right`` or ``middle``; ``count=2`` double-clicks;
        ``modifiers`` holds keys down (``["Shift"]``); ``position`` is an (x, y) offset
        inside the element; ``force`` skips the actionability checks."""
        await self._element(selector).click(
            button=button,
            count=count,
            modifiers=modifiers,
            position=position,
            force=force,
            timeout=timeout,
        )

    @action()
    async def double_click(
        self,
        selector: str,
        *,
        button: MouseButton = "left",
        modifiers: Sequence[Modifier] = (),
        timeout: float | None = None,
    ) -> None:
        """Double-click an element."""
        await self._element(selector).double_click(
            button=button, modifiers=modifiers, timeout=timeout
        )

    @action()
    async def right_click(self, selector: str, *, timeout: float | None = None) -> None:
        """Right-click an element (opens its context menu)."""
        await self._element(selector).right_click(timeout=timeout)

    @action()
    async def hover(self, selector: str, *, timeout: float | None = None) -> None:
        """Move the mouse over an element (reveals hover menus and tooltips)."""
        await self._element(selector).hover(timeout=timeout)

    @action()
    async def fill(self, selector: str, value: str, *, timeout: float | None = None) -> None:
        """Replace the value of an input, text area or editable element in one go (fires
        ``input``/``change``). The value is never logged."""
        await self._element(selector).fill(value, timeout=timeout)

    @action()
    async def type(
        self, selector: str, text: str, *, delay: float = 0.03, timeout: float | None = None
    ) -> None:
        """Type ``text`` into an element key by key (``delay`` seconds between keys), for
        pages that react to each keystroke (autocomplete, masks). Never logged."""
        await self._element(selector).type(text, delay=delay, timeout=timeout)

    @action()
    async def press(self, selector: str, key: str, *, timeout: float | None = None) -> None:
        """Focus an element and press a key or chord: ``Enter``, ``Tab``, ``Escape``,
        ``Control+A``, ``Shift+ArrowDown``."""
        await self._element(selector).press(key, timeout=timeout)

    @action()
    async def clear(self, selector: str, *, timeout: float | None = None) -> None:
        """Empty an input or text area."""
        await self._element(selector).clear(timeout=timeout)

    @action()
    async def check(self, selector: str, *, timeout: float | None = None) -> None:
        """Check a checkbox or select a radio button."""
        await self._element(selector).check(timeout=timeout)

    @action()
    async def uncheck(self, selector: str, *, timeout: float | None = None) -> None:
        """Uncheck a checkbox."""
        await self._element(selector).uncheck(timeout=timeout)

    @action()
    async def set_checked(
        self, selector: str, checked: bool, *, timeout: float | None = None
    ) -> None:
        """Check (``True``) or uncheck (``False``) a checkbox."""
        await self._element(selector).set_checked(checked, timeout=timeout)

    @action()
    async def select(
        self,
        selector: str,
        value: str | Sequence[str] | None = None,
        *,
        label: str | Sequence[str] | None = None,
        index: int | Sequence[int] | None = None,
        timeout: float | None = None,
    ) -> list[str]:
        """Choose option(s) of a ``<select>`` by ``value``, visible ``label`` or
        ``index``; returns the selected values (several for ``<select multiple>``)."""
        return await self._element(selector).select(
            value, label=label, index=index, timeout=timeout
        )

    @action()
    async def upload(
        self,
        selector: str,
        files: str | Path | Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> None:
        """Choose the file(s) of an ``<input type=file>``; an empty list clears it."""
        await self._element(selector).upload(files, timeout=timeout)

    @action()
    async def focus(self, selector: str, *, timeout: float | None = None) -> None:
        """Focus an element."""
        await self._element(selector).focus(timeout=timeout)

    @action()
    async def blur(self, selector: str, *, timeout: float | None = None) -> None:
        """Remove focus from an element."""
        await self._element(selector).blur(timeout=timeout)

    @action()
    async def scroll_into_view(self, selector: str, *, timeout: float | None = None) -> None:
        """Scroll until an element is in view."""
        await self._element(selector).scroll_into_view(timeout=timeout)

    @action()
    async def drag_to(
        self, source: str, target: str, *, steps: int = 5, timeout: float | None = None
    ) -> None:
        """Drag the element matching ``source`` onto the one matching ``target``."""
        destination = self._element(target)
        await self._element(source).drag_to(destination, steps=steps, timeout=timeout)

    @action()
    async def dispatch(
        self,
        selector: str,
        event: str,
        detail: Any = None,
        *,
        init: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Fire a DOM event on an element: standard events get their proper class and
        ``init`` fields; other names become a ``CustomEvent`` carrying ``detail``."""
        await self._element(selector).dispatch(event, detail, init=init, timeout=timeout)

    @action()
    async def fill_form(
        self,
        fields: Mapping[str, FormValue],
        *,
        submit: str | None = None,
        timeout: float | None = None,
    ) -> None:
        """Fill several form fields at once, keyed by selector, choosing the right action
        for each control: text for inputs, ``True``/``False`` for checkboxes and radio
        buttons, option values for ``<select>``, paths for file inputs. Then click
        ``submit`` if given. Values are never logged::

            page.fill_form({"#name": "Ada", "#country": "gb", "#agree": True}, submit="#go")
        """
        for selector, value in fields.items():
            element = self._element(selector)
            kind = await element._kind(timeout)
            many = [str(item) for item in value] if _is_sequence(value) else None
            if isinstance(value, bool):
                await element.set_checked(value, timeout=timeout)
            elif kind == "select":
                await element.select(many if many is not None else str(value), timeout=timeout)
            elif kind == "file":
                await element.upload(many if many is not None else str(value), timeout=timeout)
            elif kind in {"checkbox", "radio"}:
                raise TypeError(f"fill_form(): {selector!r} is a {kind}; give True or False")
            else:
                await element.fill(str(value), timeout=timeout)
        if submit is not None:
            await self._element(submit).click(timeout=timeout)

    @action()
    async def wait_for(
        self, selector: str, state: ElementState = "visible", *, timeout: float | None = None
    ) -> None:
        """Wait until an element is ``visible`` (default), ``hidden``, ``attached`` or
        ``detached``."""
        await self._element(selector).wait_for(state, timeout=timeout)

    @action()
    async def wait_for_text(self, text: str, *, timeout: float | None = None) -> None:
        """Wait until ``text`` is visible somewhere."""
        await self._by().get_by_text(text).first.wait_for(state="visible", timeout=_ms(timeout))

    # ------------------------------------------------------------ reading
    async def text(self, selector: str, *, timeout: float | None = None) -> str:
        """The visible text of the first element matching ``selector``, trimmed. Waits for
        the element to exist."""
        return await self._element(selector).text(timeout=timeout)

    async def texts(self, selector: str) -> list[str]:
        """The visible text of every element matching ``selector`` (no waiting; an empty
        list when nothing matches)."""
        return await _read_all(self._matches(selector), None, "text")

    async def html(self, selector: str, *, timeout: float | None = None) -> str:
        """The inner HTML of the first element matching ``selector``."""
        return await self._element(selector).html(timeout=timeout)

    async def attr(self, selector: str, name: str, *, timeout: float | None = None) -> str | None:
        """An attribute of the first element matching ``selector``, or ``None``."""
        return await self._element(selector).attr(name, timeout=timeout)

    async def attrs(self, selector: str, name: str) -> list[str | None]:
        """An attribute of every element matching ``selector`` (no waiting)."""
        return await _read_all(self._matches(selector), name, "text")

    async def value(self, selector: str, *, timeout: float | None = None) -> str:
        """The current value of an input, text area or select."""
        return await self._element(selector).value(timeout=timeout)

    async def count(self, selector: str) -> int:
        """How many elements match ``selector`` right now (no waiting)."""
        return await self._matches(selector).count()

    async def exists(self, selector: str, *, timeout: float = 0) -> bool:
        """Whether an element matching ``selector`` is in the page. With ``timeout``, wait
        up to that many seconds for one to appear::

            if page.exists("#cookie-banner", timeout=2):
                page.click("#cookie-banner .accept")
        """
        return await self._element(selector).exists(timeout=timeout)

    async def is_visible(self, selector: str, *, timeout: float = 0) -> bool:
        """Whether an element matching ``selector`` is visible; with ``timeout``, wait up
        to that many seconds for it to become visible."""
        return await self._element(selector).is_visible(timeout=timeout)

    async def is_enabled(self, selector: str, *, timeout: float | None = None) -> bool:
        """Whether the first element matching ``selector`` is enabled."""
        return await self._element(selector).is_enabled(timeout=timeout)

    async def is_checked(self, selector: str, *, timeout: float | None = None) -> bool:
        """Whether a checkbox or radio button is checked."""
        return await self._element(selector).is_checked(timeout=timeout)

    async def table(
        self, selector: str = "table", *, timeout: float | None = None
    ) -> list[dict[str, str]]:
        """Read an HTML table as a list of rows keyed by the header cells (the first
        row). Empty or repeated headers become ``column_3``, ``price_2`` and so on."""
        return _rows_to_dicts(await self.table_rows(selector, timeout=timeout))

    async def table_rows(
        self, selector: str = "table", *, timeout: float | None = None
    ) -> list[list[str]]:
        """Read an HTML table as a list of rows, each a list of cell texts."""
        element = self._element(selector)
        await element._locator.wait_for(state="attached", timeout=_ms(timeout))
        return cast(list[list[str]], await element._locator.evaluate(_JS_TABLE))

    async def links(self, selector: str = "a") -> list[dict[str, str]]:
        """Every link matching ``selector`` as ``{"text": ..., "url": ...}`` with absolute
        URLs (no waiting)."""
        return cast(list[dict[str, str]], await self._matches(selector).evaluate_all(_JS_LINKS))

    async def extract(self, schema: Mapping[str, Any]) -> dict[str, Any]:
        """Extract structured data in one call. Each value of ``schema`` is:

        * ``"selector"``: the text of the first match (``None`` if there is none);
          end it with ``::attr(name)`` for an attribute or ``::html`` for inner HTML;
        * ``["selector"]``: a list with every match's text (or attribute);
        * ``nauto.each("selector", {...})``: a list with one dict per match, its own
          selectors relative to that match;
        * a nested dict: grouped fields.

        Nothing is waited for: wait for the content first. ::

            data = page.extract({
                "title": "h1",
                "tags": [".tag"],
                "products": nauto.each(".product", {"name": "h2", "url": "a::attr(href)"}),
            })
        """
        return await _extract(self._root(), schema)

    # ------------------------------------------------------------ checks
    @action()
    async def assert_visible(self, selector: str, *, timeout: float | None = None) -> None:
        """Fail unless an element matching ``selector`` becomes visible in time."""
        await self._element(selector).assert_visible(timeout=timeout)

    @action()
    async def assert_hidden(self, selector: str, *, timeout: float | None = None) -> None:
        """Fail unless the element is hidden or absent in time."""
        await self._element(selector).assert_hidden(timeout=timeout)

    @action()
    async def assert_text(
        self,
        selector: str,
        text: str | re.Pattern[str],
        *,
        exact: bool = False,
        timeout: float | None = None,
    ) -> None:
        """Fail unless the element's text contains ``text`` (equals it with ``exact``, or
        matches a compiled regex) in time. Retries until the timeout."""
        await self._element(selector).assert_text(text, exact=exact, timeout=timeout)

    @action()
    async def assert_value(
        self, selector: str, value: str | re.Pattern[str], *, timeout: float | None = None
    ) -> None:
        """Fail unless an input's value equals ``value`` (or matches a regex) in time."""
        await self._element(selector).assert_value(value, timeout=timeout)

    @action()
    async def assert_checked(
        self, selector: str, checked: bool = True, *, timeout: float | None = None
    ) -> None:
        """Fail unless a checkbox is checked (unchecked with ``checked=False``) in time."""
        await self._element(selector).assert_checked(checked, timeout=timeout)

    @action()
    async def assert_count(
        self, selector: str, count: int, *, timeout: float | None = None
    ) -> None:
        """Fail unless exactly ``count`` elements match ``selector`` in time."""
        await expect(self._matches(selector)).to_have_count(count, timeout=_ms(timeout))


def _is_sequence(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, Sequence) and not isinstance(value, str | bytes)


class AsyncFrame(_Scope):
    """The content of an ``<iframe>``: selector-based methods scoped to the frame.

    Get one with ``page.frame("iframe#checkout")``; frames nest (``.frame(...)``)."""

    __slots__ = ("_ctx", "_description", "_frame")

    def __init__(self, frame: FrameLocator, ctx: RunContext, description: str) -> None:
        self._frame = frame
        self._ctx = ctx
        self._description = description

    def __repr__(self) -> str:
        return f"<Frame {self._description}>"

    def _matches(self, selector: str) -> Locator:
        return self._frame.locator(normalize_selector(selector))

    def _frame_locator(self, selector: str) -> FrameLocator:
        return self._frame.frame_locator(normalize_selector(selector))

    def _by(self) -> FrameLocator:
        return self._frame


# ====================================================================== pages
class AsyncPage(_Scope):
    """A browser tab: navigation, element actions by selector, reading and extracting
    data, waits and checks, keyboard and mouse, screenshots and downloads, network
    control, dialogs and JavaScript."""

    __slots__ = (
        "_browser",
        "_capture_patterns",
        "_captured",
        "_captured_changed",
        "_ctx",
        "_dialog_action",
        "_dialog_text",
        "_dialogs",
        "_listening",
        "_page",
        "_pending",
    )

    def __init__(self, page: PlaywrightPage, browser: AsyncBrowser, ctx: RunContext) -> None:
        self._page = page
        self._browser = browser
        self._ctx = ctx
        self._dialog_action: DialogAction = "dismiss"
        self._dialog_text: str | None = None
        self._dialogs: list[str] = []
        self._capture_patterns: list[Callable[[str], bool]] = []
        self._captured: list[Response] = []
        self._captured_changed = asyncio.Event()
        self._pending: set[asyncio.Task[None]] = set()
        self._listening = False
        page.on("dialog", self._on_dialog)

    def __repr__(self) -> str:
        return f"<Page {self._page.url}>"

    def _matches(self, selector: str) -> Locator:
        return self._page.locator(normalize_selector(selector))

    def _frame_locator(self, selector: str) -> FrameLocator:
        return self._page.frame_locator(normalize_selector(selector))

    def _by(self) -> PlaywrightPage:
        return self._page

    # ------------------------------------------------------------ identity
    @property
    def url(self) -> str:
        """The page's current URL."""
        return self._page.url

    @property
    def browser(self) -> AsyncBrowser:
        """The browser session (context) this page belongs to."""
        return self._browser

    @property
    def playwright_page(self) -> PlaywrightPage:
        """The underlying Playwright ``Page`` (async API), for anything nauto lacks."""
        return self._page

    @property
    def dialogs(self) -> list[str]:
        """Messages of the dialogs (alert, confirm, prompt) the page has shown so far."""
        return list(self._dialogs)

    @property
    def is_closed(self) -> bool:
        """Whether the page has been closed."""
        return self._page.is_closed()

    async def title(self) -> str:
        """The page's title."""
        return await self._page.title()

    async def content(self) -> str:
        """The page's full HTML as it is now."""
        return await self._page.content()

    # ------------------------------------------------------------ navigation
    @action()
    async def goto(
        self, url: str, *, wait_until: WaitUntil = "load", timeout: float | None = None
    ) -> None:
        """Open ``url`` and wait for it to load (``wait_until``: ``load``,
        ``domcontentloaded``, ``networkidle`` or ``commit``). The URL must be allowed by
        the run's network policy."""
        await self._ctx.guard.check(url, navigation=True)
        await self._page.goto(url, wait_until=wait_until, timeout=_ms(timeout))

    @action()
    async def back(self, *, wait_until: WaitUntil = "load", timeout: float | None = None) -> None:
        """Go back one entry in the tab's history."""
        await self._page.go_back(wait_until=wait_until, timeout=_ms(timeout))

    @action()
    async def forward(
        self, *, wait_until: WaitUntil = "load", timeout: float | None = None
    ) -> None:
        """Go forward one entry in the tab's history."""
        await self._page.go_forward(wait_until=wait_until, timeout=_ms(timeout))

    @action()
    async def reload(self, *, wait_until: WaitUntil = "load", timeout: float | None = None) -> None:
        """Reload the page."""
        await self._page.reload(wait_until=wait_until, timeout=_ms(timeout))

    @action()
    async def wait_for_url(
        self, pattern: UrlPattern, *, wait_until: WaitUntil = "load", timeout: float | None = None
    ) -> None:
        """Wait until the URL matches ``pattern`` (``*`` matches any characters, or a
        compiled regex), for example after a redirect or a client-side route change."""
        matches = _url_matcher(pattern)
        await self._page.wait_for_url(matches, wait_until=wait_until, timeout=_ms(timeout))

    @action()
    async def wait_for_load(
        self, state: LoadState = "load", *, timeout: float | None = None
    ) -> None:
        """Wait for a load state; ``networkidle`` waits until there has been no network
        traffic for half a second."""
        await self._page.wait_for_load_state(state, timeout=_ms(timeout))

    @action()
    async def wait(self, seconds: float) -> None:
        """Pause for a fixed time. Prefer waiting for a condition (``wait_for``,
        ``wait_for_url``, ``wait_until``): it is faster and more reliable."""
        await asyncio.sleep(seconds)

    async def wait_until(
        self,
        predicate: Callable[[], Any],
        *,
        timeout: float | None = None,
        interval: float = 0.25,
        message: str | None = None,
    ) -> None:
        """Call ``predicate`` every ``interval`` seconds until it returns something true;
        raise :class:`nauto.TimeoutError` (with ``message``) if it never does::

            page.wait_until(lambda: page.count(".row") >= 10, timeout=20)
        """
        limit = self._ctx.config.step_timeout if timeout is None else timeout
        await self._ctx.step("wait_until", message, self._poll, predicate, limit, interval, message)

    async def _poll(
        self, predicate: Callable[[], Any], limit: float, interval: float, message: str | None
    ) -> None:
        deadline = time.monotonic() + limit
        while True:
            outcome = predicate()
            if isinstance(outcome, Awaitable):
                outcome = await outcome
            if outcome:
                return
            if time.monotonic() >= deadline:
                raise NautoTimeoutError(message or f"condition not met within {limit:g}s")
            await asyncio.sleep(interval)

    # ------------------------------------------------------------ page checks
    @action()
    async def assert_url(self, pattern: UrlPattern, *, timeout: float | None = None) -> None:
        """Fail unless the URL matches ``pattern`` (``*`` wildcards or a regex) in time."""
        matches = _url_matcher(pattern)
        try:
            await self._page.wait_for_url(matches, wait_until="commit", timeout=_ms(timeout))
        except PlaywrightError:
            raise AssertionError(f"URL {self._page.url!r} does not match {pattern!r}") from None

    @action()
    async def assert_title(
        self, title: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None
    ) -> None:
        """Fail unless the title contains ``title`` (equals it with ``exact``, or matches a
        regex) in time."""
        expected = title if exact or isinstance(title, re.Pattern) else re.compile(re.escape(title))
        await expect(self._page).to_have_title(expected, timeout=_ms(timeout))

    # ------------------------------------------------------------ keyboard and mouse
    @action()
    async def press_key(self, key: str) -> None:
        """Press a key or chord on whatever has focus: ``Enter``, ``Escape``,
        ``Control+Shift+P``."""
        await self._page.keyboard.press(key)

    @action()
    async def type_text(self, text: str, *, delay: float = 0.03) -> None:
        """Type ``text`` into whatever has focus, key by key. Never logged."""
        await self._page.keyboard.type(text, delay=delay * 1000)

    @action()
    async def key_down(self, key: str) -> None:
        """Hold a key down (release it with :meth:`key_up`)."""
        await self._page.keyboard.down(key)

    @action()
    async def key_up(self, key: str) -> None:
        """Release a key held with :meth:`key_down`."""
        await self._page.keyboard.up(key)

    @action()
    async def mouse_move(self, x: float, y: float, *, steps: int = 1) -> None:
        """Move the mouse to viewport coordinates (``steps`` intermediate moves)."""
        await self._page.mouse.move(x, y, steps=steps)

    @action()
    async def mouse_down(self, *, button: MouseButton = "left") -> None:
        """Press a mouse button where the mouse is."""
        await self._page.mouse.down(button=button)

    @action()
    async def mouse_up(self, *, button: MouseButton = "left") -> None:
        """Release a mouse button."""
        await self._page.mouse.up(button=button)

    @action()
    async def mouse_click(
        self, x: float, y: float, *, button: MouseButton = "left", count: int = 1
    ) -> None:
        """Click at viewport coordinates."""
        await self._page.mouse.click(x, y, button=button, click_count=count)

    @action()
    async def scroll_by(self, dx: float = 0, dy: float = 600) -> None:
        """Scroll with the mouse wheel by (``dx``, ``dy``) pixels; positive ``dy`` scrolls
        down."""
        await self._page.mouse.wheel(dx, dy)

    @action()
    async def scroll_to_bottom(self, *, max_scrolls: int = 30, pause: float = 0.5) -> int:
        """Scroll down until the page stops growing (infinite-scroll lists) or after
        ``max_scrolls`` scrolls; returns how many scrolls loaded more content."""
        grown = 0
        height = await self._page.evaluate("document.documentElement.scrollHeight")
        for _ in range(max_scrolls):
            await self._page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
            await asyncio.sleep(pause)
            new_height = await self._page.evaluate("document.documentElement.scrollHeight")
            if new_height <= height:
                break
            grown += 1
            height = new_height
        return grown

    @action()
    async def set_viewport(self, width: int, height: int) -> None:
        """Resize the viewport (CSS pixels), for responsive layouts."""
        await self._page.set_viewport_size({"width": width, "height": height})

    # ------------------------------------------------------------ artifacts
    @action()
    async def screenshot(
        self, name: str = "screenshot", *, selector: str | None = None, full_page: bool = False
    ) -> Artifact:
        """Save a PNG of the viewport (the whole scrollable page with ``full_page``, or one
        element with ``selector``) as an artifact and return it (``.path`` on disk)."""
        if selector is not None:
            return await self._element(selector).screenshot(name)
        data = await self._page.screenshot(type="png", full_page=full_page)
        return await self._ctx.save(
            name=name, kind="screenshot", data=data, media_type="image/png", extension="png"
        )

    @action()
    async def pdf(self, name: str = "page") -> Artifact:
        """Save the page as a PDF artifact (Chromium in headless mode only)."""
        data = await self._page.pdf(print_background=True)
        return await self._ctx.save(
            name=name, kind="pdf", data=data, media_type="application/pdf", extension="pdf"
        )

    @action()
    async def save_html(self, name: str | None = None) -> Artifact:
        """Save the page's current HTML as a ``snapshot`` artifact (named after the page
        title by default)."""
        html = await self._page.content()
        title = name or await self._page.title() or "snapshot"
        return await self._ctx.save(
            name=title,
            kind="snapshot",
            data=html.encode("utf-8"),
            media_type="text/html",
            extension="html",
        )

    @action()
    async def download(
        self, selector: str, *, name: str | None = None, timeout: float | None = None
    ) -> Artifact:
        """Click the element matching ``selector``, wait for the download it starts and
        save it as an artifact (named after the server's file name unless ``name``)."""
        element = self._element(selector)
        limit = _ms(timeout if timeout is not None else self._ctx.config.navigation_timeout)
        async with self._page.expect_download(timeout=limit) as info:
            await element._locator.click(timeout=_ms(timeout))
        download = await info.value
        failure = await download.failure()
        if failure:
            raise ActionError(f"download failed: {failure}")
        suggested = download.suggested_filename or "download"
        stem, dot, extension = (name or suggested).rpartition(".")
        if not dot:
            stem, extension = name or suggested, "bin"
        store = self._ctx.artifacts
        if store.directory is not None:
            filename = store.reserve(stem, "download", extension[:16] or "bin")
            store.directory.mkdir(parents=True, exist_ok=True)
            target = store.directory / filename
            await download.save_as(target)
            artifact = Artifact(
                name=filename,
                kind="download",
                media_type="application/octet-stream",
                size=target.stat().st_size,
                path=target,
            )
            await self._ctx.add_artifact(artifact)
            return artifact
        location = await download.path()
        data = await asyncio.to_thread(location.read_bytes)
        return await self._ctx.save(
            name=stem,
            kind="download",
            data=data,
            media_type="application/octet-stream",
            extension=extension[:16] or "bin",
        )

    # ------------------------------------------------------------ JavaScript
    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        """Run JavaScript in the page and return its (JSON-serialisable) result: an
        expression (``"document.title"``) or a function (``"x => x * 2"``, given ``arg``)."""
        return await self._page.evaluate(expression, arg)

    # ------------------------------------------------------------ network
    @action()
    async def block(self, *resource_types: ResourceType) -> None:
        """Stop this page loading the given resource types (``image``, ``font``,
        ``media``, ``stylesheet``, ``script`` ...) to make scraping faster."""
        blocked = frozenset(resource_types)

        async def handler(route: Route) -> None:
            if route.request.resource_type in blocked:
                await route.abort("blockedbyclient")
            else:
                await route.fallback()

        await self._page.route("**/*", handler)

    @action()
    async def block_urls(self, *patterns: UrlPattern) -> None:
        """Abort this page's requests to URLs matching any of ``patterns`` (``*``
        wildcards or regexes): ads, trackers, slow third parties."""
        matchers = [_url_matcher(pattern) for pattern in patterns]

        async def handler(route: Route) -> None:
            await route.abort("blockedbyclient")

        await self._page.route(lambda url: any(match(url) for match in matchers), handler)

    @action()
    async def mock(
        self,
        pattern: UrlPattern,
        *,
        json: Any = None,
        body: str | bytes | None = None,
        status: int = 200,
        headers: Mapping[str, str] | None = None,
        content_type: str | None = None,
    ) -> None:
        """Answer this page's requests to URLs matching ``pattern`` with a canned
        response (``json`` data or a raw ``body``) instead of the network."""
        matches = _url_matcher(pattern)
        payload: bytes = (
            _json_bytes(json) if body is None else body.encode() if isinstance(body, str) else body
        )
        kind = content_type or ("application/json" if body is None else "text/plain")

        async def handler(route: Route) -> None:
            await route.fulfill(
                status=status, headers=dict(headers or {}), body=payload, content_type=kind
            )

        await self._page.route(matches, handler)

    @action()
    async def set_headers(self, headers: Mapping[str, str]) -> None:
        """Send extra HTTP headers with every request this page makes."""
        await self._page.set_extra_http_headers(dict(headers))

    @action()
    async def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        data: str | bytes | Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Response:
        """Make an HTTP request with the session's cookies (a JSON API behind a login, a
        file) and return the :class:`Response`. ``json`` sends a JSON body; ``data`` a raw
        body or a form (dict). Redirects are followed; every URL must pass the network
        policy. A non-2xx status is returned, not raised."""
        if json is not None and data is not None:
            raise ValueError("fetch() takes json or data, not both")
        request = self._page.context.request
        current, verb = url, method.upper()
        for _ in range(MAX_REDIRECTS + 1):
            await self._ctx.guard.check(current, navigation=True)
            options: dict[str, Any] = {
                "method": verb,
                "headers": dict(headers or {}),
                "timeout": _ms(timeout),
                "max_redirects": 0,
                "fail_on_status_code": False,
            }
            if json is not None:
                options["data"] = _json_bytes(json)
                options["headers"].setdefault("content-type", "application/json")
            elif isinstance(data, Mapping):
                options["form"] = dict(data)
            elif data is not None:
                options["data"] = data
            reply = await request.fetch(current, **options)
            try:
                location = reply.headers.get("location")
                if reply.status in {301, 302, 303, 307, 308} and location:
                    current = urljoin(current, location)
                    if reply.status in {301, 302, 303} and verb not in {"GET", "HEAD"}:
                        verb, json, data = "GET", None, None
                    continue
                return Response(
                    url=reply.url,
                    status=reply.status,
                    headers=dict(reply.headers),
                    body=await reply.body(),
                    method=verb,
                )
            finally:
                await reply.dispose()
        raise ActionError(f"fetch {url}: more than {MAX_REDIRECTS} redirects")

    @action()
    async def capture_responses(self, pattern: UrlPattern) -> None:
        """Start keeping the responses this page receives from URLs matching ``pattern``
        (for example the JSON its own scripts fetch); read them with
        :meth:`wait_for_response` or :meth:`responses`."""
        self._capture(_url_matcher(pattern))

    def _capture(self, matches: Callable[[str], bool]) -> None:
        self._capture_patterns.append(matches)
        if not self._listening:
            self._page.on("response", self._on_response)
            self._listening = True

    async def responses(self, pattern: UrlPattern | None = None) -> list[Response]:
        """The responses captured so far (optionally only those matching ``pattern``)."""
        await self._settle_captures()
        if pattern is None:
            return list(self._captured)
        matches = _url_matcher(pattern)
        return [response for response in self._captured if matches(response.url)]

    @action()
    async def wait_for_response(
        self, pattern: UrlPattern, *, timeout: float | None = None
    ) -> Response:
        """Return the oldest captured response matching ``pattern`` that has not been
        returned before, waiting for one to arrive if needed. Call
        :meth:`capture_responses` before the action that triggers the request::

            page.capture_responses("*/api/search*")
            page.click("#search")
            results = page.wait_for_response("*/api/search*").json()
        """
        matches = _url_matcher(pattern)
        if not self._capture_patterns:
            self._capture(matches)
        limit = self._ctx.config.navigation_timeout if timeout is None else timeout
        deadline = time.monotonic() + limit
        while True:
            for position, response in enumerate(self._captured):
                if matches(response.url):
                    del self._captured[position]
                    return response
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NautoTimeoutError(f"no response matching {pattern!r} within {limit:g}s")
            self._captured_changed.clear()
            try:
                await asyncio.wait_for(self._captured_changed.wait(), remaining)
            except TimeoutError:
                continue

    # ------------------------------------------------------------ dialogs
    @action()
    async def on_dialog(self, action: DialogAction = "accept", *, text: str | None = None) -> None:
        """Choose how this page answers ``alert``/``confirm``/``prompt`` dialogs from now
        on: ``accept`` (with ``text`` typed into prompts) or ``dismiss`` (the default).
        Messages are logged and kept in :attr:`dialogs`."""
        if action not in ("accept", "dismiss"):
            raise ValueError("on_dialog() action must be 'accept' or 'dismiss'")
        self._dialog_action = action
        self._dialog_text = text

    # ------------------------------------------------------------ tab
    @action()
    async def bring_to_front(self) -> None:
        """Activate this tab."""
        await self._page.bring_to_front()

    @action()
    async def close(self) -> None:
        """Close this tab."""
        await self._page.close()

    # ------------------------------------------------------------ event handlers
    async def _on_dialog(self, dialog: Dialog) -> None:
        message = dialog.message
        self._dialogs.append(message)
        try:
            if self._dialog_action == "accept":
                await dialog.accept(self._dialog_text or "")
                outcome = "accepted"
            else:
                await dialog.dismiss()
                outcome = "dismissed"
        except PlaywrightError:  # the page went away
            return
        self._ctx.note("info", f"{dialog.type} dialog {outcome}: {message}")

    def _on_response(self, response: PlaywrightResponse) -> None:
        url = response.url
        if not any(matches(url) for matches in self._capture_patterns):
            return
        task = asyncio.ensure_future(self._keep(response))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _keep(self, response: PlaywrightResponse) -> None:
        try:
            body = await response.body()
        except PlaywrightError:  # redirects and aborted requests have no body
            body = b""
        if len(body) > MAX_CAPTURED_BODY:
            body = body[:MAX_CAPTURED_BODY]
        captured = Response(
            url=response.url,
            status=response.status,
            headers=dict(response.headers),
            body=body,
            method=response.request.method,
        )
        self._captured.append(captured)
        del self._captured[:-MAX_CAPTURED]
        self._captured_changed.set()

    async def _settle_captures(self) -> None:
        if self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")


# ====================================================================== browser
class AsyncBrowser:
    """A browser session: one isolated context (cookies, local storage, cache) and its
    pages. Tasks get one fresh session per run; :func:`nauto.browser` opens one too."""

    __slots__ = ("_context", "_ctx", "_expected", "_opened", "_pages")

    def __init__(self, context: BrowserContext, ctx: RunContext) -> None:
        self._context = context
        self._ctx = ctx
        self._pages: dict[PlaywrightPage, AsyncPage] = {}
        self._opened: asyncio.Queue[AsyncPage] = asyncio.Queue()
        self._expected = 0
        for page in context.pages:
            self._wrap(page)
        context.on("page", self._on_page)

    def __repr__(self) -> str:
        return f"<Browser pages={len(self.pages)}>"

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        first = args[0] if args else None
        return first if isinstance(first, str) else None

    def _wrap(self, page: PlaywrightPage) -> AsyncPage:
        wrapped = self._pages.get(page)
        if wrapped is None:
            wrapped = AsyncPage(page, self, self._ctx)
            self._pages[page] = wrapped
        return wrapped

    def _on_page(self, page: PlaywrightPage) -> None:
        wrapped = self._wrap(page)
        if self._expected:
            self._expected -= 1
        else:
            self._opened.put_nowait(wrapped)

    @property
    def page(self) -> AsyncPage:
        """The session's first open page (the one a task receives)."""
        for page in self._context.pages:
            if not page.is_closed():
                return self._wrap(page)
        raise ActionError("the browser session has no open page; use new_page()")

    @property
    def pages(self) -> list[AsyncPage]:
        """Every open page of the session, oldest first."""
        return [self._wrap(page) for page in self._context.pages if not page.is_closed()]

    @property
    def playwright_context(self) -> BrowserContext:
        """The underlying Playwright ``BrowserContext`` (async API)."""
        return self._context

    @action()
    async def new_page(self) -> AsyncPage:
        """Open a new tab in this session (sharing its cookies and storage)."""
        self._expected += 1
        try:
            page = await self._context.new_page()
        except BaseException:
            self._expected -= 1
            raise
        return self._wrap(page)

    @action()
    async def next_page(self, *, timeout: float | None = None) -> AsyncPage:
        """Wait for a page the site opens (a popup, a ``target=_blank`` link) and return
        it, loaded. Pages opened before the call are returned first, oldest first."""
        limit = self._ctx.config.navigation_timeout if timeout is None else timeout
        try:
            page = await asyncio.wait_for(self._opened.get(), limit)
        except TimeoutError:
            raise NautoTimeoutError(f"no new page opened within {limit:g}s") from None
        await page._page.wait_for_load_state("load", timeout=limit * 1000)
        return page

    async def cookies(self, urls: str | Sequence[str] | None = None) -> list[dict[str, Any]]:
        """The session's cookies (only those for ``urls`` if given)."""
        found = await self._context.cookies(urls)
        return [dict(cookie) for cookie in found]

    @action()
    async def add_cookies(self, cookies: Sequence[Mapping[str, Any]]) -> None:
        """Add cookies: each needs ``name``, ``value`` and either ``url`` or ``domain``
        plus ``path``."""
        await self._context.add_cookies([cast(Any, dict(cookie)) for cookie in cookies])

    @action()
    async def clear_cookies(self) -> None:
        """Delete every cookie of the session."""
        await self._context.clear_cookies()

    @action()
    async def save_state(self, path: str | Path) -> Path:
        """Save the session's cookies and local storage to a JSON file, to start later
        runs signed in (``storage_state`` option). The file holds credentials: keep it
        private."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        await self._context.storage_state(path=target)
        return target

    @action()
    async def set_headers(self, headers: Mapping[str, str]) -> None:
        """Send extra HTTP headers with every request of the session."""
        await self._context.set_extra_http_headers(dict(headers))

    @action()
    async def set_offline(self, offline: bool = True) -> None:
        """Simulate losing (or regaining) the network connection."""
        await self._context.set_offline(offline)

    @action()
    async def grant_permissions(
        self, permissions: Sequence[str], *, origin: str | None = None
    ) -> None:
        """Grant browser permissions such as ``geolocation``, ``notifications`` or
        ``clipboard-read`` (for ``origin`` only if given)."""
        await self._context.grant_permissions(list(permissions), origin=origin)

    @action()
    async def set_geolocation(
        self, latitude: float, longitude: float, *, accuracy: float = 0
    ) -> None:
        """Pretend to be at a location (also grant the ``geolocation`` permission)."""
        await self._context.set_geolocation(
            {"latitude": latitude, "longitude": longitude, "accuracy": accuracy}
        )

    @action()
    async def add_init_script(self, script: str) -> None:
        """Run JavaScript in every page of the session before the page's own scripts."""
        await self._context.add_init_script(script)
