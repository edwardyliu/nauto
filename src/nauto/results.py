"""Result models. All are immutable and JSON-serialisable (``model_dump_json()``)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["Artifact", "JobResult", "RunReport", "Status", "StepResult", "WorkflowResult"]


class Status(StrEnum):
    PASSED = "passed"
    """Completed successfully."""
    FAILED = "failed"
    """Failed; for a step, the workflow stopped here."""
    SKIPPED = "skipped"
    """Not run because an earlier step or job failed."""
    IGNORED = "ignored"
    """An ``optional`` step failed and the workflow continued."""


class _Result(BaseModel):
    model_config = ConfigDict(frozen=True)


class StepResult(_Result):
    index: int
    action: str
    label: str | None = None
    status: Status
    attempts: int = 0
    duration_ms: float = 0.0
    error: str | None = None
    value: str | None = None
    """Value produced by ``extract`` or ``log`` (secrets redacted)."""


class Artifact(_Result):
    name: str
    kind: Literal["snapshot", "screenshot"]
    media_type: str
    size: int
    path: Path | None = None
    """File location when the runner has an ``artifacts_dir``."""
    data: bytes | None = Field(default=None, exclude=True, repr=False)
    """In-memory content when there is no ``artifacts_dir`` (excluded from JSON)."""


class WorkflowResult(_Result):
    name: str
    env: str | None = None
    status: Status
    duration_ms: float = 0.0
    steps: tuple[StepResult, ...] = ()
    outputs: tuple[str, ...] = ()
    """Messages logged by this workflow (secrets redacted)."""

    @property
    def failed_step(self) -> StepResult | None:
        return next((step for step in self.steps if step.status is Status.FAILED), None)


class JobResult(_Result):
    job_id: str
    name: str
    status: Status
    attempts: int = 1
    started_at: datetime
    finished_at: datetime
    duration_ms: float = 0.0
    workflows: tuple[WorkflowResult, ...] = ()
    outputs: tuple[str, ...] = ()
    """Messages from ``log`` steps, in order (secrets redacted)."""
    variables: dict[str, str] = Field(default_factory=dict)
    """Final non-secret variables (secrets redacted)."""
    artifacts: tuple[Artifact, ...] = ()
    error: str | None = None
    """Why the job failed, when the failure is not attributable to a single step."""

    @property
    def ok(self) -> bool:
        return self.status is Status.PASSED


class RunReport(_Result):
    started_at: datetime
    finished_at: datetime
    duration_ms: float
    jobs: tuple[JobResult, ...]

    @property
    def passed(self) -> int:
        return sum(job.status is Status.PASSED for job in self.jobs)

    @property
    def failed(self) -> int:
        return sum(job.status is Status.FAILED for job in self.jobs)

    @property
    def skipped(self) -> int:
        return sum(job.status is Status.SKIPPED for job in self.jobs)

    @property
    def ok(self) -> bool:
        return all(job.ok for job in self.jobs)
