"""What travels through the cluster: run requests from clients, and the jobs and session
commands the gateway puts on Redis for workers. Everything is JSON, validated on both
sides (workers never trust the queue)."""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

__all__ = [
    "JobSpec",
    "RunRequest",
    "ScriptSource",
    "SessionCommand",
    "SessionRequest",
    "WorkflowSource",
]

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ScriptId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
BrowserName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:@/\\ -]{1,200}$")]
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScriptSource(_Model):
    """A Python script: a library script by ``id``, or ``source`` sent with the run."""

    id: ScriptId | None = None
    source: Annotated[str, StringConstraints(max_length=1_000_000)] | None = None
    filename: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,100}\.py$")] = (
        "script.py"
    )

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.id is None) == (self.source is None):
            raise ValueError("give a library script id or its source")
        return self


class WorkflowSource(_Model):
    """Declarative workflows: a library document by ``id``, or ``source`` and ``format``."""

    id: ScriptId | None = None
    source: Annotated[str, StringConstraints(max_length=1_000_000)] | None = None
    format: Literal["json", "xml", "csv", "tsv"] = "json"
    chain: bool = False
    """Run every workflow in one session per row (instead of one job per workflow)."""
    only: list[Name] = Field(default_factory=list, max_length=1_000)
    """Run only the workflows with these names (default: all of them)."""

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.id is None) == (self.source is None):
            raise ValueError("give a library document id or its source")
        return self


class RunRequest(_Model):
    """``POST /api/runs``: a script's task or workflows, once per row and per browser."""

    script: ScriptSource | None = None
    task: Name | None = None
    workflows: WorkflowSource | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=100_000)
    """One job per row (row values override ``inputs``); none means one job."""
    inputs: dict[str, Any] = Field(default_factory=dict)
    """Task inputs or workflow variables shared by every row."""
    browsers: list[BrowserName] = Field(default_factory=list, max_length=16)
    """Run everything in each of these browsers; default: any worker's first browser."""
    title: Name | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.script is None) == (self.workflows is None):
            raise ValueError("give a script or workflows")
        if self.workflows is not None and self.task is not None:
            raise ValueError("task applies to scripts")
        for row in [self.inputs, *self.rows]:
            for key in row:
                if not _VARIABLE.fullmatch(str(key)):
                    raise ValueError(f"invalid input name {key!r}")
        if len(json.dumps(self.rows, default=str)) > 4 * 1024 * 1024:
            raise ValueError("the rows are too large")
        return self


class JobSpec(_Model):
    """One job on a queue stream."""

    run_id: str
    job_id: str
    index: int
    name: str
    browser: str
    kind: Literal["python", "workflow", "session"]
    script_sha: str | None = None
    """Python: the run's script, stored once in Redis by its SHA-256."""
    filename: str = "script.py"
    task: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)
    workflows: list[dict[str, Any]] = Field(default_factory=list)
    """Workflows: their canonical JSON, run in order in one session."""
    variables: dict[str, str] = Field(default_factory=dict)
    session: dict[str, Any] | None = None
    """Sessions: ``{"id", "name", "reply"}`` (where the worker answers)."""

    def dumps(self) -> str:
        return self.model_dump_json()


class SessionRequest(_Model):
    """``POST /api/sessions``: open a remote browser session."""

    browser: BrowserName | None = None
    name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] | None = None


class SessionCommand(_Model):
    """A tool call relayed to the worker that holds a session."""

    request_id: str
    session: str
    tool: Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,64}$")]
    arguments: dict[str, Any] = Field(default_factory=dict)
