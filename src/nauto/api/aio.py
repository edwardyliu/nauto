"""The asynchronous automation API.

These classes are the implementation; :mod:`nauto.api.sync` holds the synchronous
classes scripts normally use (``Browser``, ``Page``, ``Frame``, ``Element``), generated
from this module with identical methods and documentation. They work with every browser
driver: they talk to the browser only through the driver port (:mod:`nauto.drivers.base`).

* :class:`AsyncBrowser` is a browser **session**: an isolated context with its own
  cookies, storage and cache, holding one or more pages (tabs).
* :class:`AsyncPage` is a tab. Most methods take a **selector** and act on the element it
  matches, after waiting for that element to be ready (attached, visible, stable,
  enabled), so scripts rarely need explicit waits.
* :class:`AsyncFrame` gives the same selector-based methods inside an ``<iframe>``.
* :class:`AsyncElement` is a handle to one element (looked up again on every use), with
  the same actions without a selector, plus ``find``/``all`` to search inside it.

Selectors are CSS by default (``#id``, ``.class``, ``a[href]``); ``xpath=//td[2]``,
``text=Sign in``, ``role=button[name="Save"]`` and other engines are written with a
prefix; strings starting with ``/``, ``(`` or ``..`` are XPath. Chain them with ``>>``
(see :mod:`nauto.core.locators`).

**Strict selectors.** An action or a read of one value (``click``, ``fill``, ``text``,
``assert_text`` ...) fails with code ``AMBIGUOUS_LOCATOR`` when its selector matches
several elements: narrow the selector, or pick one with ``page.find(selector).first``
or ``.nth(i)``. Waits and visibility checks (``wait_for``, ``exists``, ``is_visible``,
``assert_visible``, ``assert_hidden``) look at the first match, and ``texts``,
``count``, ``attrs`` and ``all`` read every match. (``strict_selectors=False`` brings
back first-match actions; workflows always use the first match.)

Every action is recorded as a step (shown live in the cluster and in reports) and
fails with :class:`nauto.ActionError`, :class:`nauto.TimeoutError` or, for ``assert_*``
checks, :class:`nauto.CheckError`, each with a stable ``code`` and often a ``hint``.
Timeouts are in **seconds**; ``None`` uses the run's defaults (``step_timeout``,
``navigation_timeout``).
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import re
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Concatenate, Final, Literal, ParamSpec, TypeGuard, TypeVar, cast
from urllib.parse import urljoin

from nauto.api.context import RunContext, action, locate_error
from nauto.api.recording import ElementArg, ExportFormat, RecordedAction, locator_code, render
from nauto.core.capabilities import Capabilities, Capability
from nauto.core.errors import ActionError, CheckError, ConfigError
from nauto.core.errors import TimeoutError as NautoTimeoutError
from nauto.core.locators import (
    Css,
    Frame,
    Label,
    Locator,
    Part,
    Placeholder,
    Ref,
    Role,
    TestId,
    Text,
)
from nauto.core.matching import glob_match
from nauto.core.results import Artifact
from nauto.drivers.base import (
    Checked,
    ContextHandle,
    Count,
    DialogEvent,
    ElementState,
    Hidden,
    InterceptedRequest,
    LoadState,
    Modifier,
    MouseButton,
    PageHandle,
    ResponseEvent,
    TextMatches,
    ValueMatches,
    Visible,
    WaitUntil,
    is_ui_event,
)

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
P = ParamSpec("P")
T = TypeVar("T")
FormValue = str | int | float | bool | Path | Sequence[str]
"""A value for :meth:`AsyncPage.fill_form`: text (or a number) for inputs and text areas,
``True``/``False`` for checkboxes and radio buttons, an option value (or a list of them)
for ``<select>``, a path (or list of paths) for file inputs."""

_SNAPSHOT_JS: Final = (
    resources.files("nauto.api").joinpath("snapshot.js").read_text(encoding="utf-8")
)
_REF: Final = re.compile(r"^e[1-9][0-9]{0,8}$")
MAX_CAPTURED: Final = 500
"""Responses kept per page by :meth:`AsyncPage.capture_responses`."""
MAX_CAPTURED_BODY: Final = 10 * 1024 * 1024
MAX_REDIRECTS: Final = 10
_EXTRACT_SUFFIX: Final = re.compile(
    r"^(?P<selector>.*?)::(?:attr\((?P<attr>[A-Za-z_:][-A-Za-z0-9_:.]*)\)|(?P<kind>text|html))$"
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


async def _recorded_kwargs(ctx: RunContext, kwargs: Mapping[str, Any]) -> dict[str, Any]:
    names = list(kwargs)
    values = await _recorded_args(ctx, tuple(kwargs.values()))
    return dict(zip(names, values, strict=True))


def _essential(
    owner: object, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """The call without the arguments that equal their defaults (the sync API passes
    every argument): required ones positionally, the others by keyword."""
    function = getattr(type(owner), method, None)
    if function is None:
        return args, kwargs
    signature = inspect.signature(function)
    bound = signature.bind(owner, *args, **kwargs)
    positional: list[Any] = []
    keywords: dict[str, Any] = {}
    for name, parameter in list(signature.parameters.items())[1:]:
        if name not in bound.arguments:
            continue
        value = bound.arguments[name]
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            positional.extend(value)
        elif parameter.default is inspect.Parameter.empty:
            positional.append(value)
        elif value != parameter.default and not (
            isinstance(value, tuple | list) and not value and not parameter.default
        ):
            keywords[name] = value
    return tuple(positional), keywords


def _first(locator: Locator) -> Locator:
    return locator if locator.is_single else locator.first


async def _durable(page: PageHandle, locator: Locator) -> Locator:
    """``locator`` with snapshot refs replaced by locators that outlive the page."""
    parts: list[Part] = []
    for part in locator.parts:
        if not isinstance(part, Ref):
            parts.append(part)
            continue
        found = await page.evaluate(_SNAPSHOT_JS, {"op": "suggest", "ref": part.ref})
        if not isinstance(found, dict):
            raise ActionError(f"ref {part.ref} is not on the page any more")
        kind, value = found.get("kind"), str(found.get("value", ""))
        if kind == "role":
            parts.append(Role(str(found["role"]), str(found["name"]), exact=True))
        elif kind == "testid":
            parts.append(TestId(value))
        elif kind == "label":
            parts.append(Label(value, exact=True))
        elif kind == "placeholder":
            parts.append(Placeholder(value, exact=True))
        else:
            parts.append(Css(value))
    return Locator(tuple(parts))


def _page_code(ctx: RunContext, page: PageHandle) -> tuple[str, int]:
    """How exported code reaches ``page``: ``page`` for the first tab, else by index."""
    browser = ctx.browser
    handles = [p._page for p in browser.pages] if browser is not None else [page]
    index = handles.index(page) if page in handles else 0
    return ("page" if index == 0 else f"page.browser.pages[{index}]"), index


async def _recorded_args(ctx: RunContext, args: tuple[Any, ...]) -> tuple[Any, ...]:
    values: list[Any] = []
    for arg in args:
        if isinstance(arg, AsyncElement):
            locator = await _durable(arg._page, arg._locator)
            values.append(ElementArg(locator_code(locator, _page_code(ctx, arg._page)[0]), locator))
        elif isinstance(arg, str):
            values.append(ctx.redact(arg))
        else:
            values.append(arg)
    return tuple(values)


E = TypeVar("E", bound="AsyncElement")


def _read[E: "AsyncElement", **P, T](
    method: Callable[Concatenate[E, P], Awaitable[T]],
) -> Callable[Concatenate[E, P], Coroutine[Any, Any, T]]:
    """Name the element in the errors of a read that is not recorded as a step
    (``text text='Kettle': matches 2 elements ...``), as recorded actions do."""

    @functools.wraps(method)
    async def wrapper(self: E, /, *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await method(self, *args, **kwargs)
        except (ActionError, CheckError) as exc:
            error = locate_error(exc, f"{method.__name__} {self._locator.describe()}")
            if error is exc:
                raise
            raise error from None

    return wrapper


# ====================================================================== elements
class AsyncElement:
    """One element on the page, found by a selector and looked up again on every use.

    Get one with ``page.find(selector)``, ``page.all(selector)`` or the ``get_by_*``
    methods. Its actions are those of the page without the selector argument; ``find``,
    ``all`` and ``extract`` search inside the element. When the selector matches several
    elements, pick one with :attr:`first`, :attr:`last` or :meth:`nth`.
    """

    __slots__ = ("_ctx", "_locator", "_page")

    def __init__(self, page: PageHandle, locator: Locator, ctx: RunContext) -> None:
        self._page = page
        self._locator = locator
        self._ctx = ctx

    def __repr__(self) -> str:
        return f"<Element {self._locator.describe()}>"

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        return self._locator.describe()

    async def _record(
        self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> RecordedAction:
        page_code, index = _page_code(self._ctx, self._page)
        locator = await _durable(self._page, self._locator)
        args, kwargs = _essential(self, method, args, kwargs)
        return RecordedAction(
            locator_code(locator, page_code),
            method,
            await _recorded_args(self._ctx, args),
            dict(await _recorded_kwargs(self._ctx, kwargs)),
            locator=locator,
            page=index,
        )

    def _target(self) -> Locator:
        """What actions and single-value reads act on (strict, or the first match)."""
        return self._locator if self._ctx.strict else _first(self._locator)

    def _any(self) -> Locator:
        """What waits and visibility checks look at: the first match."""
        return _first(self._locator)

    def _with(self, locator: Locator) -> AsyncElement:
        return AsyncElement(self._page, locator, self._ctx)

    @property
    def locator(self) -> Locator:
        """The :class:`~nauto.core.locators.Locator` this element is found with."""
        return self._locator

    # ------------------------------------------------------------ narrowing
    @property
    def first(self) -> AsyncElement:
        """The first element this one's selector matches."""
        return self._with(self._locator.first)

    @property
    def last(self) -> AsyncElement:
        """The last element this one's selector matches."""
        return self._with(self._locator.last)

    def nth(self, index: int) -> AsyncElement:
        """The ``index``-th element this one's selector matches (``0`` is the first,
        ``-1`` the last)."""
        return self._with(self._locator.nth(index))

    def filter(self, *, has_text: str) -> AsyncElement:
        """Only the matches whose text contains ``has_text``."""
        return self._with(self._locator.has_text(has_text))

    # ------------------------------------------------------------ searching inside
    def find(self, selector: str) -> AsyncElement:
        """The element matching ``selector`` inside this element."""
        return self._with(self._target().find(selector))

    async def all(self, selector: str) -> list[AsyncElement]:
        """Every element matching ``selector`` inside this element right now."""
        inner = self._target().find(selector)
        return [self._with(inner.nth(n)) for n in range(await self._page.count(inner))]

    async def count(self, selector: str) -> int:
        """How many elements inside this element match ``selector`` (no waiting)."""
        return await self._page.count(self._target().find(selector))

    async def texts(self, selector: str) -> list[str]:
        """The visible text of every element matching ``selector`` inside this one."""
        return await _read_all(self._page, self._target().find(selector), None, "text")

    async def extract(self, schema: Mapping[str, Any]) -> dict[str, Any]:
        """Extract structured data from inside this element; see :meth:`AsyncPage.extract`."""
        return await _extract(self._page, self._target(), schema)

    # ------------------------------------------------------------ reading
    @_read
    async def text(self, *, timeout: float | None = None) -> str:
        """The element's visible text (``innerText``), trimmed; waits for it to exist."""
        return (await self._page.inner_text(self._target(), timeout_ms=_ms(timeout))).strip()

    @_read
    async def html(self, *, timeout: float | None = None) -> str:
        """The element's inner HTML."""
        return await self._page.inner_html(self._target(), timeout_ms=_ms(timeout))

    @_read
    async def attr(self, name: str, *, timeout: float | None = None) -> str | None:
        """An attribute's value, or ``None`` if the element does not have it."""
        return await self._page.attribute(self._target(), name, timeout_ms=_ms(timeout))

    @_read
    async def value(self, *, timeout: float | None = None) -> str:
        """The current value of an ``<input>``, ``<textarea>`` or ``<select>``."""
        return await self._page.input_value(self._target(), timeout_ms=_ms(timeout))

    async def exists(self, *, timeout: float = 0) -> bool:
        """Whether the element is in the page; with ``timeout``, waits up to that long."""
        return await _appears(self._page, self._any(), "attached", timeout)

    async def is_visible(self, *, timeout: float = 0) -> bool:
        """Whether the element is visible; with ``timeout``, waits up to that long."""
        return await _appears(self._page, self._any(), "visible", timeout)

    @_read
    async def is_enabled(self, *, timeout: float | None = None) -> bool:
        """Whether the element is enabled (waits for it to exist)."""
        return await self._page.is_enabled(self._target(), timeout_ms=_ms(timeout))

    @_read
    async def is_checked(self, *, timeout: float | None = None) -> bool:
        """Whether a checkbox or radio button is checked (waits for it to exist)."""
        return await self._page.is_checked(self._target(), timeout_ms=_ms(timeout))

    @_read
    async def box(self, *, timeout: float | None = None) -> dict[str, float] | None:
        """The element's position and size (``x``, ``y``, ``width``, ``height`` in CSS
        pixels), or ``None`` if it is not visible."""
        return await self._page.bounding_box(self._target(), timeout_ms=_ms(timeout))

    @_read
    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        """Run a JavaScript function with the element as its first argument and return
        the (JSON-serialisable) result: ``element.evaluate("e => e.dataset.id")``."""
        return await self._page.evaluate_element(self._target(), expression, arg, timeout_ms=None)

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
        await self._page.click(
            self._target(),
            button=button,
            click_count=count,
            modifiers=modifiers,
            position=position,
            force=force,
            timeout_ms=_ms(timeout),
        )

    @action()
    async def double_click(
        self,
        *,
        button: MouseButton = "left",
        modifiers: Sequence[Modifier] = (),
        position: tuple[float, float] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Double-click the element."""
        await self._page.dblclick(
            self._target(),
            button=button,
            modifiers=modifiers,
            position=position,
            timeout_ms=_ms(timeout),
        )

    @action()
    async def right_click(self, *, timeout: float | None = None) -> None:
        """Right-click the element (opens its context menu)."""
        await self._page.click(
            self._target(),
            button="right",
            click_count=1,
            modifiers=(),
            position=None,
            force=False,
            timeout_ms=_ms(timeout),
        )

    @action()
    async def hover(
        self,
        *,
        modifiers: Sequence[Modifier] = (),
        position: tuple[float, float] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Move the mouse over the element (``position`` is relative to its top-left
        corner)."""
        await self._page.hover(
            self._target(), modifiers=modifiers, position=position, timeout_ms=_ms(timeout)
        )

    @action()
    async def fill(self, value: str, *, timeout: float | None = None) -> None:
        """Replace the value of an input, text area or editable element in one go.

        The value is never logged."""
        await self._page.fill(self._target(), str(value), timeout_ms=_ms(timeout))

    @action()
    async def type(self, text: str, *, delay: float = 0.03, timeout: float | None = None) -> None:
        """Type ``text`` key by key, like a person (``delay`` seconds between keys), for
        pages that react to each keystroke. The text is never logged."""
        await self._page.type(self._target(), text, delay_ms=delay * 1000, timeout_ms=_ms(timeout))

    @action()
    async def press(self, key: str, *, timeout: float | None = None) -> None:
        """Focus the element and press a key or chord: ``Enter``, ``Tab``, ``Control+A``,
        ``Shift+ArrowDown``, ``Meta+V``."""
        await self._page.press(self._target(), key, timeout_ms=_ms(timeout))

    @action()
    async def clear(self, *, timeout: float | None = None) -> None:
        """Empty an input or text area."""
        await self._page.clear(self._target(), timeout_ms=_ms(timeout))

    @action()
    async def check(self, *, timeout: float | None = None) -> None:
        """Check a checkbox or select a radio button."""
        await self._page.set_checked(self._target(), True, timeout_ms=_ms(timeout))

    @action()
    async def uncheck(self, *, timeout: float | None = None) -> None:
        """Uncheck a checkbox."""
        await self._page.set_checked(self._target(), False, timeout_ms=_ms(timeout))

    @action()
    async def set_checked(self, checked: bool, *, timeout: float | None = None) -> None:
        """Check or uncheck a checkbox."""
        await self._page.set_checked(self._target(), checked, timeout_ms=_ms(timeout))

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
        return await self._page.select_option(
            self._target(), value=value, label=label, index=index, timeout_ms=_ms(timeout)
        )

    @action()
    async def upload(
        self, files: str | Path | Sequence[str | Path], *, timeout: float | None = None
    ) -> None:
        """Set the file(s) of an ``<input type=file>``; an empty list clears it."""
        paths = [Path(files)] if isinstance(files, str | Path) else [Path(f) for f in files]
        await self._page.set_input_files(self._target(), paths, timeout_ms=_ms(timeout))

    @action()
    async def focus(self, *, timeout: float | None = None) -> None:
        """Focus the element."""
        await self._page.focus(self._target(), timeout_ms=_ms(timeout))

    @action()
    async def blur(self, *, timeout: float | None = None) -> None:
        """Remove focus from the element."""
        await self._page.blur(self._target(), timeout_ms=_ms(timeout))

    @action()
    async def scroll_into_view(self, *, timeout: float | None = None) -> None:
        """Scroll the page (and any scrollable parents) until the element is visible."""
        await self._page.scroll_into_view(self._target(), timeout_ms=_ms(timeout))

    @action()
    async def drag_to(
        self, target: AsyncElement | str, *, steps: int = 5, timeout: float | None = None
    ) -> None:
        """Drag this element onto ``target`` (an element or a selector), firing mouse and
        HTML5 drag-and-drop events."""
        destination = self._with(Locator.parse(target)) if isinstance(target, str) else target
        await self._page.drag_to(
            self._target(), destination._target(), steps=steps, timeout_ms=_ms(timeout)
        )

    @action()
    async def drag_by(
        self, dx: float, dy: float, *, steps: int = 5, timeout: float | None = None
    ) -> None:
        """Press the mouse on the element's centre, move it by (``dx``, ``dy``) pixels in
        ``steps`` moves and release it (sliders, resizable panels, canvas drawing)."""
        target = self._target()
        await self._page.scroll_into_view(target, timeout_ms=_ms(timeout))
        box = await self._page.bounding_box(target, timeout_ms=_ms(timeout))
        if box is None:
            raise ActionError("the element is not visible", hint="it has no box to drag")
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        await self._page.mouse_move(x, y, steps=1)
        await self._page.mouse_down(button="left")
        await self._page.mouse_move(x + dx, y + dy, steps=steps)
        await self._page.mouse_up(button="left")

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
        payload = dict(init or {})
        if not is_ui_event(event):
            payload["detail"] = detail
        await self._page.dispatch_event(self._target(), event, payload, timeout_ms=_ms(timeout))

    @action()
    async def wait_for(
        self, state: ElementState = "visible", *, timeout: float | None = None
    ) -> None:
        """Wait until the element is ``visible`` (default), ``hidden``, ``attached`` (in
        the page) or ``detached`` (gone)."""
        await self._page.wait_for(self._any(), state=state, timeout_ms=_ms(timeout))

    @action()
    async def screenshot(self, name: str = "element", *, timeout: float | None = None) -> Artifact:
        """Save a PNG of just this element as an artifact."""
        data = await self._page.screenshot_element(self._target(), timeout_ms=_ms(timeout))
        return await self._ctx.save(
            name=name, kind="screenshot", data=data, media_type="image/png", extension="png"
        )

    # ------------------------------------------------------------ checks
    @action()
    async def assert_visible(self, *, timeout: float | None = None) -> None:
        """Fail unless the element becomes visible within the timeout."""
        await self._page.expect(self._any(), Visible(), timeout_ms=_ms(timeout))

    @action()
    async def assert_hidden(self, *, timeout: float | None = None) -> None:
        """Fail unless the element is hidden or absent within the timeout."""
        await self._page.expect(self._any(), Hidden(), timeout_ms=_ms(timeout))

    @action()
    async def assert_text(
        self, text: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None
    ) -> None:
        """Fail unless the element's text contains ``text`` (equals it with ``exact``, or
        matches a regex) within the timeout."""
        await self._page.expect(self._target(), TextMatches(text, exact), timeout_ms=_ms(timeout))

    @action()
    async def assert_value(
        self, value: str | re.Pattern[str], *, timeout: float | None = None
    ) -> None:
        """Fail unless the input's value equals ``value`` (or matches a regex)."""
        await self._page.expect(self._target(), ValueMatches(value), timeout_ms=_ms(timeout))

    @action()
    async def assert_checked(self, checked: bool = True, *, timeout: float | None = None) -> None:
        """Fail unless the checkbox is checked (or unchecked with ``checked=False``)."""
        await self._page.expect(self._target(), Checked(checked), timeout_ms=_ms(timeout))

    @action()
    async def assert_count(self, count: int, *, timeout: float | None = None) -> None:
        """Fail unless this element's selector matches exactly ``count`` elements in time."""
        await self._page.expect(self._locator, Count(count), timeout_ms=_ms(timeout))

    # ------------------------------------------------------------ internals
    async def _kind(self, timeout: float | None) -> str:
        kind = await self._page.evaluate_element(self._target(), _JS_KIND, timeout_ms=_ms(timeout))
        return cast(str, kind)


async def _appears(page: PageHandle, locator: Locator, state: ElementState, timeout: float) -> bool:
    if timeout <= 0:
        if state == "attached":
            return await page.count(locator) > 0
        return await page.is_visible(locator)
    try:
        await page.wait_for(locator, state=state, timeout_ms=timeout * 1000)
    except ActionError:
        return False
    return True


async def _read_all(page: PageHandle, locator: Locator, attr: str | None, kind: str) -> list[Any]:
    values = await page.evaluate_all(locator, _JS_READ_ALL, {"attr": attr, "kind": kind})
    return list(values)


async def _read_one(page: PageHandle, scope: Locator, spec: str) -> Any:
    selector, how = _split_extract(spec)
    values = await _read_all(page, scope.find(selector).first, how["attr"], how["kind"] or "text")
    return values[0] if values else None


async def _extract(page: PageHandle, scope: Locator, schema: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, spec in schema.items():
        if isinstance(spec, str):
            result[key] = await _read_one(page, scope, spec)
        elif isinstance(spec, Each):
            matches = scope.find(spec.selector)
            count = await page.count(matches)
            result[key] = [await _extract(page, matches.nth(n), spec.schema) for n in range(count)]
        elif isinstance(spec, list) and len(spec) == 1 and isinstance(spec[0], str):
            selector, how = _split_extract(spec[0])
            result[key] = await _read_all(
                page, scope.find(selector), how["attr"], how["kind"] or "text"
            )
        elif isinstance(spec, Mapping):
            result[key] = await _extract(page, scope, spec)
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
    _page: PageHandle

    def _base(self) -> Locator | None:
        """The frame this scope searches in (``None``: the page itself)."""
        raise NotImplementedError

    def _locate(self, selector: str | Locator) -> Locator:
        inner = Locator.parse(selector) if isinstance(selector, str) else selector
        base = self._base()
        return inner if base is None else base.find(inner)

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        first = args[0] if args else kwargs.get("selector", kwargs.get("url"))
        return first if isinstance(first, str) else None

    async def _record(
        self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> RecordedAction:
        page_code, index = _page_code(self._ctx, self._page)
        base = self._base()
        args, kwargs = _essential(self, method, args, kwargs)
        target = page_code if base is None else locator_code(base, page_code)
        return RecordedAction(
            target,
            method,
            await _recorded_args(self._ctx, args),
            await _recorded_kwargs(self._ctx, kwargs),
            page=index,
        )

    def _element(self, selector: str | Locator) -> AsyncElement:
        return AsyncElement(self._page, self._locate(selector), self._ctx)

    def _root(self) -> Locator:
        return self._locate(":root")

    # ------------------------------------------------------------ finding
    def find(self, selector: str) -> AsyncElement:
        """The element matching ``selector``, as an element handle (``.first`` or
        ``.nth(i)`` pick one when it matches several).

        Nothing is looked up until the element is used, and it is looked up again on
        every use, so it keeps working while the page changes."""
        return self._element(selector)

    async def all(self, selector: str) -> list[AsyncElement]:
        """Every element matching ``selector`` right now, in document order (no waiting:
        wait for the content first if it loads late)::

            for card in page.all(".product"):
                print(card.find("h2").text())
        """
        matches = self._locate(selector)
        count = await self._page.count(matches)
        return [AsyncElement(self._page, matches.nth(n), self._ctx) for n in range(count)]

    def frame(self, selector: str) -> AsyncFrame:
        """The content of the ``<iframe>`` matching ``selector``, with the same
        selector-based methods (``frame("#payment").fill("#card", ...)``)."""
        return AsyncFrame(self._page, self._locate(selector).frame(), self._ctx)

    def get_by_text(self, text: str, *, exact: bool = False) -> AsyncElement:
        """The element whose text contains ``text`` (equals it with ``exact``)."""
        return self._element(Locator.text(text, exact=exact))

    def get_by_role(
        self, role: str, *, name: str | None = None, exact: bool = False
    ) -> AsyncElement:
        """The element with an ARIA ``role`` (``button``, ``link``, ``textbox``,
        ``checkbox``, ``heading`` ...) and optionally an accessible ``name``."""
        return self._element(Locator.role(role, name=name, exact=exact))

    def get_by_label(self, text: str, *, exact: bool = False) -> AsyncElement:
        """The form control whose ``<label>`` (or ``aria-label``) matches ``text``."""
        return self._element(Locator.label(text, exact=exact))

    def get_by_placeholder(self, text: str, *, exact: bool = False) -> AsyncElement:
        """The input whose placeholder matches ``text``."""
        return self._element(Locator.placeholder(text, exact=exact))

    def get_by_test_id(self, test_id: str) -> AsyncElement:
        """The element with ``data-testid="<test_id>"``."""
        return self._element(Locator.test_id(test_id))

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
        """Click the element matching ``selector`` once it is visible, stable and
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
        position: tuple[float, float] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Double-click an element."""
        await self._element(selector).double_click(
            button=button, modifiers=modifiers, position=position, timeout=timeout
        )

    @action()
    async def right_click(self, selector: str, *, timeout: float | None = None) -> None:
        """Right-click an element (opens its context menu)."""
        await self._element(selector).right_click(timeout=timeout)

    @action()
    async def hover(
        self,
        selector: str,
        *,
        modifiers: Sequence[Modifier] = (),
        position: tuple[float, float] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Move the mouse over an element (reveals hover menus and tooltips)."""
        await self._element(selector).hover(modifiers=modifiers, position=position, timeout=timeout)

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
    async def drag_by(
        self, selector: str, dx: float, dy: float, *, steps: int = 5, timeout: float | None = None
    ) -> None:
        """Drag the element matching ``selector`` by (``dx``, ``dy``) pixels with the
        mouse (sliders, resizable panels)."""
        await self._element(selector).drag_by(dx, dy, steps=steps, timeout=timeout)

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
        """Wait until an element matching ``selector`` is ``visible`` (default),
        ``hidden``, ``attached`` or ``detached`` (the first match, when there are
        several)."""
        await self._element(selector).wait_for(state, timeout=timeout)

    @action()
    async def wait_for_text(self, text: str, *, timeout: float | None = None) -> None:
        """Wait until ``text`` is visible somewhere."""
        target = self._locate(Locator((Text(text),))).first
        await self._page.wait_for(target, state="visible", timeout_ms=_ms(timeout))

    # ------------------------------------------------------------ reading
    async def text(self, selector: str, *, timeout: float | None = None) -> str:
        """The visible text of the element matching ``selector``, trimmed. Waits for the
        element to exist."""
        return await self._element(selector).text(timeout=timeout)

    async def texts(self, selector: str) -> list[str]:
        """The visible text of every element matching ``selector`` (no waiting; an empty
        list when nothing matches)."""
        return await _read_all(self._page, self._locate(selector), None, "text")

    async def html(self, selector: str, *, timeout: float | None = None) -> str:
        """The inner HTML of the element matching ``selector``."""
        return await self._element(selector).html(timeout=timeout)

    async def attr(self, selector: str, name: str, *, timeout: float | None = None) -> str | None:
        """An attribute of the element matching ``selector``, or ``None``."""
        return await self._element(selector).attr(name, timeout=timeout)

    async def attrs(self, selector: str, name: str) -> list[str | None]:
        """An attribute of every element matching ``selector`` (no waiting)."""
        return await _read_all(self._page, self._locate(selector), name, "text")

    async def value(self, selector: str, *, timeout: float | None = None) -> str:
        """The current value of an input, text area or select."""
        return await self._element(selector).value(timeout=timeout)

    async def count(self, selector: str) -> int:
        """How many elements match ``selector`` right now (no waiting)."""
        return await self._page.count(self._locate(selector))

    async def exists(self, selector: str, *, timeout: float = 0) -> bool:
        """Whether an element matching ``selector`` is in the page. With ``timeout``, wait
        up to that many seconds for one to appear::

            if page.exists("#cookie-banner", timeout=2):
                page.click("#cookie-banner .accept")
        """
        return await self._element(selector).exists(timeout=timeout)

    async def is_visible(self, selector: str, *, timeout: float = 0) -> bool:
        """Whether an element matching ``selector`` is visible (the first match); with
        ``timeout``, wait up to that many seconds for it to become visible."""
        return await self._element(selector).is_visible(timeout=timeout)

    async def is_enabled(self, selector: str, *, timeout: float | None = None) -> bool:
        """Whether the element matching ``selector`` is enabled."""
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
        target = self._element(selector)._target()
        await self._page.wait_for(target, state="attached", timeout_ms=_ms(timeout))
        rows = await self._page.evaluate_element(target, _JS_TABLE, timeout_ms=_ms(timeout))
        return cast(list[list[str]], rows)

    async def links(self, selector: str = "a") -> list[dict[str, str]]:
        """Every link matching ``selector`` as ``{"text": ..., "url": ...}`` with absolute
        URLs (no waiting)."""
        found = await self._page.evaluate_all(self._locate(selector), _JS_LINKS)
        return cast(list[dict[str, str]], found)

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
        return await _extract(self._page, self._root(), schema)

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
        await self._page.expect(self._locate(selector), Count(count), timeout_ms=_ms(timeout))


def _is_sequence(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, Sequence) and not isinstance(value, str | bytes)


class AsyncFrame(_Scope):
    """The content of an ``<iframe>``: selector-based methods scoped to the frame.

    Get one with ``page.frame("iframe#checkout")``; frames nest (``.frame(...)``)."""

    __slots__ = ("_ctx", "_frame", "_page")

    def __init__(self, page: PageHandle, frame: Locator, ctx: RunContext) -> None:
        if not isinstance(frame.parts[-1], Frame):
            raise ValueError("a frame locator must end with frame()")
        self._page = page
        self._frame = frame
        self._ctx = ctx

    def __repr__(self) -> str:
        return f"<Frame {Locator(self._frame.parts[:-1]).describe()}>"

    def _base(self) -> Locator:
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

    def __init__(self, page: PageHandle, browser: AsyncBrowser, ctx: RunContext) -> None:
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
        page.on_dialog(self._on_dialog)

    def __repr__(self) -> str:
        return f"<Page {self._page.url}>"

    def _base(self) -> None:
        return None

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
    def native(self) -> Any:
        """The driver's own page object (a Playwright ``Page`` with the playwright
        driver), for anything nauto lacks. Code using it only works with that driver."""
        return self._page.native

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

    # ------------------------------------------------------------ snapshots
    async def snapshot(self, *, max_lines: int = 2000) -> str:
        """An outline of what a person can see and use on the page, one element per line,
        each with a ref to act on it (``page.ref("e12").click()``)::

            page: "Sign-up form"
            url: http://localhost:8000/form.html
            - heading "Sign-up form" [level=1] [ref=e1]
            - textbox "Name" [ref=e3]: "Ada"
            - checkbox "I agree to the terms" [ref=e8]
            - button "Sign up" [ref=e9]

        An element keeps its ref across snapshots while it stays on the page (refs are
        stored in a ``data-nauto-ref`` attribute). Content inside ``<iframe>`` elements
        is not included. Made for AI agents and debugging."""
        text = await self._page.evaluate(_SNAPSHOT_JS, {"op": "snapshot", "maxLines": max_lines})
        return str(text)

    def ref(self, ref: str) -> AsyncElement:
        """The element a snapshot labelled ``[ref=<ref>]``."""
        if not _REF.match(ref):
            raise ValueError(f"{ref!r} is not a snapshot ref (refs look like e12)")
        return AsyncElement(self._page, Locator((Ref(ref),)), self._ctx)

    # ------------------------------------------------------------ navigation
    @action()
    async def goto(
        self, url: str, *, wait_until: WaitUntil = "load", timeout: float | None = None
    ) -> None:
        """Open ``url`` and wait for it to load (``wait_until``: ``load``,
        ``domcontentloaded``, ``networkidle`` or ``commit``). The URL must be allowed by
        the run's network policy. A relative URL (``/login``) is resolved against the
        run's ``base_url``."""
        url = self._ctx.resolve_url(url)
        await self._ctx.guard.check(url, navigation=True)
        await self._page.goto(url, wait_until=wait_until, timeout_ms=_ms(timeout))

    @action()
    async def back(self, *, wait_until: WaitUntil = "load", timeout: float | None = None) -> None:
        """Go back one entry in the tab's history."""
        await self._page.back(wait_until=wait_until, timeout_ms=_ms(timeout))

    @action()
    async def forward(
        self, *, wait_until: WaitUntil = "load", timeout: float | None = None
    ) -> None:
        """Go forward one entry in the tab's history."""
        await self._page.forward(wait_until=wait_until, timeout_ms=_ms(timeout))

    @action()
    async def reload(self, *, wait_until: WaitUntil = "load", timeout: float | None = None) -> None:
        """Reload the page."""
        await self._page.reload(wait_until=wait_until, timeout_ms=_ms(timeout))

    @action()
    async def wait_for_url(
        self, pattern: UrlPattern, *, wait_until: WaitUntil = "load", timeout: float | None = None
    ) -> None:
        """Wait until the URL matches ``pattern`` (``*`` matches any characters, or a
        compiled regex), for example after a redirect or a client-side route change."""
        matches = _url_matcher(pattern)
        await self._page.wait_for_url(matches, wait_until=wait_until, timeout_ms=_ms(timeout))

    @action()
    async def wait_for_load(
        self, state: LoadState = "load", *, timeout: float | None = None
    ) -> None:
        """Wait for a load state; ``networkidle`` waits until there has been no network
        traffic for half a second."""
        await self._page.wait_for_load_state(state, timeout_ms=_ms(timeout))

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
            await self._page.wait_for_url(matches, wait_until="commit", timeout_ms=_ms(timeout))
        except ActionError:
            raise CheckError(f"URL {self._page.url!r} does not match {pattern!r}") from None

    @action()
    async def assert_title(
        self, title: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None
    ) -> None:
        """Fail unless the title contains ``title`` (equals it with ``exact``, or matches a
        regex) in time."""
        expected = title if exact or isinstance(title, re.Pattern) else re.compile(re.escape(title))
        await self._page.expect_title(expected, timeout_ms=_ms(timeout))

    # ------------------------------------------------------------ keyboard and mouse
    @action()
    async def press_key(self, key: str) -> None:
        """Press a key or chord on whatever has focus: ``Enter``, ``Escape``,
        ``Control+Shift+P``."""
        await self._page.key_press(key)

    @action()
    async def type_text(self, text: str, *, delay: float = 0.03) -> None:
        """Type ``text`` into whatever has focus, key by key. Never logged."""
        await self._page.key_type(text, delay_ms=delay * 1000)

    @action()
    async def key_down(self, key: str) -> None:
        """Hold a key down (release it with :meth:`key_up`)."""
        await self._page.key_down(key)

    @action()
    async def key_up(self, key: str) -> None:
        """Release a key held with :meth:`key_down`."""
        await self._page.key_up(key)

    @action()
    async def mouse_move(self, x: float, y: float, *, steps: int = 1) -> None:
        """Move the mouse to viewport coordinates (``steps`` intermediate moves)."""
        await self._page.mouse_move(x, y, steps=steps)

    @action()
    async def mouse_down(self, *, button: MouseButton = "left") -> None:
        """Press a mouse button where the mouse is."""
        await self._page.mouse_down(button=button)

    @action()
    async def mouse_up(self, *, button: MouseButton = "left") -> None:
        """Release a mouse button."""
        await self._page.mouse_up(button=button)

    @action()
    async def mouse_click(
        self,
        x: float,
        y: float,
        *,
        button: MouseButton = "left",
        count: int = 1,
        modifiers: Sequence[Modifier] = (),
    ) -> None:
        """Click at viewport coordinates (``modifiers`` are held during the click)."""
        for key in modifiers:
            await self._page.key_down(key)
        try:
            await self._page.mouse_click(x, y, button=button, click_count=count)
        finally:
            for key in reversed(modifiers):
                await self._page.key_up(key)

    @action()
    async def scroll_by(self, dx: float = 0, dy: float = 600) -> None:
        """Scroll with the mouse wheel by (``dx``, ``dy``) pixels; positive ``dy`` scrolls
        down."""
        await self._page.mouse_wheel(dx, dy)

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
        await self._page.set_viewport(width, height)

    # ------------------------------------------------------------ artifacts
    @action()
    async def screenshot(
        self, name: str = "screenshot", *, selector: str | None = None, full_page: bool = False
    ) -> Artifact:
        """Save a PNG of the viewport (the whole scrollable page with ``full_page``, or one
        element with ``selector``) as an artifact and return it (``.path`` on disk)."""
        if selector is not None:
            return await self._element(selector).screenshot(name)
        data = await self._page.screenshot(full_page=full_page, timeout_ms=None)
        return await self._ctx.save(
            name=name, kind="screenshot", data=data, media_type="image/png", extension="png"
        )

    @action()
    async def pdf(self, name: str = "page") -> Artifact:
        """Save the page as a PDF artifact (Chromium in headless mode only)."""
        self._page.capabilities.require(Capability.PDF, "pdf()")
        data = await self._page.pdf()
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
        self._page.capabilities.require(Capability.DOWNLOADS, "download()")
        target = self._element(selector)._target()
        limit = (timeout if timeout is not None else self._ctx.config.navigation_timeout) * 1000

        async def trigger() -> None:
            await self._page.click(
                target,
                button="left",
                click_count=1,
                modifiers=(),
                position=None,
                force=False,
                timeout_ms=_ms(timeout),
            )

        download = await self._page.expect_download(trigger, timeout_ms=limit)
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
            target_path = store.directory / filename
            await download.save_as(target_path)
            artifact = Artifact(
                name=filename,
                kind="download",
                media_type="application/octet-stream",
                size=target_path.stat().st_size,
                path=target_path,
            )
            await self._ctx.add_artifact(artifact)
            return artifact
        data = await download.read()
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
        self._page.capabilities.require(Capability.NETWORK_INTERCEPT, "block()")
        blocked = frozenset(resource_types)

        async def handler(request: InterceptedRequest) -> None:
            if request.resource_type in blocked:
                await request.abort()
            else:
                await request.fallback()

        await self._page.route(lambda url: True, handler)

    @action()
    async def block_urls(self, *patterns: UrlPattern) -> None:
        """Abort this page's requests to URLs matching any of ``patterns`` (``*``
        wildcards or regexes): ads, trackers, slow third parties."""
        self._page.capabilities.require(Capability.NETWORK_INTERCEPT, "block_urls()")
        matchers = [_url_matcher(pattern) for pattern in patterns]

        async def handler(request: InterceptedRequest) -> None:
            await request.abort()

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
        self._page.capabilities.require(Capability.NETWORK_INTERCEPT, "mock()")
        matches = _url_matcher(pattern)
        payload: bytes = (
            _json_bytes(json) if body is None else body.encode() if isinstance(body, str) else body
        )
        kind = content_type or ("application/json" if body is None else "text/plain")

        async def handler(request: InterceptedRequest) -> None:
            await request.fulfill(
                status=status, headers=dict(headers or {}), body=payload, content_type=kind
            )

        await self._page.route(matches, handler)

    @action()
    async def set_headers(self, headers: Mapping[str, str]) -> None:
        """Send extra HTTP headers with every request this page makes."""
        self._page.capabilities.require(Capability.EXTRA_HEADERS, "set_headers()")
        await self._page.set_extra_headers(dict(headers))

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
        context = self._browser._context
        context.capabilities.require(Capability.HTTP_REQUESTS, "fetch()")
        current, verb = self._ctx.resolve_url(url), method.upper()
        for _ in range(MAX_REDIRECTS + 1):
            await self._ctx.guard.check(current, navigation=True)
            sent = dict(headers or {})
            body: bytes | None = None
            form: Mapping[str, str] | None = None
            if json is not None:
                body = _json_bytes(json)
                sent.setdefault("content-type", "application/json")
            elif isinstance(data, Mapping):
                form = dict(data)
            elif data is not None:
                body = data.encode() if isinstance(data, str) else data
            reply = await context.fetch(
                current, method=verb, headers=sent, body=body, form=form, timeout_ms=_ms(timeout)
            )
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
                body=reply.body,
                method=verb,
            )
        raise ActionError(f"fetch {url}: more than {MAX_REDIRECTS} redirects")

    @action()
    async def capture_responses(self, pattern: UrlPattern) -> None:
        """Start keeping the responses this page receives from URLs matching ``pattern``
        (for example the JSON its own scripts fetch); read them with
        :meth:`wait_for_response` or :meth:`responses`."""
        self._capture(_url_matcher(pattern))

    def _capture(self, matches: Callable[[str], bool]) -> None:
        self._page.capabilities.require(Capability.NETWORK_EVENTS, "capture_responses()")
        self._capture_patterns.append(matches)
        if not self._listening:
            self._page.on_response(self._on_response)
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
    async def _on_dialog(self, dialog: DialogEvent) -> None:
        message = dialog.message
        self._dialogs.append(message)
        try:
            if self._dialog_action == "accept":
                await dialog.accept(self._dialog_text or "")
                outcome = "accepted"
            else:
                await dialog.dismiss()
                outcome = "dismissed"
        except ActionError:  # the page went away
            return
        self._ctx.note("info", f"{dialog.type} dialog {outcome}: {message}")

    def _on_response(self, response: ResponseEvent) -> None:
        url = response.url
        if not any(matches(url) for matches in self._capture_patterns):
            return
        task = asyncio.ensure_future(self._keep(response))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _keep(self, response: ResponseEvent) -> None:
        body = await response.body()
        if len(body) > MAX_CAPTURED_BODY:
            body = body[:MAX_CAPTURED_BODY]
        captured = Response(
            url=response.url,
            status=response.status,
            headers=dict(response.headers),
            body=body,
            method=response.method,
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

    def __init__(self, context: ContextHandle, ctx: RunContext) -> None:
        self._context = context
        self._ctx = ctx
        self._pages: dict[PageHandle, AsyncPage] = {}
        self._opened: asyncio.Queue[AsyncPage] = asyncio.Queue()
        self._expected = 0
        ctx.browser = self
        for page in context.pages:
            self._wrap(page)
        context.on_page(self._on_page)

    def __repr__(self) -> str:
        return f"<Browser pages={len(self.pages)}>"

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        first = args[0] if args else None
        return first if isinstance(first, str) else None

    def _rebind(self, ctx: RunContext) -> None:
        """Record into ``ctx`` from now on (a later run in the same session)."""
        self._ctx = ctx
        ctx.browser = self
        for page in self._pages.values():
            page._ctx = ctx

    async def _record(
        self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> RecordedAction:
        args, kwargs = _essential(self, method, args, kwargs)
        return RecordedAction(
            "page.browser",
            method,
            await _recorded_args(self._ctx, args),
            await _recorded_kwargs(self._ctx, kwargs),
        )

    def _wrap(self, page: PageHandle) -> AsyncPage:
        wrapped = self._pages.get(page)
        if wrapped is None:
            wrapped = AsyncPage(page, self, self._ctx)
            self._pages[page] = wrapped
        return wrapped

    def _on_page(self, page: PageHandle) -> None:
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
    def recording(self) -> bool:
        """Whether this session records its actions (for :meth:`export`)."""
        return self._ctx.recording is not None

    def start_recording(self) -> None:
        """Record every successful action from now on, for :meth:`export`."""
        if self._ctx.recording is None:
            self._ctx.recording = []

    def export(self, format: ExportFormat = "python", *, name: str = "recorded") -> str:
        """The actions recorded so far as a nauto task (``python``), a pytest test
        (``pytest``) or a JSON workflow (``json``). Elements found by snapshot ref are
        written with durable locators; secrets appear as ``***``."""
        if self._ctx.recording is None:
            raise ConfigError(
                "this session does not record its actions",
                hint="call browser.start_recording() first, or open it with record=True",
            )
        return render(list(self._ctx.recording), format, name)

    @property
    def capabilities(self) -> Capabilities:
        """What this session's browser driver can do (``Capability.PDF in
        browser.capabilities``)."""
        return self._context.capabilities

    @property
    def native(self) -> Any:
        """The driver's own context object (a Playwright ``BrowserContext`` with the
        playwright driver). Code using it only works with that driver."""
        return self._context.native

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
        await page._page.wait_for_load_state("load", timeout_ms=limit * 1000)
        return page

    async def cookies(self, urls: str | Sequence[str] | None = None) -> list[dict[str, Any]]:
        """The session's cookies (only those for ``urls`` if given)."""
        wanted = [urls] if isinstance(urls, str) else urls
        return await self._context.cookies(wanted)

    @action()
    async def add_cookies(self, cookies: Sequence[Mapping[str, Any]]) -> None:
        """Add cookies: each needs ``name``, ``value`` and either ``url`` or ``domain``
        plus ``path``."""
        await self._context.add_cookies([dict(cookie) for cookie in cookies])

    @action()
    async def clear_cookies(self) -> None:
        """Delete every cookie of the session."""
        await self._context.clear_cookies()

    @action()
    async def save_state(self, path: str | Path) -> Path:
        """Save the session's cookies and local storage to a JSON file, to start later
        runs signed in (``storage_state`` option). The file holds credentials: keep it
        private."""
        self._context.capabilities.require(Capability.STORAGE_STATE, "save_state()")
        target = Path(path)
        state = await self._context.storage_state()
        text = json.dumps(state, indent=2)

        def write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

        await asyncio.to_thread(write)
        return target

    @action()
    async def set_headers(self, headers: Mapping[str, str]) -> None:
        """Send extra HTTP headers with every request of the session."""
        self._context.capabilities.require(Capability.EXTRA_HEADERS, "set_headers()")
        await self._context.set_extra_headers(dict(headers))

    @action()
    async def set_offline(self, offline: bool = True) -> None:
        """Simulate losing (or regaining) the network connection."""
        self._context.capabilities.require(Capability.OFFLINE, "set_offline()")
        await self._context.set_offline(offline)

    @action()
    async def grant_permissions(
        self, permissions: Sequence[str], *, origin: str | None = None
    ) -> None:
        """Grant browser permissions such as ``geolocation``, ``notifications`` or
        ``clipboard-read`` (for ``origin`` only if given)."""
        self._context.capabilities.require(Capability.PERMISSIONS, "grant_permissions()")
        await self._context.grant_permissions(list(permissions), origin=origin)

    @action()
    async def set_geolocation(
        self, latitude: float, longitude: float, *, accuracy: float = 0
    ) -> None:
        """Pretend to be at a location (also grant the ``geolocation`` permission)."""
        self._context.capabilities.require(Capability.GEOLOCATION, "set_geolocation()")
        await self._context.set_geolocation(latitude, longitude, accuracy)

    @action()
    async def add_init_script(self, script: str) -> None:
        """Run JavaScript in every page of the session before the page's own scripts."""
        self._context.capabilities.require(Capability.INIT_SCRIPTS, "add_init_script()")
        await self._context.add_init_script(script)
