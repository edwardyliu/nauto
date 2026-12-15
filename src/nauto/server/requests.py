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
    "ScriptFormat",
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


ScriptFormat = Literal["python", "json", "xml", "csv", "tsv"]
ScriptId = Annotated[
    str, StringConstraints(pattern=r"^(catalog/[A-Za-z0-9_./ -]{1,200}|[a-z0-9][a-z0-9_-]{0,63})$")
]


class ScriptBody(BaseModel):
    """Script text sent from the editor."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    format: ScriptFormat = "python"
    source: Annotated[str, StringConstraints(max_length=1_000_000)]
    name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")] = "script"
    """The script id: the default workflow name for documents that do not name one, and
    the file name of Python scripts."""


class WorkflowKey(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    env: Text
    name: Text


class RunRequest(BaseModel):
    """``POST /api/run``: run a catalog workflow, a script, or a stored Python script's
    task, once or once per data row."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    workflow: WorkflowKey | None = None
    """A catalog workflow to run."""
    script: ScriptBody | None = None
    """Or an unsaved script: a Python script's task, or all the workflows of a JSON, XML or
    CSV document (in order, in each job)."""
    script_id: ScriptId | None = None
    """Or a stored Python script (library id, or ``catalog/...`` path) whose task runs."""
    task: (
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")] | None
    ) = None
    """The Python task to run (needed when the script defines several)."""
    variables: Dictionary = Field(default_factory=dict)
    """Workflow variables, or the inputs of a Python task."""
    rows: Annotated[list[Dictionary], Field(max_length=10_000)] = Field(default_factory=list)
    """Optional data rows: one parallel job per row (row values override variables)."""
    receipt: Receipt = None

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        targets = [self.workflow, self.script, self.script_id]
        if sum(target is not None for target in targets) != 1:
            raise ValueError("give one of: a workflow, a script, or a script_id to run")
        if self.task is not None and not self.is_python:
            raise ValueError("task applies to Python scripts")
        return self

    @property
    def is_python(self) -> bool:
        """Whether this runs a Python task (in a worker's script host process)."""
        if self.script is not None:
            return self.script.format == "python"
        return self.script_id is not None
