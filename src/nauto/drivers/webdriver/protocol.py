"""Small WebDriver BiDi helpers: values, keys and resource types.

* :func:`serialize` turns Python values into BiDi ``LocalValue`` objects and
  :func:`deserialize` turns ``RemoteValue`` objects back (nodes become ``None``, windows
  their browsing-context id).
* :func:`key_actions` turns ``"Control+Shift+KeyA"`` chords and text into ``key``
  actions; :data:`KEYS` maps key names to WebDriver's code points.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

__all__ = ["KEYS", "deserialize", "key_actions", "key_value", "resource_type", "serialize"]

KEYS: Final = {
    "Cancel": "",
    "Help": "",
    "Backspace": "",
    "Tab": "",
    "Clear": "",
    "Enter": "",
    "Shift": "",
    "Control": "",
    "Alt": "",
    "Pause": "",
    "Escape": "",
    " ": " ",
    "Space": " ",
    "PageUp": "",
    "PageDown": "",
    "End": "",
    "Home": "",
    "ArrowLeft": "",
    "ArrowUp": "",
    "ArrowRight": "",
    "ArrowDown": "",
    "Insert": "",
    "Delete": "",
    "Meta": "",
    **{f"F{n}": chr(0xE031 + n - 1) for n in range(1, 13)},
}
_MODIFIERS: Final = {"Shift", "Control", "Alt", "Meta", "ControlOrMeta"}


def key_value(name: str, *, mac: bool = False) -> str:
    """WebDriver's value for a key name (``Enter``, ``KeyA``, ``Digit1``, ``a``)."""
    if name == "ControlOrMeta":
        name = "Meta" if mac else "Control"
    if name in KEYS:
        return KEYS[name]
    if len(name) == 4 and name.startswith("Key") and name[3].isalpha():
        return name[3].lower()
    if len(name) == 6 and name.startswith("Digit") and name[5].isdigit():
        return name[5]
    if len(name) == 1:
        return name
    raise ValueError(f"unknown key {name!r}")


def key_actions(chord: str, *, mac: bool = False) -> list[dict[str, str]]:
    """Key actions pressing ``chord`` (``Enter``, ``Control+A``, ``Shift+KeyH``)."""
    names = chord.split("+") if chord != "+" else ["+"]
    if "" in names:  # "Control++" presses plus
        names = [name for name in names if name] + ["+"]
    *held, last = names
    for name in held:
        if name not in _MODIFIERS:
            raise ValueError(f"{chord!r}: {name!r} is not a modifier (Shift, Control, Alt, Meta)")
    downs = [key_value(name, mac=mac) for name in held]
    value = key_value(last, mac=mac)
    if "" in downs and len(value) == 1 and value.isalpha():
        value = value.upper()
    actions = [{"type": "keyDown", "value": key} for key in downs]
    actions += [{"type": "keyDown", "value": value}, {"type": "keyUp", "value": value}]
    actions += [{"type": "keyUp", "value": key} for key in reversed(downs)]
    return actions


def serialize(value: Any) -> dict[str, Any]:
    """A Python value as a BiDi ``LocalValue``."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean", "value": value}
    if isinstance(value, int | float):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            text = "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
            return {"type": "number", "value": text}
        return {"type": "number", "value": value}
    if isinstance(value, str):
        return {"type": "string", "value": value}
    if isinstance(value, Mapping):
        if set(value) == {"sharedId"} or ("handle" in value and "sharedId" in value):
            return dict(value)  # already a reference
        return {"type": "object", "value": [[str(k), serialize(v)] for k, v in value.items()]}
    if isinstance(value, list | tuple):
        return {"type": "array", "value": [serialize(item) for item in value]}
    raise TypeError(f"cannot pass a {type(value).__name__} to the page")


def deserialize(remote: Mapping[str, Any]) -> Any:
    """A BiDi ``RemoteValue`` as Python data."""
    kind = remote.get("type")
    value = remote.get("value")
    if kind in {"undefined", "null"}:
        return None
    if kind in {"string", "boolean"}:
        return value
    if kind == "number":
        if value in {"NaN", "-0", "Infinity", "-Infinity"}:
            return {"NaN": math.nan, "-0": -0.0, "Infinity": math.inf, "-Infinity": -math.inf}[
                value
            ]
        return value
    if kind == "bigint":
        return int(str(value))
    if kind in {"array", "set", "nodelist", "htmlcollection"}:
        return [deserialize(item) for item in value or ()]
    if kind in {"object", "map"}:
        result: dict[str, Any] = {}
        for key, item in value or ():
            name = key if isinstance(key, str) else str(deserialize(key))
            result[name] = deserialize(item)
        return result
    if kind == "date":
        return value
    if kind == "regexp":
        return f"/{value['pattern']}/{value.get('flags', '')}" if value else None
    if kind == "window":
        return value.get("context") if value else None
    return None  # nodes, functions, errors, promises ... are not data


def resource_type(request: Mapping[str, Any]) -> str:
    """Playwright-style resource type of a BiDi network request."""
    destination = str(request.get("destination") or "")
    initiator = str(request.get("initiatorType") or "")
    return {
        "document": "document",
        "iframe": "document",
        "frame": "document",
        "style": "stylesheet",
        "script": "script",
        "image": "image",
        "font": "font",
        "audio": "media",
        "video": "media",
        "track": "media",
    }.get(destination) or {"xmlhttprequest": "xhr", "fetch": "fetch"}.get(initiator, "other")
