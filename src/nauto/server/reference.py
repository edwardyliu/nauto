"""The editor's reference: workflow actions, and the Python scripting API.

Both are generated from the code (step models, and the synchronous automation classes and
script functions with their signatures and docstrings), so the web UI documents exactly
what the installed nauto offers.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, Final

from pydantic_core import to_jsonable_python

import nauto
from nauto.automation import sync
from nauto.automation.bridge import SyncObject
from nauto.ir import ACTIONS, ALIASES, templated_fields

__all__ = ["python_reference", "workflow_reference"]

_CLASSES: Final = (
    ("Page", sync.Page, "page"),
    ("Element", sync.Element, 'page.find("selector")'),
    ("Frame", sync.Frame, 'page.frame("iframe")'),
    ("Browser", sync.Browser, "page.browser"),
)
_FUNCTIONS: Final[tuple[tuple[str, Callable[..., Any]], ...]] = (
    ("nauto.task", nauto.task),
    ("nauto.log", nauto.log.__call__),
    ("nauto.log.warning", nauto.log.warning),
    ("nauto.log.error", nauto.log.error),
    ("nauto.secret", nauto.secret),
    ("nauto.each", nauto.each),
)
_ERRORS: Final = (
    nauto.ActionError,
    nauto.TimeoutError,
    nauto.CheckError,
    nauto.TaskCancelledError,
)


@functools.cache
def workflow_reference() -> dict[str, Any]:
    """Actions and aliases of the JSON, XML and CSV workflow formats."""
    actions = []
    for name, step_type in ACTIONS.items():
        doc = (step_type.__doc__ or "").strip()
        templated = set(templated_fields(step_type))
        fields = [
            {
                "name": field,
                "required": info.is_required(),
                "default": None if info.is_required() else to_jsonable_python(info.default),
                "description": info.description or "",
                "templated": field in templated,
            }
            for field, info in step_type.model_fields.items()
            if field != "action"
        ]
        actions.append(
            {
                "name": name,
                "summary": doc.splitlines()[0] if doc else "",
                "description": doc,
                "positional": list(step_type.positional),
                "fields": fields,
            }
        )
    return {
        "actions": actions,
        "aliases": [
            {"name": alias, "target": target, "preset": to_jsonable_python(dict(preset))}
            for alias, (target, preset) in ALIASES.items()
        ],
    }


def _parameters(function: Callable[..., Any]) -> tuple[str, str]:
    """(signature text, call snippet) of ``function`` without ``self``."""
    signature = inspect.signature(function)
    shown: list[str] = []
    required: list[str] = []
    keyword_only = False
    for parameter in signature.parameters.values():
        if parameter.name == "self":
            continue
        text = parameter.name
        if parameter.kind is parameter.VAR_POSITIONAL:
            text, keyword_only = "*" + text, True
        elif parameter.kind is parameter.VAR_KEYWORD:
            text = "**" + text
        elif parameter.kind is parameter.KEYWORD_ONLY and not keyword_only:
            shown.append("*")
            keyword_only = True
        if parameter.annotation is not parameter.empty:
            text += f": {parameter.annotation}"
        if parameter.default is not parameter.empty:
            text += f" = {parameter.default!r}"
        elif parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD):
            required.append(parameter.name)
        shown.append(text)
    returned = signature.return_annotation
    suffix = f" -> {returned}" if returned is not signature.empty else ""
    snippet = ", ".join(f'"{name}"' if name != "predicate" else "lambda: ..." for name in required)
    return f"({', '.join(shown)}){suffix}", snippet


def _members(cls: type) -> list[dict[str, Any]]:
    members: list[dict[str, Any]] = []
    seen: set[str] = set()
    for klass in cls.__mro__:
        if klass in (object, SyncObject) or not issubclass(klass, SyncObject):
            continue
        for name, value in vars(klass).items():
            if name.startswith("_") or name in seen:
                continue
            seen.add(name)
            if isinstance(value, property):
                getter = value.fget
                returned = inspect.signature(getter).return_annotation if getter else ""
                members.append(
                    {
                        "name": name,
                        "kind": "property",
                        "signature": f" -> {returned}",
                        "snippet": "",
                        "doc": inspect.getdoc(value) or "",
                    }
                )
            elif inspect.isfunction(value):
                signature, snippet = _parameters(value)
                members.append(
                    {
                        "name": name,
                        "kind": "method",
                        "signature": signature,
                        "snippet": snippet,
                        "doc": inspect.getdoc(value) or "",
                    }
                )
    return sorted(members, key=lambda member: member["name"])


@functools.cache
def python_reference() -> dict[str, Any]:
    """The Python API a script uses: page, element, frame and browser methods, the
    ``nauto`` functions and the errors scripts may catch."""
    functions = []
    for name, function in _FUNCTIONS:
        signature, snippet = _parameters(function)
        functions.append(
            {
                "name": name,
                "signature": signature,
                "snippet": snippet,
                "doc": inspect.getdoc(function) or "",
            }
        )
    return {
        "classes": [
            {
                "name": name,
                "access": access,
                "doc": inspect.getdoc(cls) or "",
                "members": _members(cls),
            }
            for name, cls, access in _CLASSES
        ],
        "functions": functions,
        "errors": [
            {"name": f"nauto.{error.__name__}", "doc": inspect.getdoc(error) or ""}
            for error in _ERRORS
        ],
    }
