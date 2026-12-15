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
    """The outcome of a step, workflow or job."""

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
    """One step of a workflow, or one browser action of a Python task."""

    index: int
    """The step's position in its workflow, from 0."""
    action: str
    """The action's name (``goto``, ``click`` ...)."""
    label: str | None = None
    """The step's ``label``, if it has one."""
    status: Status
    attempts: int = 0
    """How many times the step ran (more than one with ``retries``)."""
    duration_ms: float = 0.0
    error: str | None = None
    """Why the step failed."""
    code: str | None = None
    """The error's stable code (``ELEMENT_NOT_FOUND``, ``AMBIGUOUS_LOCATOR`` ...) when the
    step failed with a nauto error."""
    hint: str | None = None
    """What to do about the error, when nauto knows."""
    value: str | None = None
    """Value produced by ``extract`` or ``log`` (secrets redacted)."""


class Artifact(_Result):
    """A file a job produced: a screenshot, PDF, download, trace or page snapshot."""

    name: str
    """The file name."""
    kind: ArtifactKind
    """``snapshot``, ``screenshot``, ``pdf``, ``download`` or ``trace``."""
    media_type: str
    """The content's media type (``image/png`` ...)."""
    size: int
    """The size in bytes."""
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
    """The workflow's ``env`` grouping label, if it has one."""
    status: Status
    duration_ms: float = 0.0
    steps: tuple[StepResult, ...] = ()
    """Every step, in order, including the ones skipped after a failure."""
    outputs: tuple[str, ...] = ()
    """Messages logged by this workflow (secrets redacted)."""

    @property
    def failed_step(self) -> StepResult | None:
        """The step that failed the workflow, if one did."""
        return next((step for step in self.steps if step.status is Status.FAILED), None)


class JobResult(_Result):
    """One job: a task run or a chain of workflows, in one browser."""

    job_id: str
    name: str
    """The task's or workflow's name."""
    status: Status
    browser: str | None = None
    """The browser the job ran in (``chrome``, ``firefox`` ...)."""
    attempts: int = 1
    """How many times the job ran (more than one when a task has ``retries``)."""
    started_at: datetime
    finished_at: datetime
    duration_ms: float = 0.0
    workflows: tuple[WorkflowResult, ...] = ()
    """The workflows the job ran; a Python task is one workflow of its browser actions."""
    outputs: tuple[str, ...] = ()
    """Messages from ``log`` steps and ``nauto.log()``, in order (secrets redacted)."""
    variables: dict[str, str] = Field(default_factory=dict)
    """Final non-secret variables (secrets redacted)."""
    artifacts: tuple[Artifact, ...] = ()
    """Screenshots, downloads, traces and other files the job produced."""
    error: str | None = None
    """Why the job failed, when the failure is not attributable to a single step."""
    value: Any = None
    """What a Python task returned, converted to JSON-compatible data (secrets redacted)."""
    traceback: str | None = None
    """The script's part of the traceback when a Python task raised an exception."""

    @property
    def ok(self) -> bool:
        """Whether the job passed."""
        return self.status is Status.PASSED


class RunReport(_Result):
    """What a run did: every job's result, in input order."""

    started_at: datetime
    """When the run started (UTC)."""
    finished_at: datetime
    """When the last job finished (UTC)."""
    duration_ms: float
    """Wall-clock time of the whole run, in milliseconds."""
    jobs: tuple[JobResult, ...]
    """One result per job, in input order."""

    @property
    def passed(self) -> int:
        """How many jobs passed."""
        return sum(job.status is Status.PASSED for job in self.jobs)

    @property
    def failed(self) -> int:
        """How many jobs failed."""
        return sum(job.status is Status.FAILED for job in self.jobs)

    @property
    def skipped(self) -> int:
        """How many jobs were skipped."""
        return sum(job.status is Status.SKIPPED for job in self.jobs)

    @property
    def ok(self) -> bool:
        """Whether every job passed."""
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
