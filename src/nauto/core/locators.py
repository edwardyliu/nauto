"""Locators: how nauto describes which element(s) an action targets.

A :class:`Locator` is an immutable chain of parts, read left to right: each part narrows
the elements matched so far (or, for :class:`Frame`, enters the matched ``<iframe>``).
Browser drivers compile locators to their own form (a Playwright locator, a WebDriver
BiDi ``locateNodes`` call), so the same locator works with every driver.

Scripts usually write **selector strings**, which :meth:`Locator.parse` turns into a
locator:

=============================  =============================================
``#id``, ``.cls``, ``a[href]``  CSS (the default)
``//td[2]``, ``(//a)[1]``       XPath (strings starting with ``/``, ``(`` or ``..``)
``css=...``, ``xpath=...``      an explicit engine
``text=Sign in``, ``role=...``  other selector engines, passed to the driver as written
``a >> b``                      ``b`` inside the elements matched by ``a``
``nth=0``                       the first (``-1``: the last) element matched so far
``ref=e12``                     the element a page snapshot labelled ``[ref=e12]``
=============================  =============================================

The ``get_by_*`` methods of pages build typed parts (:class:`Role`, :class:`Text`,
:class:`Label`, :class:`Placeholder`, :class:`TestId`) directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

__all__ = [
    "Css",
    "Engine",
    "Frame",
    "HasText",
    "Label",
    "Locator",
    "Nth",
    "Part",
    "Placeholder",
    "Ref",
    "Role",
    "TestId",
    "Text",
    "XPath",
    "is_plain_css",
]

_XPATH_START: Final = re.compile(r"^\(*(/|\.\.)")
_ENGINE_PREFIX: Final = re.compile(r"^(?P<name>[a-z][a-z0-9_-]*)=(?P<body>.*)$", re.I | re.S)


@dataclass(frozen=True, slots=True)
class Css:
    """Elements matching a CSS selector."""

    selector: str

    def describe(self) -> str:
        return self.selector


@dataclass(frozen=True, slots=True)
class XPath:
    """Elements matching an XPath expression."""

    expression: str

    def describe(self) -> str:
        return self.expression


@dataclass(frozen=True, slots=True)
class Engine:
    """Elements matching ``name=body`` in another selector engine (``text=``, ``role=``,
    ``id=``, ``data-testid=`` ...). Drivers that do not know the engine refuse it."""

    name: str
    body: str

    def describe(self) -> str:
        return f"{self.name}={self.body}"


@dataclass(frozen=True, slots=True)
class Text:
    """Elements whose text contains ``text`` (case-insensitive), or equals it with
    ``exact`` (case-sensitive, whitespace trimmed)."""

    text: str
    exact: bool = False

    def describe(self) -> str:
        return f"text={self.text!r}"


@dataclass(frozen=True, slots=True)
class Role:
    """Elements with an ARIA ``role`` and, optionally, an accessible ``name``."""

    role: str
    name: str | None = None
    exact: bool = False

    def describe(self) -> str:
        return f"role={self.role}" + (f"[name={self.name!r}]" if self.name is not None else "")


@dataclass(frozen=True, slots=True)
class Label:
    """Form controls whose ``<label>`` (or ``aria-label``) matches ``text``."""

    text: str
    exact: bool = False

    def describe(self) -> str:
        return f"label={self.text!r}"


@dataclass(frozen=True, slots=True)
class Placeholder:
    """Inputs whose placeholder matches ``text``."""

    text: str
    exact: bool = False

    def describe(self) -> str:
        return f"placeholder={self.text!r}"


@dataclass(frozen=True, slots=True)
class TestId:
    """Elements with ``data-testid="<value>"``."""

    __test__ = False  # not a pytest test class

    value: str

    def describe(self) -> str:
        return f"test-id={self.value!r}"


@dataclass(frozen=True, slots=True)
class Ref:
    """The element a page snapshot labelled ``[ref=e12]`` (see ``AsyncPage.snapshot``)."""

    ref: str

    def describe(self) -> str:
        return f"ref={self.ref}"


@dataclass(frozen=True, slots=True)
class HasText:
    """Keep only the elements matched so far whose text contains ``text``."""

    text: str

    def describe(self) -> str:
        return f"has-text={self.text!r}"


@dataclass(frozen=True, slots=True)
class Nth:
    """Keep only the ``index``-th element matched so far (``0`` the first, ``-1`` the
    last)."""

    index: int

    def describe(self) -> str:
        return f"nth={self.index}"


@dataclass(frozen=True, slots=True)
class Frame:
    """Continue inside the content of the ``<iframe>`` matched so far."""

    def describe(self) -> str:
        return "frame"


Part = (
    Css | XPath | Engine | Text | Role | Label | Placeholder | TestId | Ref | HasText | Nth | Frame
)


@dataclass(frozen=True, slots=True)
class Locator:
    """An immutable chain of :data:`Part` objects. Build one with :meth:`parse` or the
    class methods, then refine it with :meth:`find`, :meth:`nth`, :attr:`first`,
    :attr:`last`, :meth:`has_text` and :meth:`frame`."""

    parts: tuple[Part, ...]

    def __post_init__(self) -> None:
        if not self.parts:
            raise ValueError("a locator needs at least one part")

    def __str__(self) -> str:
        return self.describe()

    # ------------------------------------------------------------ building
    @classmethod
    def parse(cls, selector: str) -> Locator:
        """Turn a selector string into a locator (see the module documentation)."""
        if not isinstance(selector, str):
            raise TypeError(f"a selector must be a string, not {type(selector).__name__}")
        chunks = _split_chain(selector)
        if not chunks:
            raise ValueError("empty selector")
        return cls(tuple(_parse_chunk(chunk) for chunk in chunks))

    @classmethod
    def css(cls, selector: str) -> Locator:
        return cls((Css(selector),))

    @classmethod
    def xpath(cls, expression: str) -> Locator:
        return cls((XPath(expression),))

    @classmethod
    def text(cls, text: str, *, exact: bool = False) -> Locator:
        return cls((Text(text, exact),))

    @classmethod
    def role(cls, role: str, *, name: str | None = None, exact: bool = False) -> Locator:
        return cls((Role(role, name, exact),))

    @classmethod
    def label(cls, text: str, *, exact: bool = False) -> Locator:
        return cls((Label(text, exact),))

    @classmethod
    def placeholder(cls, text: str, *, exact: bool = False) -> Locator:
        return cls((Placeholder(text, exact),))

    @classmethod
    def test_id(cls, value: str) -> Locator:
        return cls((TestId(value),))

    # ------------------------------------------------------------ refining
    def find(self, other: Locator | str) -> Locator:
        """``other`` inside the elements this locator matches."""
        inner = Locator.parse(other) if isinstance(other, str) else other
        return Locator(self.parts + inner.parts)

    def then(self, *parts: Part) -> Locator:
        """This locator followed by ``parts``."""
        return Locator(self.parts + parts)

    def nth(self, index: int) -> Locator:
        """Only the ``index``-th match (``0`` first, ``-1`` last)."""
        return self.then(Nth(index))

    @property
    def first(self) -> Locator:
        """Only the first match."""
        return self.nth(0)

    @property
    def last(self) -> Locator:
        """Only the last match."""
        return self.nth(-1)

    def has_text(self, text: str) -> Locator:
        """Only the matches whose text contains ``text``."""
        return self.then(HasText(text))

    def frame(self) -> Locator:
        """The content of the ``<iframe>`` this locator matches."""
        return self.then(Frame())

    # ------------------------------------------------------------ reading
    @property
    def is_single(self) -> bool:
        """True when the last part already picks one element (``nth``)."""
        return isinstance(self.parts[-1], Nth)

    @property
    def enters_frame(self) -> bool:
        return isinstance(self.parts[-1], Frame)

    def describe(self) -> str:
        """A readable form, close to the selector string it came from."""
        return " >> ".join(part.describe() for part in self.parts)


def is_plain_css(selector: str) -> bool:
    """Whether ``selector``, written bare, is read as CSS (not XPath, text or another
    engine)."""
    stripped = selector.strip()
    return not (
        _XPATH_START.match(stripped)
        or stripped[:1] in "\"'"
        or _ENGINE_PREFIX.match(stripped)
        or ">>" in stripped
    )


def _split_chain(selector: str) -> list[str]:
    """Split ``a >> b`` on ``>>`` outside quotes, brackets and parentheses."""
    chunks: list[str] = []
    depth = 0
    quote: str | None = None
    start = 0
    index = 0
    while index < len(selector):
        char = selector[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in "[(":
            depth += 1
        elif char in "])":
            depth = max(depth - 1, 0)
        elif depth == 0 and selector.startswith(">>", index):
            chunks.append(selector[start:index])
            index += 2
            start = index
            continue
        index += 1
    chunks.append(selector[start:])
    stripped = [chunk.strip() for chunk in chunks]
    if any(not chunk for chunk in stripped):
        raise ValueError(f"invalid selector {selector!r}: empty part in a '>>' chain")
    return stripped


def _parse_chunk(chunk: str) -> Part:
    if _XPATH_START.match(chunk):
        return XPath(chunk)
    if chunk[:1] in "\"'":
        return Engine("text", chunk)
    match = _ENGINE_PREFIX.match(chunk)
    if match is None:
        return Css(chunk)
    name, body = match["name"].lower(), match["body"].strip()
    if name == "css":
        return Css(body)
    if name == "xpath":
        return XPath(body)
    if name == "ref":
        return Ref(body)
    if name == "nth":
        try:
            return Nth(int(body))
        except ValueError:
            raise ValueError(f"invalid selector part {chunk!r}: nth= needs an integer") from None
    return Engine(name, body)
