"""Jobs: the unit of parallel work.

A :class:`Job` runs one or more workflows (and/or Python task runs) **sequentially in one
isolated browser context** (shared cookies, storage and page), so a login workflow can be
followed by the workflows that need the session. Different jobs never share a context and
run in parallel up to the runner's concurrency. A Python task is usually its own job:
:meth:`Job.of_task` and :meth:`Job.task_matrix` (one job per input row).

Variable precedence, lowest to highest: workflow defaults, job variables (and secrets),
values set at runtime by earlier workflows of the same job (``extract``/``set``/``log``
with ``into``), then the run's own variables.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from nauto.core.specs import BrowserSpec
from nauto.scripting.task import Task
from nauto.workflows.ir import Workflow

__all__ = ["Job", "Run", "TaskRun", "WorkflowRun"]

_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def _check_variables(kind: str, variables: Mapping[str, str]) -> None:
    for name, value in variables.items():
        if not _NAME.fullmatch(name):
            raise ValueError(f"invalid {kind} name {name!r}")
        if not isinstance(value, str):
            raise TypeError(f"{kind} {name!r} must be a string, got {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class WorkflowRun:
    """One workflow inside a job, with variables specific to this run."""

    workflow: Workflow
    variables: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_variables("variable", self.variables)

    @property
    def name(self) -> str:
        return self.workflow.name

    @property
    def step_count(self) -> int | None:
        return len(self.workflow.steps)


@dataclass(frozen=True, slots=True)
class TaskRun:
    """One run of a Python task with its inputs (checked when the job starts)."""

    task: Task[..., Any]
    inputs: Mapping[str, object] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.task.name

    @property
    def step_count(self) -> int | None:
        """Unknown in advance: a task's steps depend on what its code does."""
        return None


Run = WorkflowRun | TaskRun


@dataclass(frozen=True, slots=True)
class Job:
    """Workflows (or task runs) executed in order in one isolated browser context."""

    runs: tuple[Run, ...]
    variables: Mapping[str, str] = field(default_factory=dict)
    """Variables visible to every workflow of the job."""
    secrets: Mapping[str, str] = field(default_factory=dict)
    """Like variables, but values are redacted from outputs, errors and logs (tasks read
    them with ``nauto.secret(name)``)."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    name: str | None = None
    retries: int = 0
    """Times a failed job is started again from scratch (a task's ``retries``)."""
    timeout: float | None = None
    """Seconds the job may take; overrides the runner's ``job_timeout`` when set."""
    browser: BrowserSpec | None = None
    """The browser to run in; ``None`` uses the runner's (``RunnerConfig.browser``)."""

    def __post_init__(self) -> None:
        if not self.runs:
            raise ValueError("a job needs at least one workflow")
        _check_variables("variable", self.variables)
        _check_variables("secret", self.secrets)
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", self.id):
            raise ValueError(f"invalid job id {self.id!r}")
        if not 0 <= self.retries <= 10:
            raise ValueError("job retries must be between 0 and 10")

    @property
    def label(self) -> str:
        """Display name: the explicit name or the run names joined by ``+``."""
        return self.name or "+".join(run.name for run in self.runs)

    @property
    def runs_tasks(self) -> bool:
        return any(isinstance(run, TaskRun) for run in self.runs)

    def on(self, browser: BrowserSpec | str, *, suffix: bool = False) -> Job:
        """This job, to run in ``browser`` (a spec or a name: ``"firefox"``), as a new
        job; with ``suffix`` its name ends in ``@<browser>``."""
        spec = BrowserSpec.parse(browser) if isinstance(browser, str) else browser
        return replace(
            self,
            browser=spec,
            id=uuid.uuid4().hex,
            name=f"{self.label}@{spec.name}" if suffix else self.name,
        )

    @staticmethod
    def across(jobs: Iterable[Job], browsers: Iterable[BrowserSpec | str]) -> list[Job]:
        """Every job in every browser (the browser matrix). With more than one browser,
        names end in ``@<browser>``: ``signup[2]@firefox``."""
        specs = [BrowserSpec.parse(b) if isinstance(b, str) else b for b in browsers]
        if not specs:
            raise ValueError("across() needs at least one browser")
        many = len(specs) > 1
        return [job.on(spec, suffix=many) for job in jobs for spec in specs]

    @classmethod
    def of_task(
        cls,
        task: Task[..., Any],
        inputs: Mapping[str, object] | None = None,
        *,
        secrets: Mapping[str, str] | None = None,
        id: str | None = None,
        name: str | None = None,
    ) -> Job:
        """A job running ``task`` once with ``inputs`` (using the task's retries and
        timeout)."""
        return cls(
            runs=(TaskRun(task, dict(inputs or {})),),
            secrets=dict(secrets or {}),
            id=id or uuid.uuid4().hex,
            name=name,
            retries=task.retries,
            timeout=task.timeout,
        )

    @classmethod
    def task_matrix(
        cls,
        task: Task[..., Any],
        rows: Iterable[Mapping[str, object]],
        *,
        inputs: Mapping[str, object] | None = None,
        secrets: Mapping[str, str] | None = None,
    ) -> list[Job]:
        """One job per row (row values override ``inputs``); with several rows, job
        names get a ``[row number]`` suffix."""
        table = list(rows) or [{}]
        base = dict(inputs or {})
        numbered = len(table) > 1
        return [
            cls.of_task(
                task,
                {**base, **row},
                secrets=secrets,
                name=f"{task.name}[{number}]" if numbered else task.name,
            )
            for number, row in enumerate(table, start=1)
        ]

    @classmethod
    def of(
        cls,
        *workflows: Workflow,
        variables: Mapping[str, str] | None = None,
        secrets: Mapping[str, str] | None = None,
        id: str | None = None,
        name: str | None = None,
    ) -> Job:
        """Build a job that runs ``workflows`` in order with shared ``variables``."""
        return cls(
            runs=tuple(WorkflowRun(workflow) for workflow in workflows),
            variables=dict(variables or {}),
            secrets=dict(secrets or {}),
            id=id or uuid.uuid4().hex,
            name=name,
        )

    @classmethod
    def matrix(
        cls,
        workflows: Iterable[Workflow],
        rows: Iterable[Mapping[str, str]],
        *,
        chain: bool = False,
        variables: Mapping[str, str] | None = None,
        secrets: Mapping[str, str] | None = None,
    ) -> list[Job]:
        """Expand workflows x data rows into jobs.

        With ``chain=False`` every (row, workflow) pair is its own job; with
        ``chain=True`` each row becomes one job running all workflows in order.
        Row values override ``variables``. With several rows, job names get a
        ``[row number]`` suffix.
        """
        flows = list(workflows)
        table = list(rows)
        base = dict(variables or {})
        numbered = len(table) > 1
        jobs: list[Job] = []
        for number, row in enumerate(table, start=1):
            merged = {**base, **row}
            suffix = f"[{number}]" if numbered else ""
            if chain:
                name = "+".join(flow.name for flow in flows) + suffix
                jobs.append(cls.of(*flows, variables=merged, secrets=secrets, name=name))
            else:
                jobs.extend(
                    cls.of(flow, variables=merged, secrets=secrets, name=flow.name + suffix)
                    for flow in flows
                )
        return jobs
