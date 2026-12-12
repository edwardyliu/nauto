"""Python tasks inside the runner, with the in-memory browser backend."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

import nauto
from nauto import Job, Runner, RunnerConfig, RunReport, Status
from nauto.events import RunEvent
from nauto.jobs import TaskRun, WorkflowRun
from tests.support import FakeBackend, FakeDriver, flow


def config(**overrides: Any) -> RunnerConfig:
    defaults: dict[str, Any] = {
        "concurrency": 3,
        "contexts_per_pod": 2,
        "screenshot_on_failure": False,
    }
    return RunnerConfig(**{**defaults, **overrides})


async def run(
    jobs: list[Job],
    *,
    backend: FakeBackend | None = None,
    events: list[RunEvent] | None = None,
    **overrides: Any,
) -> RunReport:
    handler = events.append if events is not None else None
    runner = Runner(config(**overrides), backend=backend or FakeBackend(), on_event=handler)
    return await runner.run(jobs)


@nauto.task
def buy(page: nauto.Page, sku: str, qty: int = 1) -> dict[str, Any]:
    page.goto(f"https://shop.example/{sku}")
    page.click("#buy")
    nauto.log(f"bought {qty} x {sku}")
    return {"sku": sku, "qty": qty, "title": page.title()}


async def test_sync_tasks_run_in_threads_and_return_values() -> None:
    events: list[RunEvent] = []
    jobs = Job.task_matrix(buy, [{"sku": "A1", "qty": "2"}, {"sku": "B2"}])
    report = await run(jobs, events=events)
    assert report.ok
    assert report.values == [
        {"sku": "A1", "qty": 2, "title": "Fake page"},
        {"sku": "B2", "qty": 1, "title": "Fake page"},
    ]
    job = report.jobs[0]
    assert job.name == "buy[1]"
    assert job.outputs == ("bought 2 x A1",)
    (workflow,) = job.workflows
    assert [(step.action, step.label, step.status) for step in workflow.steps] == [
        ("goto", "https://shop.example/A1", Status.PASSED),
        ("click", "#buy", Status.PASSED),
    ]
    kinds = [event.kind for event in events if event.job_id == job.job_id]
    assert kinds[:3] == ["job_started", "workflow_started", "step_started"]
    assert "log" in kinds
    assert kinds[-1] == "job_finished"


async def test_async_tasks_get_the_async_page() -> None:
    @nauto.task
    async def probe(page: nauto.AsyncPage) -> str:
        await page.goto("https://a.example")
        return await page.title()

    report = await run([Job.of_task(probe)])
    assert report.value == "Fake page"


async def test_exceptions_fail_the_job_with_the_scripts_traceback() -> None:
    @nauto.task
    def broken(page: nauto.Page, n: int) -> float:
        page.goto("https://a.example")
        return 1 / n

    events: list[RunEvent] = []
    report = await run([Job.of_task(broken, {"n": "0"})], events=events, screenshot_on_failure=True)
    job = report.jobs[0]
    assert job.status is Status.FAILED
    assert job.error is not None
    assert job.error.startswith("ZeroDivisionError: division by zero (test_task_runner.py:")
    assert job.traceback is not None
    assert "return 1 / n" in job.traceback
    frames = [line for line in job.traceback.splitlines() if line.strip().startswith("File ")]
    assert frames, job.traceback
    assert all("test_task_runner.py" in line for line in frames), "only the script's frames"
    assert [artifact.name for artifact in job.artifacts] == ["001-failure-broken.png"]
    errors = [e for e in events if e.kind == "log" and e.data.get("level") == "error"]
    assert "ZeroDivisionError" in str(errors[0].data["message"])


async def test_failed_actions_mark_their_step() -> None:
    backend = FakeBackend(driver_factory=lambda: FakeDriver(fail={"click": -1}))
    report = await run([Job.of_task(buy, {"sku": "A1"})], backend=backend)
    job = report.jobs[0]
    assert job.status is Status.FAILED
    last = job.workflows[0].steps[-1]
    assert (last.action, last.status) == ("click", Status.FAILED)
    assert job.error is not None
    assert "click #buy: failed on purpose" in job.error


async def test_bad_inputs_fail_before_any_action() -> None:
    report = await run([Job(runs=(TaskRun(buy, {"qty": "2"}),))])
    job = report.jobs[0]
    assert job.status is Status.FAILED
    assert job.error == "buy() needs a value for sku"
    assert job.workflows[0].steps == ()


async def test_retries_start_failed_runs_again() -> None:
    calls: list[int] = []

    @nauto.task(retries=2)
    def flaky(page: nauto.Page) -> int:
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("not yet")
        return len(calls)

    report = await run([Job.of_task(flaky)])
    assert report.ok
    assert report.value == 3
    assert report.jobs[0].attempts == 3


async def test_timeouts_stop_synchronous_tasks_at_their_next_action() -> None:
    stopped = threading.Event()

    @nauto.task(timeout=0.5)
    def slow(page: nauto.Page) -> None:
        try:
            while True:
                page.wait(0.05)
        except nauto.TaskCancelledError:
            stopped.set()
            raise

    started = time.monotonic()
    report = await run([Job.of_task(slow)])
    job = report.jobs[0]
    assert job.status is Status.FAILED
    assert job.error == "job timed out after 0.5s"
    assert time.monotonic() - started < 5
    assert stopped.wait(5), "the task's thread stops at its next page call"


async def test_secrets_are_masked_in_values_logs_and_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SHOP_TOKEN", "s3cr3t-value")

    @nauto.task
    def leaky(page: nauto.Page) -> dict[str, str]:
        token = nauto.secret("SHOP_TOKEN")
        page.goto(f"https://shop.example/?token={token}")
        nauto.log(f"using {token}")
        return {"token": token, token: "as a key"}

    events: list[RunEvent] = []
    report = await run([Job.of_task(leaky)], events=events)
    job = report.jobs[0]
    assert job.value == {"token": "***", "***": "as a key"}
    assert job.outputs == ("using ***",)
    assert job.workflows[0].steps[0].label == "https://shop.example/?token=***"
    assert "s3cr3t-value" not in repr([event.to_dict() for event in events])


async def test_job_secrets_are_read_by_nauto_secret() -> None:
    @nauto.task
    def reads(page: nauto.Page) -> str:
        return nauto.secret("API_KEY")

    report = await run([Job.of_task(reads, secrets={"API_KEY": "k-123"})])
    assert report.value == "***"


async def test_a_workflow_and_a_task_can_share_one_session() -> None:
    job = Job(runs=(WorkflowRun(flow("reload()", "warm-up")), TaskRun(buy, {"sku": "C3"})))
    report = await run([job])
    assert report.ok
    assert [workflow.name for workflow in report.jobs[0].workflows] == ["warm-up", "buy"]
    assert report.jobs[0].value["sku"] == "C3"


async def test_task_sessions_accept_downloads_and_workflows_do_not() -> None:
    backend = FakeBackend()
    await run([Job.of_task(buy, {"sku": "A1"}), Job.of(flow("reload()"))], backend=backend)
    assert sorted(session.downloads for session in backend.sessions) == [False, True]


async def test_sync_wait_until_is_recorded_as_a_step() -> None:
    @nauto.task
    def waits(page: nauto.Page) -> str:
        calls: list[int] = []

        def third_call() -> bool:
            calls.append(1)
            return len(calls) >= 3

        page.wait_until(third_call, interval=0.01, message="three calls")
        try:
            page.wait_until(lambda: False, timeout=0.05, interval=0.01, message="never")
        except nauto.TimeoutError as exc:
            return str(exc)
        return "no timeout"

    report = await run([Job.of_task(waits)])
    assert report.value == "never"
    steps = report.jobs[0].workflows[0].steps
    assert [(step.action, step.label, step.status) for step in steps] == [
        ("wait_until", "three calls", Status.PASSED),
        ("wait_until", "never", Status.FAILED),
    ]
    assert steps[1].error == "never"
