"""Validation of requests submitted to the HTTP API."""

from __future__ import annotations

import json
import re
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

__all__ = [
    "Row",
    "RunRequest",
    "ScriptBody",
    "TaskRequest",
    "WorkflowKey",
    "parse_dictionary",
]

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
    if not text:
        return None
    if len(text) > 254 or not _EMAIL.fullmatch(text):
        raise ValueError("receipt must be a single email address")
    return text


Receipt = Annotated[str | None, BeforeValidator(_check_email)]
Dictionary = Annotated[dict[str, str], BeforeValidator(parse_dictionary)]


class Row(BaseModel):
    """One table row from the UI (unknown columns are ignored)."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    usrId: Text | None = None  # noqa: N815 - wire format of the existing UI
    orderId: Text | None = None  # noqa: N815
    env: Text | None = None
    name: Text | None = None
    lut: Dictionary = Field(default_factory=dict)


class TaskRequest(BaseModel):
    """``POST /api/job`` and ``/api/scan``: catalog workflows per table row."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    receipt: Receipt = None
    """Where the report is emailed (optional)."""
    data: Annotated[list[Row], Field(min_length=1)]


ScriptFormat = Literal["dsl", "json", "xml", "csv", "tsv"]


class ScriptBody(BaseModel):
    """Script text sent from the editor."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    format: ScriptFormat = "dsl"
    source: Annotated[str, StringConstraints(max_length=1_000_000)]
    name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")] = "script"
    """Default workflow name (the script id) for documents that do not name one."""


class WorkflowKey(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    env: Text
    name: Text


class RunRequest(BaseModel):
    """``POST /api/run``: run one catalog workflow or a script, once or per data row."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    workflow: WorkflowKey | None = None
    """A catalog workflow to run."""
    script: ScriptBody | None = None
    """Or an unsaved script (all its workflows run, in order, in each job)."""
    variables: Dictionary = Field(default_factory=dict)
    rows: Annotated[list[Dictionary], Field(max_length=10_000)] = Field(default_factory=list)
    """Optional data rows: one parallel job per row (row values override variables)."""
    receipt: Receipt = None

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        if (self.workflow is None) == (self.script is None):
            raise ValueError("give either a workflow or a script to run")
        return self
