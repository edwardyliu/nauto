"""Web-first assertions: ``expect(page).to_have_url(...)``, ``expect(element).to_have_text(...)``.

Every assertion retries until it holds or its timeout runs out (the run's
``step_timeout`` by default), then fails with :class:`nauto.CheckError` (an
``AssertionError``), so tests do not need sleeps::

    from nauto import expect

    def test_signup(page):
        page.goto("/form.html")
        page.fill("#name", "Ada")
        page.click("#submit")
        expect(page.find("#result")).to_contain_text("Welcome, Ada")
        expect(page).to_have_url("*/form.html")

``expect`` works with the synchronous objects (``Page``, ``Element``) and the async ones
(``AsyncPage``, ``AsyncElement``); with the async objects, await each assertion. Each
assertion is recorded as a step, like the ``assert_*`` methods it uses.
"""

from __future__ import annotations

import re
from typing import overload

from nauto.api.aio import AsyncElement, AsyncPage, UrlPattern
from nauto.api.sync import Element, Page

__all__ = [
    "AsyncElementAssertions",
    "AsyncPageAssertions",
    "ElementAssertions",
    "PageAssertions",
    "expect",
]

TextPattern = str | re.Pattern[str]


class ElementAssertions:
    """Assertions about an :class:`~nauto.Element` (or the elements its selector matches)."""

    __slots__ = ("_element",)

    def __init__(self, element: Element) -> None:
        self._element = element

    def to_be_visible(self, *, timeout: float | None = None) -> None:
        """The element (the first match) becomes visible."""
        self._element.assert_visible(timeout=timeout)

    def to_be_hidden(self, *, timeout: float | None = None) -> None:
        """The element is hidden or absent."""
        self._element.assert_hidden(timeout=timeout)

    def to_have_text(self, text: TextPattern, *, timeout: float | None = None) -> None:
        """The element's text equals ``text`` (whitespace trimmed) or matches a regex."""
        self._element.assert_text(text, exact=True, timeout=timeout)

    def to_contain_text(self, text: TextPattern, *, timeout: float | None = None) -> None:
        """The element's text contains ``text`` (or a regex matches part of it)."""
        self._element.assert_text(text, exact=False, timeout=timeout)

    def to_have_value(self, value: TextPattern, *, timeout: float | None = None) -> None:
        """The input's value equals ``value`` (or matches a regex)."""
        self._element.assert_value(value, timeout=timeout)

    def to_be_checked(self, checked: bool = True, *, timeout: float | None = None) -> None:
        """The checkbox or radio button is checked (unchecked with ``checked=False``)."""
        self._element.assert_checked(checked, timeout=timeout)

    def to_have_count(self, count: int, *, timeout: float | None = None) -> None:
        """The element's selector matches exactly ``count`` elements."""
        self._element.assert_count(count, timeout=timeout)


class PageAssertions:
    """Assertions about a :class:`~nauto.Page`."""

    __slots__ = ("_page",)

    def __init__(self, page: Page) -> None:
        self._page = page

    def to_have_url(self, pattern: UrlPattern, *, timeout: float | None = None) -> None:
        """The URL matches ``pattern`` (``*`` wildcards, or a regex)."""
        self._page.assert_url(pattern, timeout=timeout)

    def to_have_title(self, title: TextPattern, *, timeout: float | None = None) -> None:
        """The title equals ``title`` (or matches a regex)."""
        self._page.assert_title(title, exact=True, timeout=timeout)

    def to_contain_title(self, title: str, *, timeout: float | None = None) -> None:
        """The title contains ``title``."""
        self._page.assert_title(title, timeout=timeout)


class AsyncElementAssertions:
    """:class:`ElementAssertions` for an :class:`~nauto.AsyncElement` (await each one)."""

    __slots__ = ("_element",)

    def __init__(self, element: AsyncElement) -> None:
        self._element = element

    async def to_be_visible(self, *, timeout: float | None = None) -> None:
        """The element (the first match) becomes visible."""
        await self._element.assert_visible(timeout=timeout)

    async def to_be_hidden(self, *, timeout: float | None = None) -> None:
        """The element is hidden or absent."""
        await self._element.assert_hidden(timeout=timeout)

    async def to_have_text(self, text: TextPattern, *, timeout: float | None = None) -> None:
        """The element's text equals ``text`` (whitespace trimmed) or matches a regex."""
        await self._element.assert_text(text, exact=True, timeout=timeout)

    async def to_contain_text(self, text: TextPattern, *, timeout: float | None = None) -> None:
        """The element's text contains ``text`` (or a regex matches part of it)."""
        await self._element.assert_text(text, exact=False, timeout=timeout)

    async def to_have_value(self, value: TextPattern, *, timeout: float | None = None) -> None:
        """The input's value equals ``value`` (or matches a regex)."""
        await self._element.assert_value(value, timeout=timeout)

    async def to_be_checked(self, checked: bool = True, *, timeout: float | None = None) -> None:
        """The checkbox or radio button is checked (unchecked with ``checked=False``)."""
        await self._element.assert_checked(checked, timeout=timeout)

    async def to_have_count(self, count: int, *, timeout: float | None = None) -> None:
        """The element's selector matches exactly ``count`` elements."""
        await self._element.assert_count(count, timeout=timeout)


class AsyncPageAssertions:
    """:class:`PageAssertions` for an :class:`~nauto.AsyncPage` (await each one)."""

    __slots__ = ("_page",)

    def __init__(self, page: AsyncPage) -> None:
        self._page = page

    async def to_have_url(self, pattern: UrlPattern, *, timeout: float | None = None) -> None:
        """The URL matches ``pattern`` (``*`` wildcards, or a regex)."""
        await self._page.assert_url(pattern, timeout=timeout)

    async def to_have_title(self, title: TextPattern, *, timeout: float | None = None) -> None:
        """The title equals ``title`` (or matches a regex)."""
        await self._page.assert_title(title, exact=True, timeout=timeout)

    async def to_contain_title(self, title: str, *, timeout: float | None = None) -> None:
        """The title contains ``title``."""
        await self._page.assert_title(title, timeout=timeout)


@overload
def expect(target: Page) -> PageAssertions: ...
@overload
def expect(target: Element) -> ElementAssertions: ...
@overload
def expect(target: AsyncPage) -> AsyncPageAssertions: ...
@overload
def expect(target: AsyncElement) -> AsyncElementAssertions: ...


def expect(
    target: Page | Element | AsyncPage | AsyncElement,
) -> PageAssertions | ElementAssertions | AsyncPageAssertions | AsyncElementAssertions:
    """Assertions about ``target`` that retry until they hold (see the module docs)."""
    if isinstance(target, Page):
        return PageAssertions(target)
    if isinstance(target, Element):
        return ElementAssertions(target)
    if isinstance(target, AsyncPage):
        return AsyncPageAssertions(target)
    if isinstance(target, AsyncElement):
        return AsyncElementAssertions(target)
    raise TypeError(
        f"expect() takes a page or an element, not {type(target).__name__}; "
        "for a selector use expect(page.find(selector))"
    )
