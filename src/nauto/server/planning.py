"""Turning requests into parallel nauto jobs.

v1 ran every row of a request sequentially in one shared browser, so one user's session
leaked into the next. v2 gives every user their own isolated job (a ``SWAP USER`` login
followed by that user's workflows, in one browser context) and runs users in parallel.
Direct runs (``POST /api/run``) get one isolated job per data row: workflow jobs run in
the worker; Python task runs (:class:`PythonPlan`) run in a separate script host process.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any, Final

from nauto.core.errors import ConfigError
from nauto.core.results import JobResult, RunReport, Status
from nauto.engine.jobs import Job, WorkflowRun
from nauto.scripting.analyze import ScriptInfo, TaskInfo, analyze
from nauto.server.catalog import FIND_ORDER, GET_ORDER_BY_ID, SWAP_USER, Catalog, parse_script
from nauto.server.requests import Row, RunRequest, TaskRequest
from nauto.server.store import JobInfo
from nauto.workflows.ir import Workflow

__all__ = [
    "Plan",
    "PythonJob",
    "PythonPlan",
    "PythonScript",
    "ReportLine",
    "plan_direct",
    "plan_jobs",
    "plan_python",
    "plan_scan",
    "resolve_python",
    "resolve_run",
    "summarise_python",
]

_TITLE_LENGTH: Final = 120


def _title(parts: Iterable[str], prefix: str = "") -> str:
    unique = list(dict.fromkeys(part for part in parts if part))
    text = prefix + ", ".join(unique)
    return text if len(text) <= _TITLE_LENGTH else text[: _TITLE_LENGTH - 1] + "…"


@dataclass(frozen=True)
class ReportLine:
    user: str
    env: str
    name: str
    status: str
    order_id: str = ""
    memos: str = ""
    error: str = ""


@dataclass(frozen=True)
class _Traced:
    job: int
    run: int
    user: str
    env: str
    name: str


@dataclass
class Plan:
    jobs: list[Job] = field(default_factory=list)
    traced: list[_Traced] = field(default_factory=list)
    skipped: list[ReportLine] = field(default_factory=list)
    title: str = ""
    """Short description shown in task lists."""

    def add_job(self, job: Job, user: str) -> None:
        """Add a prepared job whose every workflow run is reported."""
        index = len(self.jobs)
        self.jobs.append(job)
        for position, run in enumerate(job.runs):
            env = run.workflow.env or "" if isinstance(run, WorkflowRun) else ""
            self.traced.append(_Traced(index, position, user, env, run.name))

    def add(self, runs: list[WorkflowRun], traced_from: int, user: str, name: str) -> None:
        index = len(self.jobs)
        self.jobs.append(Job(runs=tuple(runs), name=name))
        for position, run in enumerate(runs):
            if position >= traced_from:
                env = run.workflow.env or ""
                self.traced.append(_Traced(index, position, user, env, run.workflow.name))

    def report(self, report: RunReport) -> list[ReportLine]:
        """One line per traced workflow run (v1 CSV report semantics) plus skipped rows."""
        lines: list[ReportLine] = []
        for traced in self.traced:
            result: JobResult = report.jobs[traced.job]
            workflow = result.workflows[traced.run] if traced.run < len(result.workflows) else None
            last = workflow.outputs[-1] if workflow and workflow.outputs else ""
            order_id, _, memos = last.partition(",")
            error = ""
            if workflow is None or workflow.status is not Status.PASSED:
                step = workflow.failed_step if workflow else None
                error = (step.error if step else None) or result.error or _not_run(result)
            lines.append(
                ReportLine(
                    user=traced.user,
                    env=traced.env,
                    name=traced.name,
                    status=workflow.status.value if workflow else Status.SKIPPED.value,
                    order_id=order_id.strip(),
                    memos=memos.strip(),
                    error=error,
                )
            )
        return lines + self.skipped


def _not_run(result: JobResult) -> str:
    """Explain a skipped workflow by the earlier failure in the same session."""
    for workflow in result.workflows:
        step = workflow.failed_step
        if step is not None:
            cause = f"{workflow.name} failed at step {step.index} ({step.action})"
            return f"not run: {cause}: {step.error}"
    return "not run"


def _user_runs(catalog: Catalog, user: str, lut: dict[str, str]) -> WorkflowRun:
    return WorkflowRun(catalog.require(SWAP_USER), {**lut, "usrId": user})


def plan_jobs(request: TaskRequest, catalog: Catalog) -> Plan:
    """``POST /api/job``: run catalog workflows per user, one isolated session each."""
    plan = Plan()
    rows = sorted(
        (row for row in request.data if row.usrId and row.env and row.name),
        key=lambda row: row.usrId or "",
    )
    for user, group in groupby(rows, key=lambda row: row.usrId or ""):
        runs: list[WorkflowRun] = []
        for row in group:
            workflow = catalog.get(row.env or "", row.name or "")
            if workflow is None:
                plan.skipped.append(
                    ReportLine(
                        user, row.env or "", row.name or "", "skipped", error="not in catalog"
                    )
                )
                continue
            if not runs:
                runs.append(_user_runs(catalog, user, row.lut))
            runs.append(WorkflowRun(workflow, {**row.lut, "usrId": user}))
        if runs:
            plan.add(runs, traced_from=1, user=user, name=f"user {user}")
    plan.title = _title(traced.name for traced in plan.traced)
    return plan


def plan_scan(request: TaskRequest, catalog: Catalog) -> Plan:
    """``POST /api/scan``: look orders up by id (no login) or find them per user."""
    missing = [row for row in request.data if not row.orderId and not (row.usrId and row.name)]
    if missing:
        raise ConfigError("rows without an orderId need both usrId and name")
    plan = Plan()
    rows = sorted(request.data, key=lambda row: row.usrId or "N/F")
    for row in (row for row in rows if row.orderId):
        user = row.usrId or "N/A"
        variables = {**row.lut, "usrId": user, "orderId": row.orderId or ""}
        run = WorkflowRun(catalog.require(GET_ORDER_BY_ID), variables)
        plan.add([run], traced_from=0, user=user, name=f"order {row.orderId}")
    finds: list[Row] = [row for row in rows if not row.orderId]
    for user, group in groupby(finds, key=lambda row: row.usrId or ""):
        members = list(group)
        runs = [_user_runs(catalog, user, members[0].lut)]
        runs += [
            WorkflowRun(
                catalog.require(FIND_ORDER), {**row.lut, "usrId": user, "name": row.name or ""}
            )
            for row in members
        ]
        plan.add(runs, traced_from=1, user=user, name=f"user {user}")
    orders = (row.orderId or "" for row in rows if row.orderId)
    users = (f"user {row.usrId}" for row in finds if row.usrId)
    plan.title = _title([*orders, *users], prefix="orders: ")
    return plan


def resolve_run(
    request: RunRequest, catalog: Catalog, *, internal_envs: Iterable[str] = ()
) -> list[Workflow]:
    """The workflows a direct run executes (internal workflows cannot be run directly)."""
    if request.workflow is not None:
        key = request.workflow
        workflow = catalog.get(key.env, key.name)
        if workflow is None or not catalog.is_public(workflow):
            raise ConfigError(f"the catalog has no workflow {key.env!r}/{key.name!r}")
        return [workflow]
    script = request.script
    if script is None or script.format == "python":  # pragma: no cover - callers check
        raise ConfigError("not a workflow run")
    return parse_script(
        script.source,
        format=script.format,
        name=script.name,
        internal_envs=internal_envs,
        source=f"{script.name} (unsaved)",
    )


def plan_direct(workflows: Sequence[Workflow], request: RunRequest) -> Plan:
    """``POST /api/run``: one isolated job per data row (or a single job), running the
    workflows in order."""
    plan = Plan()
    rows = request.rows or [{}]
    for job in Job.matrix(workflows, rows, chain=True, variables=request.variables):
        plan.add_job(job, user=job.label)
    names = _title(f"{wf.env}/{wf.name}" if wf.env else wf.name for wf in workflows)
    plan.title = names + (f" ({len(request.rows)} rows)" if len(request.rows) > 1 else "")
    return plan


# ---------------------------------------------------------------- Python tasks
_MAX_VALUE: Final = 256 * 1024
"""Largest JSON form of one run's return value kept in a task's result."""


@dataclass(frozen=True)
class PythonScript:
    """The Python script a request runs: its text, file name and tasks."""

    source: str
    filename: str
    label: str
    """How the script is named in task titles (its id)."""
    info: ScriptInfo
    stored: str | None = None
    """The catalog or library id, for a saved script."""


@dataclass(frozen=True)
class PythonJob:
    id: str
    name: str
    inputs: dict[str, str]


@dataclass
class PythonPlan:
    """One script host run: a task and one job per data row."""

    script: PythonScript
    task: TaskInfo
    jobs: list[PythonJob]
    title: str

    def infos(self) -> list[JobInfo]:
        return [JobInfo(job.id, job.name, (self.task.name,), None) for job in self.jobs]

    def report(self, report: RunReport) -> list[ReportLine]:
        """One report line per job, for emails (the value goes in the memo column)."""
        lines = []
        for job in report.jobs:
            error = ""
            if job.status is not Status.PASSED:
                step = next((w.failed_step for w in job.workflows if w.failed_step), None)
                error = job.error or (
                    f"{step.action} {step.label or ''}: {step.error}" if step else ""
                )
            memo = "" if job.value is None else json.dumps(job.value, ensure_ascii=False)[:500]
            lines.append(
                ReportLine(job.name, "", self.task.name, job.status.value, "", memo, error)
            )
        return lines


def resolve_python(request: RunRequest, catalog: Catalog) -> PythonScript:
    """The Python script of a request, analysed (never run). Raises ConfigError or
    ParseError."""
    if request.script is not None:
        name = request.script.name
        source = request.script.source
        info = analyze(source, filename=f"{name}.py")
        return PythonScript(source, f"{name}.py", name, info)
    script_id = request.script_id or ""
    script = next((s for s in catalog.visible_scripts() if s.id == script_id), None)
    if script is None or script.format != "python":
        raise ConfigError(f"there is no Python script {script_id!r}")
    if script.error is not None:
        raise ConfigError(f"{script_id} cannot run: {script.error}")
    source = script.read()
    info = analyze(source, filename=script.path.name)  # the file may have changed since
    label = script_id.removeprefix("catalog/").removesuffix(".py")
    return PythonScript(source, script.path.name, label, info, stored=script_id)


def plan_python(script: PythonScript, request: RunRequest) -> PythonPlan:
    """Choose the task and check every row's inputs against its parameters. Raises
    :class:`~nauto.core.errors.ScriptError`."""
    task = script.info.task(request.task, source=script.label)
    rows = request.rows or [{}]
    task.check_inputs(set(request.variables), [set(row) for row in request.rows] or None)
    numbered = len(rows) > 1
    jobs = [
        PythonJob(
            uuid.uuid4().hex,
            f"{task.name}[{number}]" if numbered else task.name,
            {**request.variables, **row},
        )
        for number, row in enumerate(rows, start=1)
    ]
    title = _title([script.label, task.name], prefix="")
    if numbered:
        title += f" ({len(rows)} rows)"
    return PythonPlan(script, task, jobs, title)


def summarise_python(plan: PythonPlan, report: RunReport) -> list[dict[str, Any]]:
    """Result rows for the web UI: one per job, with the task's return value."""
    rows = []
    for line, job in zip(plan.report(report), report.jobs, strict=True):
        value: Any = job.value
        if value is not None:
            text = json.dumps(value, ensure_ascii=False)
            if len(text) > _MAX_VALUE:
                value = {"truncated": True, "size": len(text), "preview": text[:2_000]}
        rows.append(
            {
                "usrId": line.user,
                "env": "",
                "name": line.name,
                "status": line.status,
                "orderId": "",
                "memos": "",
                "error": line.error,
                "value": value,
            }
        )
    return rows
