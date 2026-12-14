"""Importer for nauto v1 "journal" JSON (``{"name", "env", "commands": [...]}``).

v1 commands are translated into equivalent v2 steps so existing journals keep working:

=================================  ==========================================================
v1 command                         v2 step(s)
=================================  ==========================================================
GET / DGET                         ``goto`` (DGET's template is rendered at runtime)
SNAP                               ``snapshot``
PAUSE                              ``sleep``
PRINTF                             ``log`` (stored as ``_out1``, ``_out2`` ... for ``${N}``)
REFRESH                            ``reload``
WAIT                               ``wait_for`` / ``assert_title`` / ``assert_url``
CLICK / CONTEXT_CLICK              ``click`` (button=right) or press+release in place
DOUBLE_CLICK                       ``double_click`` or two press+release pairs in place
CLICK_AND_HOLD / RELEASE           ``mouse_down`` / ``mouse_up``
DRAG_AND_DROP                      ``drag_and_drop``
DRAG_AND_DROP_BY_OFFSET            ``drag``
MOVE_TO_ELEMENT[_WITH_OFFSET]      ``hover``
SEND_KEYS                          ``type`` / ``press`` / ``key_down`` / ``key_up``
DSEND_KEYS                         ``type`` with the template rendered at runtime
=================================  ==========================================================

v1 targets are XPath expressions and become ``xpath=`` selectors. Inline element look-ups
in templates (``${//xpath}``, ``${@//xpath}``) become explicit ``extract`` steps placed
before the step that uses them. ``MOVE_BY_OFFSET``, ``${@}``, ``${@#}``, ``${-1}`` and
WAIT conditions without a v2 equivalent are rejected with a migration hint.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Final

from nauto.core.errors import ParseError
from nauto.workflows.ir import Step, Workflow
from nauto.workflows.parsers.common import Location, build_step, build_workflow

__all__ = ["LEGACY_KEYS", "convert"]

LEGACY_KEYS: Final[Mapping[str, str]] = {
    "ADD": "NumpadAdd",
    "ALT": "Alt",
    "ARROW_DOWN": "ArrowDown",
    "ARROW_LEFT": "ArrowLeft",
    "ARROW_RIGHT": "ArrowRight",
    "ARROW_UP": "ArrowUp",
    "BACKSPACE": "Backspace",
    "BACK_SPACE": "Backspace",
    "CANCEL": "Cancel",
    "CLEAR": "Clear",
    "COMMAND": "Meta",
    "CONTROL": "Control",
    "DECIMAL": "NumpadDecimal",
    "DELETE": "Delete",
    "DIVIDE": "NumpadDivide",
    "DOWN": "ArrowDown",
    "END": "End",
    "ENTER": "Enter",
    "EQUALS": "Equal",
    "ESCAPE": "Escape",
    **{f"F{n}": f"F{n}" for n in range(1, 13)},
    "HELP": "Help",
    "HOME": "Home",
    "INSERT": "Insert",
    "LEFT": "ArrowLeft",
    "LEFT_ALT": "Alt",
    "LEFT_CONTROL": "Control",
    "LEFT_SHIFT": "Shift",
    "META": "Meta",
    "MULTIPLY": "NumpadMultiply",
    **{f"NUMPAD{n}": f"Numpad{n}" for n in range(10)},
    "PAGE_DOWN": "PageDown",
    "PAGE_UP": "PageUp",
    "PAUSE": "Pause",
    "RETURN": "Enter",
    "RIGHT": "ArrowRight",
    "SEMICOLON": "Semicolon",
    "SHIFT": "Shift",
    "SPACE": "Space",
    "SUBTRACT": "NumpadSubtract",
    "TAB": "Tab",
    "UP": "ArrowUp",
}
"""v1 special-key placeholders (``${ENTER}``) mapped to Playwright key names."""

_PLACEHOLDER: Final = re.compile(r"\$\{(.*?)\}")

# WAIT condition -> (kind, element state for UNTIL, element state for UNTIL_NOT)
_WAITS: Final[Mapping[str, tuple[str, str | None, str | None]]] = {
    "PRESENCE_OF_ELEMENT_LOCATED": ("element", "attached", "detached"),
    "PRESENCE_OF_ALL_ELEMENTS_LOCATED": ("element", "attached", "detached"),
    "VISIBILITY_OF": ("element", "visible", "hidden"),
    "VISIBILITY_OF_ELEMENT_LOCATED": ("element", "visible", "hidden"),
    "VISIBILITY_OF_ALL_ELEMENTS_LOCATED": ("element", "visible", "hidden"),
    "VISIBILITY_OF_ANY_ELEMENTS_LOCATED": ("element", "visible", "hidden"),
    "ELEMENT_TO_BE_CLICKABLE": ("element", "visible", "hidden"),
    "INVISIBILITY_OF_ELEMENT": ("element", "hidden", "visible"),
    "INVISIBILITY_OF_ELEMENT_LOCATED": ("element", "hidden", "visible"),
    "STALENESS_OF": ("element", "detached", "attached"),
    "TITLE_CONTAINS": ("title_contains", None, None),
    "TITLE_IS": ("title_is", None, None),
    "URL_CONTAINS": ("url_contains", None, None),
    "URL_TO_BE": ("url_is", None, None),
}


def _literal(text: str) -> str:
    """Escape ``$`` so v1 literal strings are never treated as v2 templates."""
    return text.replace("$", "$$")


def _xpath(target: str) -> str:
    return "xpath=" + _literal(target.strip())


class _Converter:
    def __init__(self, document: Mapping[str, object], source: str) -> None:
        self.source = source
        self.document = document
        self.steps: list[Step] = []
        self.extracts = 0
        self.outputs = 0
        self.uses_out0 = False
        self.index = 0

    @property
    def where(self) -> Location:
        return Location(self.source, path=f"commands.{self.index}")

    def add(self, action: str, **fields: object) -> None:
        self.steps.append(build_step(action, fields, self.where))

    def fail(self, message: str) -> ParseError:
        return self.where.error(message)

    # ------------------------------------------------------------ templates
    def template(self, text: str) -> str:
        """Translate a v1 dynamic template, emitting extract steps for DOM look-ups."""
        parts: list[str] = []
        position = 0
        for match in _PLACEHOLDER.finditer(text):
            parts.append(_literal(text[position : match.start()]))
            position = match.end()
            value = match.group(1)
            if value in {"@", "@#", "-1"}:
                raise self.fail(
                    f"v1 placeholder '${{{value}}}' has no v2 equivalent; use variables"
                )
            if value.isdigit():
                if value == "0":
                    self.uses_out0 = True
                parts.append(f"${{_out{value}}}")
            elif value.startswith("@"):
                parts.append(self._extract(value[1:], everything=True))
            elif value.startswith(("/", "(")):
                parts.append(self._extract(value, everything=False))
            else:
                parts.append("${" + value + "}")
        parts.append(_literal(text[position:]))
        return "".join(parts)

    def _extract(self, xpath: str, *, everything: bool) -> str:
        self.extracts += 1
        name = f"_find{self.extracts}"
        self.add("extract", selector=_xpath(xpath), into=name, all=everything)
        return "${" + name + "}"

    # ------------------------------------------------------------ keyboard
    def keys(self, selector: str | None, raw: str) -> None:
        """Emit type/press steps for a v1 key string such as ``"text${ENTER}"``."""
        position = 0
        for match in _PLACEHOLDER.finditer(raw):
            if match.start() > position:
                self.add("type", selector=selector, text=_literal(raw[position : match.start()]))
            self.add("press", selector=selector, key=self._key(match.group(1)))
            position = match.end()
        if position < len(raw):
            self.add("type", selector=selector, text=_literal(raw[position:]))

    def _key(self, name: str) -> str:
        try:
            return LEGACY_KEYS[name]
        except KeyError:
            raise self.fail(f"unsupported v1 special key '${{{name}}}'") from None

    def held_keys(self, logic: str, raw: str) -> None:
        action = "key_down" if logic == "KEY_DOWN" else "key_up"
        position = 0
        for match in _PLACEHOLDER.finditer(raw):
            for char in raw[position : match.start()]:
                self.add(action, key=_literal(char))
            self.add(action, key=self._key(match.group(1)))
            position = match.end()
        for char in raw[position:]:
            self.add(action, key=_literal(char))

    # ------------------------------------------------------------ helpers
    def _target(self, target: object, *, required: bool = True) -> str | None:
        if target is None or target == "":
            if required:
                raise self.fail("this command needs a target")
            return None
        if not isinstance(target, str | int | float):
            raise self.fail("target must be a string or number")
        return str(target)

    def _offsets(self, argv: list[object]) -> tuple[float, float]:
        try:
            return float(str(argv[0])), float(str(argv[1]))
        except (IndexError, ValueError):
            raise self.fail("expected argv [x_offset, y_offset]") from None

    def _in_place(self, button: str, times: int) -> None:
        for _ in range(times):
            self.add("mouse_down", button=button)
            self.add("mouse_up", button=button)

    # ------------------------------------------------------------ commands
    def cmd_get(self, target: object, argv: list[object]) -> None:
        self.add("goto", url=_literal(self._target(target) or ""))

    def cmd_dget(self, target: object, argv: list[object]) -> None:
        self.add("goto", url=self.template(self._target(target) or ""))

    def cmd_snap(self, target: object, argv: list[object]) -> None:
        self.add("snapshot")

    def cmd_pause(self, target: object, argv: list[object]) -> None:
        self.add("sleep", seconds=self._target(target))

    def cmd_printf(self, target: object, argv: list[object]) -> None:
        self.outputs += 1
        message = self.template(self._target(target, required=False) or "")
        self.add("log", message=message, into=f"_out{self.outputs}")

    def cmd_refresh(self, target: object, argv: list[object]) -> None:
        self.add("reload")

    def cmd_wait(self, target: object, argv: list[object]) -> None:
        text = self._target(target) or ""
        if len(argv) < 2 or argv[0] not in {"UNTIL", "UNTIL_NOT"} or not isinstance(argv[1], str):
            raise self.fail('expected argv ["UNTIL" | "UNTIL_NOT", <CONDITION>]')
        negate = argv[0] == "UNTIL_NOT"
        kind, state, negated = _WAITS.get(argv[1], (None, None, None))
        if kind == "element":
            self.add("wait_for", selector=_xpath(text), state=negated if negate else state)
        elif kind is not None and not negate:
            if kind == "title_contains":
                self.add("assert_title", title=_literal(text))
            elif kind == "title_is":
                self.add("assert_title", title=_literal(text), exact=True)
            elif kind == "url_contains":
                self.add("assert_url", url="*" + _literal(text).replace("*", "") + "*")
            else:
                self.add("assert_url", url=_literal(text))
        else:
            raise self.fail(f"WAIT {argv[0]} {argv[1]} has no v2 equivalent")

    def cmd_click(self, target: object, argv: list[object]) -> None:
        selector = self._target(target, required=False)
        if selector is None:
            self._in_place("left", 1)
        else:
            self.add("click", selector=_xpath(selector))

    def cmd_context_click(self, target: object, argv: list[object]) -> None:
        selector = self._target(target, required=False)
        if selector is None:
            self._in_place("right", 1)
        else:
            self.add("click", selector=_xpath(selector), button="right")

    def cmd_double_click(self, target: object, argv: list[object]) -> None:
        selector = self._target(target, required=False)
        if selector is None:
            self._in_place("left", 2)
        else:
            self.add("double_click", selector=_xpath(selector))

    def cmd_click_and_hold(self, target: object, argv: list[object]) -> None:
        selector = self._target(target, required=False)
        self.add("mouse_down", selector=_xpath(selector) if selector else None)

    def cmd_release(self, target: object, argv: list[object]) -> None:
        selector = self._target(target, required=False)
        self.add("mouse_up", selector=_xpath(selector) if selector else None)

    def cmd_drag_and_drop(self, target: object, argv: list[object]) -> None:
        if not argv or not isinstance(argv[0], str):
            raise self.fail("expected argv [<destination XPATH>]")
        source = _xpath(self._target(target) or "")
        self.add("drag_and_drop", source=source, target=_xpath(argv[0]))

    def cmd_drag_and_drop_by_offset(self, target: object, argv: list[object]) -> None:
        dx, dy = self._offsets(argv)
        self.add("drag", selector=_xpath(self._target(target) or ""), dx=dx, dy=dy)

    def cmd_move_to_element(self, target: object, argv: list[object]) -> None:
        self.add("hover", selector=_xpath(self._target(target) or ""))

    def cmd_move_to_element_with_offset(self, target: object, argv: list[object]) -> None:
        x, y = self._offsets(argv)
        self.add("hover", selector=_xpath(self._target(target) or ""), x=x, y=y)

    def cmd_move_by_offset(self, target: object, argv: list[object]) -> None:
        raise self.fail("MOVE_BY_OFFSET is not supported; use mouse_move with page coordinates")

    def cmd_send_keys(self, target: object, argv: list[object]) -> None:
        raw_selector = self._target(target, required=False)
        selector = _xpath(raw_selector) if raw_selector else None
        for item in argv:
            if isinstance(item, list | tuple):
                if len(item) < 2 or not isinstance(item[1], str):
                    raise self.fail(
                        'key actions look like ["KEY_DOWN" | "KEY_UP" | "SEND", <KEYS>]'
                    )
                logic, keys = item[0], item[1]
                if logic in {"KEY_DOWN", "KEY_UP"}:
                    self.held_keys(str(logic), keys)
                else:
                    self.keys(selector, keys)
            else:
                self.keys(selector, str(item))

    def cmd_dsend_keys(self, target: object, argv: list[object]) -> None:
        raw_selector = self._target(target, required=False)
        selector = _xpath(raw_selector) if raw_selector else None
        for item in argv:
            if isinstance(item, str):
                self.add("type", selector=selector, text=self.template(item))

    # ------------------------------------------------------------ document
    def run(self) -> Workflow:
        name, env = self.document.get("name"), self.document.get("env")
        commands = self.document.get("commands")
        unknown = sorted(set(self.document) - {"name", "env", "commands"})
        if unknown:
            raise ParseError(f"unknown v1 journal key '{unknown[0]}'", source=self.source)
        if not isinstance(name, str) or not isinstance(commands, list):
            raise ParseError(
                "a v1 journal needs a 'name' and a 'commands' list", source=self.source
            )
        for self.index, raw in enumerate(commands):
            label, target, argv = self._split(raw)
            handler = _COMMANDS.get(label)
            if handler is None:
                raise self.fail(f"unknown v1 command '{label}'")
            handler(self, target, argv or [])
        if self.uses_out0:
            self.index = 0
            prefix = build_step(
                "set", {"name": "_out0", "value": _literal(f"{env},{name}")}, self.where
            )
            self.steps.insert(0, prefix)
        return build_workflow(name=name, env=env, steps=self.steps, where=Location(self.source))

    def _split(self, raw: object) -> tuple[str, object, list[object] | None]:
        if not isinstance(raw, list) or not raw or not isinstance(raw[0], str):
            raise self.fail('a v1 command looks like ["LABEL", <target or {"target", "argv"}>]')
        target: object = None
        argv: object = None
        if len(raw) > 1:
            if isinstance(raw[1], Mapping):
                target, argv = raw[1].get("target"), raw[1].get("argv")
            else:
                target = raw[1]
        if argv is not None and not isinstance(argv, list):
            argv = [argv]
        return raw[0].upper(), target, argv


_Handler = Callable[[_Converter, object, list[object]], None]

_COMMANDS: Final[Mapping[str, _Handler]] = {
    "GET": _Converter.cmd_get,
    "DGET": _Converter.cmd_dget,
    "SNAP": _Converter.cmd_snap,
    "PAUSE": _Converter.cmd_pause,
    "PRINTF": _Converter.cmd_printf,
    "REFRESH": _Converter.cmd_refresh,
    "WAIT": _Converter.cmd_wait,
    "CLICK": _Converter.cmd_click,
    "CONTEXT_CLICK": _Converter.cmd_context_click,
    "DOUBLE_CLICK": _Converter.cmd_double_click,
    "CLICK_AND_HOLD": _Converter.cmd_click_and_hold,
    "RELEASE": _Converter.cmd_release,
    "DRAG_AND_DROP": _Converter.cmd_drag_and_drop,
    "DRAG_AND_DROP_BY_OFFSET": _Converter.cmd_drag_and_drop_by_offset,
    "MOVE_TO_ELEMENT": _Converter.cmd_move_to_element,
    "MOVE_TO_ELEMENT_WITH_OFFSET": _Converter.cmd_move_to_element_with_offset,
    "MOVE_BY_OFFSET": _Converter.cmd_move_by_offset,
    "SEND_KEYS": _Converter.cmd_send_keys,
    "DSEND_KEYS": _Converter.cmd_dsend_keys,
}
"""v1 command label to converter method: an explicit allowlist, no dynamic lookup."""


def convert(document: Mapping[str, object], *, source: str) -> Workflow:
    """Convert a decoded v1 journal document into a :class:`Workflow`."""
    return _Converter(document, source).run()
