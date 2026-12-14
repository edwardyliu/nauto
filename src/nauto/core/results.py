"""Result models. All are immutable and JSON-serialisable (``model_dump_json()``)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from nauto.core.errors import TaskFailedError

__all__ = [
    "Artifact",
    "ArtifactKind",
    "JobResult",
    "RunReport",
    "Status",
    "StepResult",
    "WorkflowResult",
]

ArtifactKind = Literal["snapshot", "screenshot", "pdf", "download", "trace"]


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
    code: str | None = None
    """The error's stable code (``ELEMENT_NOT_FOUND``, ``AMBIGUOUS_LOCATOR`` ...) when the
    step failed with a nauto error."""
    hint: str | None = None
    """What to do about the error, when nauto knows."""
    value: str | None = None
    """Value produced by ``extract`` or ``log`` (secrets redacted)."""


class Artifact(_Result):
    name: str
    kind: ArtifactKind
    media_type: str
    size: int
    path: Path | None = None
    """File location when the runner has an ``artifacts_dir``."""
    data: bytes | None = Field(default=None, exclude=True, repr=False)
    """In-memory content when there is no ``artifacts_dir`` (excluded from JSON)."""

    def read_bytes(self) -> bytes:
        """The artifact's content, from memory or from its file."""
        if self.data is not None:
            return self.data
        if self.path is not None:
            return self.path.read_bytes()
        raise ValueError(f"artifact {self.name} has no content")


class WorkflowResult(_Result):
    """A workflow's outcome; a Python task is reported as one workflow whose steps are the
    browser actions it performed."""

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
    browser: str | None = None
    """The browser the job ran in (``chrome``, ``firefox`` ...)."""
    attempts: int = 1
    started_at: datetime
    finished_at: datetime
    duration_ms: float = 0.0
    workflows: tuple[WorkflowResult, ...] = ()
    outputs: tuple[str, ...] = ()
    """Messages from ``log`` steps and ``nauto.log()``, in order (secrets redacted)."""
    variables: dict[str, str] = Field(default_factory=dict)
    """Final non-secret variables (secrets redacted)."""
    artifacts: tuple[Artifact, ...] = ()
    error: str | None = None
    """Why the job failed, when the failure is not attributable to a single step."""
    value: Any = None
    """What a Python task returned, converted to JSON-compatible data (secrets redacted)."""
    traceback: str | None = None
    """The script's part of the traceback when a Python task raised an exception."""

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

    @property
    def values(self) -> list[Any]:
        """What each job's task returned, in input order (``None`` for failed jobs)."""
        return [job.value if job.ok else None for job in self.jobs]

    @property
    def value(self) -> Any:
        """The return value of a single task run.

        Raises :class:`~nauto.core.errors.TaskFailedError` if that run failed, and
        :class:`ValueError` if the report holds more than one job (use :attr:`values`).
        """
        if len(self.jobs) != 1:
            raise ValueError(f"the report has {len(self.jobs)} jobs; use .values")
        job = self.jobs[0]
        if not job.ok:
            reason = job.error or _first_step_error(job) or job.status.value
            raise TaskFailedError(f"{job.name} {job.status.value}: {reason}")
        return job.value


def _first_step_error(job: JobResult) -> str | None:
    for workflow in job.workflows:
        step = workflow.failed_step
        if step is not None:
            label = f" {step.label}" if step.label else ""
            return f"{step.action}{label}: {step.error}"
    return None
