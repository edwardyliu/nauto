"""Check that example code calls only API that exists, with keyword arguments it accepts.

Documentation and agent skills are where a reader (or a model) learns the API, so an
example that calls a method that does not exist, or passes a keyword it does not take,
teaches the wrong thing. :func:`problems` follows the types of example expressions
through the synchronous API's return annotations (``page.find(...)`` is an ``Element``,
``browser.page`` a ``Page``, ``expect(...)`` an assertion object) and reports every
member or keyword the code does not have.
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable
from typing import Any

import nauto
from nauto.api import expect as expect_module
from nauto.api import sync

# Names examples use for objects of each class.
OWNERS: dict[str, type] = {
    "page": sync.Page,
    "help_page": sync.Page,
    "other": sync.Page,
    "second": sync.Page,
    "browser": sync.Browser,
    "card": sync.Element,
    "first": sync.Element,
    "element": sync.Element,
    "checkout": sync.Frame,
}
_CLASSES: dict[str, type] = {
    "Page": sync.Page,
    "Element": sync.Element,
    "Frame": sync.Frame,
    "Browser": sync.Browser,
}
_ASSERTIONS = (expect_module.ElementAssertions, expect_module.PageAssertions)


class _Expect:
    """The type of ``expect(...)``: the element or page assertions."""


def _returned(member: Any) -> type | None:
    if isinstance(member, property):
        member = member.fget
    if not callable(member):
        return None
    annotation = inspect.signature(member).return_annotation
    name = annotation if isinstance(annotation, str) else getattr(annotation, "__name__", "")
    return _CLASSES.get(name.strip("'\""))


def _is_expect(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "expect") or (
        isinstance(node, ast.Attribute)
        and node.attr == "expect"
        and isinstance(node.value, ast.Name)
        and node.value.id == "nauto"
    )


def _type_of(node: ast.expr) -> type | None:
    if isinstance(node, ast.Name):
        return OWNERS.get(node.id)
    if isinstance(node, ast.Call):
        if _is_expect(node.func):
            return _Expect
        if isinstance(node.func, ast.Attribute):
            owner = _type_of(node.func.value)
            if owner is not None and owner is not _Expect:
                return _returned(getattr(owner, node.func.attr, None))
        return None
    if isinstance(node, ast.Attribute):
        owner = _type_of(node.value)
        if owner is not None and owner is not _Expect:
            return _returned(getattr(owner, node.attr, None))
    return None


def _member(node: ast.Attribute) -> tuple[str, Callable[..., Any] | None] | None:
    """(description, member) for ``x.attr`` when the type of ``x`` is known."""
    if isinstance(node.value, ast.Name) and node.value.id == "nauto":
        found = getattr(nauto, node.attr, None)
        if node.attr == "log":
            found = nauto.log.__call__
        return f"nauto.{node.attr}", found
    if (
        isinstance(node.value, ast.Attribute)
        and node.value.attr == "log"
        and isinstance(node.value.value, ast.Name)
        and node.value.value.id == "nauto"
    ):
        return f"nauto.log.{node.attr}", getattr(nauto.log, node.attr, None)
    owner = _type_of(node.value)
    if owner is None:
        return None
    if owner is _Expect:
        candidates = [getattr(cls, node.attr) for cls in _ASSERTIONS if hasattr(cls, node.attr)]
        return f"expect(...).{node.attr}", candidates[0] if candidates else None
    return f"{owner.__name__}.{node.attr}", getattr(owner, node.attr, None)


def _keyword_problems(name: str, member: Any, call: ast.Call) -> list[str]:
    if isinstance(member, property) or not callable(member):
        return []
    try:
        signature = inspect.signature(member)
    except (TypeError, ValueError):
        return []
    parameters = signature.parameters.values()
    if any(p.kind is p.VAR_KEYWORD for p in parameters):
        return []
    accepted = {p.name for p in parameters if p.kind is not p.POSITIONAL_ONLY}
    return [
        f"{name}() takes no keyword {keyword.arg!r}"
        for keyword in call.keywords
        if keyword.arg is not None and keyword.arg not in accepted
    ]


def problems(source: str) -> list[str]:
    """Every member that does not exist and every keyword argument that is not accepted
    in ``source``."""
    found: list[str] = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            described = _member(node)
            if described is not None and described[1] is None:
                found.append(f"{described[0]} does not exist")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                described = _member(node.func)
                if described is not None and described[1] is not None:
                    found += _keyword_problems(described[0], described[1], node)
            elif isinstance(node.func, ast.Name) and node.func.id == "expect":
                found += _keyword_problems("expect", nauto.expect, node)
    return sorted(set(found))
