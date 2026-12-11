"""Validation of task requests submitted to the HTTP API."""

from __future__ import annotations

import json
import re
from typing import Annotated, Final

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

__all__ = ["Row", "TaskRequest", "parse_dictionary"]

_EMAIL: Final = re.compile(r"[^@\s<>,;:\"'()\[\]\\]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_VARIABLE: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


def parse_dictionary(value: object) -> dict[str, str]:
    """Accept the UI's "Dictionary" field: an object, JSON object text or ``k=v; k=v``."""
    if value is None or value == "":
        return {}
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                value = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"dictionary is not valid JSON: {exc.msg}") from None
        else:
            pairs: dict[str, str] = {}
            for chunk in re.split(r"[;\n]", text):
                if not chunk.strip():
                    continue
                key, sep, item = chunk.partition("=")
                if not sep:
                    raise ValueError("dictionary entries look like key=value; key=value")
                pairs[key.strip()] = item.strip()
            value = pairs
    if not isinstance(value, dict):
        raise ValueError("dictionary must be an object")
    result: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not _VARIABLE.fullmatch(key):
            raise ValueError(f"invalid dictionary key {key!r}")
        if isinstance(item, bool):
            result[key] = "true" if item else "false"
        elif isinstance(item, str | int | float):
            result[key] = str(item)
        else:
            raise ValueError(f"dictionary value for {key!r} must be a string or number")
        if len(result[key]) > 2_000:
            raise ValueError(f"dictionary value for {key!r} is too long")
    if len(result) > 50:
        raise ValueError("dictionary has too many entries")
    return result


def _check_email(value: object) -> object:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if len(text) > 254 or not _EMAIL.fullmatch(text):
        raise ValueError("receipt must be a single email address")
    return text


class Row(BaseModel):
    """One table row from the UI (unknown columns are ignored)."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    usrId: Text | None = None  # noqa: N815 - wire format of the existing UI
    orderId: Text | None = None  # noqa: N815
    env: Text | None = None
    name: Text | None = None
    lut: Annotated[dict[str, str], BeforeValidator(parse_dictionary)] = Field(default_factory=dict)


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    receipt: Annotated[str, BeforeValidator(_check_email)]
    """Where the report is emailed."""
    data: Annotated[list[Row], Field(min_length=1)]
