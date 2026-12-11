"""Turning task requests into parallel nauto jobs.

v1 ran every row of a request sequentially in one shared browser, so one user's session
leaked into the next. v2 gives every user their own isolated job (a ``SWAP USER`` login
followed by that user's workflows, in one browser context) and runs users in parallel.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import groupby

from nauto.errors import ConfigError
from nauto.jobs import Job, WorkflowRun
from nauto.results import JobResult, RunReport, Status
from nauto.server.catalog import FIND_ORDER, GET_ORDER_BY_ID, SWAP_USER, Catalog
from nauto.server.requests import Row, TaskRequest

__all__ = ["Plan", "ReportLine", "plan_jobs", "plan_scan"]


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
    return plan
