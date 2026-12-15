"""Recording what a session does and exporting it as a script, a test or a workflow.

When a run context records (``RunContext.recording``), every action that succeeds is kept
as a :class:`RecordedAction`: the object it was called on as Python code
(``page.get_by_role("button", name="Save")``), the method and its arguments, with secrets
masked. Elements found by snapshot ref (``page.ref("e12")``) are recorded with a durable
locator instead, since refs only live as long as the page. :func:`render` turns the
actions into a nauto task (``python``), a pytest test (``pytest``) or a declarative
workflow (``json``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from nauto.core.errors import ScriptError
from nauto.core.locators import (
    Css,
    Engine,
    Frame,
    HasText,
    Label,
    Locator,
    Nth,
    Part,
    Placeholder,
    Ref,
    Role,
    TestId,
    Text,
    XPath,
)

__all__ = [
    "ElementArg",
    "ExportFormat",
    "RecordedAction",
    "locator_code",
    "render",
    "selector_string",
]

ExportFormat = Literal["python", "pytest", "json"]
_IDENTIFIER: Final = re.compile(r"[^A-Za-z0-9_]+")


@dataclass(frozen=True)
class RecordedAction:
    """One successful action: ``{target}.{method}(*args, **kwargs)``."""

    target: str
    """The object as Python code: ``page``, ``page.browser``, ``page.find("#a")`` ..."""
    method: str
    args: tuple[Any, ...] = ()
    kwargs: Mapping[str, Any] = field(default_factory=dict)
    locator: Locator | None = None
    """The element's durable locator, when the target is an element (for workflows)."""
    page: int = 0
    """Which tab (0 the first)."""


# ---------------------------------------------------------------- locators as code
def _as_selector(part: Part) -> str | None:
    """A selector-string form of one part, when there is one every driver understands."""
    match part:
        case Css(selector=selector):
            return selector
        case XPath(expression=expression):
            return f"xpath={expression}"
        case Engine(name=name, body=body):
            return f"{name}={body}"
        case Text(text=text, exact=exact):
            return f"text={json.dumps(text)}" if exact else f"text={text}"
        case Role(role=role, name=name, exact=exact):
            if name is None:
                return f"role={role}"
            return f"role={role}[name={json.dumps(name)}{'s' if exact else 'i'}]"
        case TestId(value=value):
            return f"[data-testid={json.dumps(value)}]"
        case Placeholder(text=text, exact=True):
            return f"[placeholder={json.dumps(text)}]"
        case Nth(index=index):
            return f"nth={index}"
    return None


def selector_string(locator: Locator) -> str | None:
    """``locator`` as one selector string, or ``None`` when a part has no string form."""
    pieces = [_as_selector(part) for part in locator.parts]
    if any(piece is None for piece in pieces):
        return None
    return " >> ".join(piece for piece in pieces if piece is not None)


def _finder(part: Part) -> str:
    match part:
        case Text(text=text, exact=exact):
            return f".get_by_text({text!r}" + (", exact=True)" if exact else ")")
        case Role(role=role, name=name, exact=exact):
            args = repr(role) + (f", name={name!r}" if name is not None else "")
            return f".get_by_role({args}" + (", exact=True)" if exact else ")")
        case Label(text=text, exact=exact):
            return f".get_by_label({text!r}" + (", exact=True)" if exact else ")")
        case Placeholder(text=text, exact=exact):
            return f".get_by_placeholder({text!r}" + (", exact=True)" if exact else ")")
        case TestId(value=value):
            return f".get_by_test_id({value!r})"
    selector = _as_selector(part)
    if selector is None:  # pragma: no cover - every remaining part has a selector form
        raise ScriptError(f"cannot write {part.describe()} as code")
    return f".find({selector!r})"


def locator_code(locator: Locator, base: str = "page") -> str:
    """Python code finding ``locator`` from ``base`` (a page or frame expression)."""
    segments: list[list[Part]] = [[]]
    for part in locator.parts:
        if isinstance(part, Ref):
            raise ScriptError(f"ref {part.ref} must be resolved before it is recorded")
        if isinstance(part, Frame):
            segments.append([])
        else:
            segments[-1].append(part)
    code = base
    for frame in segments[:-1]:
        selector = selector_string(Locator(tuple(frame))) if frame else None
        if selector is None:
            raise ScriptError("cannot write this frame's locator as a selector")
        code += f".frame({selector!r})"
    scope = True  # pages and frames have the get_by_* methods; elements do not
    for part in segments[-1]:
        if isinstance(part, Nth):
            if part.index == 0:
                code += ".first"
            elif part.index == -1:
                code += ".last"
            else:
                code += f".nth({part.index})"
        elif isinstance(part, HasText):
            code += f".filter(has_text={part.text!r})"
        elif scope:
            code += _finder(part)
        else:
            selector = _as_selector(part)
            if selector is None:
                raise ScriptError(f"{part.describe()} cannot follow another locator part in code")
            code += f".find({selector!r})"
        scope = False
    return code


# ---------------------------------------------------------------- values as code
def _literal(value: Any, imports: set[str]) -> str:
    if isinstance(value, re.Pattern):
        imports.add("re")
        flags = ", re.IGNORECASE" if value.flags & re.IGNORECASE else ""
        return f"re.compile({value.pattern!r}{flags})"
    if isinstance(value, Path):
        return repr(str(value))
    if isinstance(value, ElementArg):
        return value.code
    if isinstance(value, tuple):
        inner = ", ".join(_literal(item, imports) for item in value)
        return f"({inner},)" if len(value) == 1 else f"({inner})"
    if isinstance(value, list):
        return "[" + ", ".join(_literal(item, imports) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k!r}: {_literal(v, imports)}" for k, v in value.items()) + "}"
    return repr(value)


@dataclass(frozen=True)
class ElementArg:
    """An element passed as an argument (``drag_to(target)``): its code and locator."""

    code: str
    locator: Locator


def _call(action: RecordedAction, imports: set[str]) -> str:
    args = [_literal(arg, imports) for arg in action.args]
    args += [f"{name}={_literal(value, imports)}" for name, value in action.kwargs.items()]
    return f"{action.target}.{action.method}({', '.join(args)})"


def _name(text: str) -> str:
    cleaned = _IDENTIFIER.sub("_", text).strip("_").lower() or "recorded"
    return cleaned if not cleaned[0].isdigit() else f"recorded_{cleaned}"


def _python(actions: Sequence[RecordedAction], name: str, *, test: bool) -> str:
    imports: set[str] = set()
    body = [f"    {_call(action, imports)}" for action in actions] or ["    pass"]
    header = (
        '"""Recorded with nauto: replay it, then make it your own."""\n\n'
        "from __future__ import annotations\n\n"
    )
    header += "".join(f"import {module}\n" for module in sorted(imports))
    if test:
        source = header + ("\n" if imports else "") + "from nauto import Page\n\n\n"
        source += f"def test_{name}(page: Page) -> None:\n" + "\n".join(body) + "\n"
    else:
        source = header + ("\n" if imports else "") + "import nauto\n\n\n@nauto.task\n"
        source += f"def {name}(page: nauto.Page) -> None:\n" + "\n".join(body) + "\n"
        source += '\n\nif __name__ == "__main__":\n    nauto.main()\n'
    compile(source, f"{name}.py", "exec")  # a recorder bug must never produce broken code
    return source


# ---------------------------------------------------------------- workflows
_SIMPLE: Final = {
    "fill": ("fill", ("value",)),
    "clear": ("clear", ()),
    "check": ("check", ()),
    "uncheck": ("uncheck", ()),
    "focus": ("focus", ()),
    "hover": ("hover", ()),
    "press": ("press", ("key",)),
    "type": ("type", ("text",)),
    "scroll_into_view": ("scroll", ()),
    "assert_visible": ("assert_visible", ()),
    "assert_hidden": ("assert_hidden", ()),
    "assert_value": ("assert_value", ("value",)),
    "assert_count": ("assert_count", ("count",)),
}


def _step(action: RecordedAction) -> dict[str, Any]:
    method, args, kwargs = action.method, list(action.args), dict(action.kwargs)
    if action.target == "page.browser" or action.page:
        raise ScriptError(f"{action.target}.{method}() has no workflow step")
    selector: str | None = None
    if action.locator is not None:
        selector = selector_string(action.locator)
        if selector is None:
            raise ScriptError(f"{action.locator.describe()} has no selector-string form")
    elif (
        action.target == "page"
        and args
        and isinstance(args[0], str)
        and method
        not in {
            "goto",
            "wait_for_url",
            "assert_url",
            "assert_title",
            "press_key",
            "type_text",
            "key_down",
            "key_up",
            "wait_for_text",
            "screenshot",
            "save_html",
            "wait",
            "wait_for_load",
        }
    ):
        selector = args.pop(0)
    step: dict[str, Any] = {}
    if method in _SIMPLE:
        name, fields = _SIMPLE[method]
        step = {"action": name, "selector": selector, **dict(zip(fields, args, strict=False))}
        if "delay" in kwargs:
            step["delay"] = kwargs.pop("delay")
    elif method in {"click", "double_click", "right_click"}:
        step = {
            "action": "double_click" if method == "double_click" else "click",
            "selector": selector,
        }
        if method == "right_click":
            step["button"] = "right"
        for key in ("button", "modifiers"):
            if key in kwargs:
                step[key] = list(kwargs.pop(key)) if key == "modifiers" else kwargs.pop(key)
        if kwargs.get("count", 1) != 1:
            step["click_count"] = kwargs.pop("count")
        if kwargs.get("position") is not None:
            step["x"], step["y"] = kwargs.pop("position")
    elif method == "set_checked":
        checked = args[0] if args else kwargs.pop("checked", True)
        step = {"action": "check" if checked else "uncheck", "selector": selector}
    elif method == "select":
        step = {"action": "select", "selector": selector}
        value = args[0] if args else kwargs.pop("value", None)
        if isinstance(value, list | tuple):
            if len(value) != 1:
                raise ScriptError("a workflow select step chooses one option")
            value = value[0]
        if value is not None:
            step["value"] = value
        if "label" in kwargs:
            step["text"] = kwargs.pop("label")
        if "index" in kwargs:
            step["index"] = kwargs.pop("index")
    elif method == "assert_text":
        step = {"action": "assert_text", "selector": selector, "text": args[0]}
        if kwargs.pop("exact", False):
            step["exact"] = True
    elif method == "wait_for":
        step = {"action": "wait_for", "selector": selector}
        if args:
            step["state"] = args[0]
    elif method == "goto":
        step = {"action": "goto", "url": args[0]}
    elif method in {"reload", "back", "forward"}:
        step = {"action": method}
    elif method in {"wait_for_url", "assert_url"}:
        step = {"action": method, "url": args[0]}
    elif method == "assert_title":
        step = {"action": "assert_title", "title": args[0]}
        if kwargs.pop("exact", False):
            step["exact"] = True
    elif method in {"press_key", "type_text"}:
        step = {
            "action": "press" if method == "press_key" else "type",
            ("key" if method == "press_key" else "text"): args[0],
        }
    elif method in {"key_down", "key_up"}:
        step = {"action": method, "key": args[0]}
    elif method == "wait":
        step = {"action": "sleep", "seconds": args[0]}
    elif method == "wait_for_load":
        step = {"action": "wait_for_load_state", "state": args[0] if args else "load"}
    elif method == "screenshot":
        step = {"action": "screenshot", "name": args[0] if args else "screenshot"}
        if selector is not None:
            step["selector"] = selector
    elif method == "save_html":
        step = {"action": "snapshot"}
    elif method == "drag_to":
        target = args[0]
        if isinstance(target, ElementArg):
            target = selector_string(target.locator)
        if not isinstance(target, str):
            raise ScriptError("the drop target has no selector-string form")
        step = {"action": "drag_and_drop", "source": selector, "target": target}
    else:
        raise ScriptError(f"{method}() has no workflow step")
    kwargs.pop("timeout", None)
    if kwargs and method not in {"click", "double_click"}:
        raise ScriptError(f"{method}() options {sorted(kwargs)} have no workflow equivalent")
    return {key: value for key, value in step.items() if value is not None}


def _json(actions: Sequence[RecordedAction], name: str) -> str:
    steps: list[dict[str, Any]] = []
    problems: list[str] = []
    for action in actions:
        try:
            steps.append(_step(action))
        except (ScriptError, IndexError) as exc:
            problems.append(f"{action.method}: {exc}" if str(exc) else action.method)
    if problems:
        raise ScriptError(
            "these recorded actions cannot be written as a workflow: " + "; ".join(problems),
            hint="export as python or pytest instead",
        )
    return json.dumps({"name": name, "steps": steps}, indent=2) + "\n"


def render(actions: Sequence[RecordedAction], format: ExportFormat, name: str = "recorded") -> str:
    """The recorded actions as source code (``python``, ``pytest``) or a JSON workflow."""
    identifier = _name(name)
    if format == "python":
        return _python(actions, identifier, test=False)
    if format == "pytest":
        return _python(actions, identifier, test=True)
    if format == "json":
        return _json(actions, identifier)
    raise ValueError(f"unknown export format {format!r}; use python, pytest or json")
