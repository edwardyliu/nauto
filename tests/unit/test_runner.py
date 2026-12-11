from __future__ import annotations

import asyncio
import contextlib

import pytest

import nauto
from nauto import Job, Runner, RunnerConfig, Status
from nauto.ir import Step
from tests.support import FakeBackend, FakeDriver


def flow(source: str, name: str = "wf") -> nauto.Workflow:
    (workflow,) = nauto.loads(source, format="dsl", name=name)
    return workflow


def config(**overrides: object) -> RunnerConfig:
    defaults: dict[str, object] = {
        "concurrency": 3,
        "contexts_per_pod": 2,
        "screenshot_on_failure": False,
    }
    return RunnerConfig(**{**defaults, **overrides})


async def test_parallel_execution_respects_concurrency() -> None:
    backend = FakeBackend(driver_factory=lambda: FakeDriver(delay=0.05))
    jobs = [Job.of(flow("reload()\nreload()", f"j{i}")) for i in range(9)]
    async with Runner(config(), backend=backend) as runner:
        report = await runner.run(jobs)
        stats = runner.pool.stats if runner.pool else None
    assert report.ok
    assert [job.name for job in report.jobs] == [f"j{i}" for i in range(9)], "input order"
    assert backend.peak_sessions == 3
    assert backend.open_sessions == 0, "every context closed"
    assert stats is not None
    assert stats.launched == 2, "ceil(3 / 2) pods"
    assert all(browser.closed for browser in backend.browsers)
    assert backend.stopped
    assert report.duration_ms < 9 * 2 * 50, "faster than sequential"


async def test_run_starts_and_closes_automatically() -> None:
    backend = FakeBackend()
    report = await Runner(config(), backend=backend).run([flow("reload()")])
    assert report.ok
    assert backend.started
    assert backend.stopped


async def test_stream_requires_start_and_yields_in_completion_order() -> None:
    backend = FakeBackend(driver_factory=FakeDriver)
    runner = Runner(config(concurrency=2), backend=backend)
    with pytest.raises(RuntimeError, match="start the runner"):
        async for _ in runner.stream([flow("reload()")]):
            pass
    slow = flow("sleep(0.1)", "slow")
    fast = flow("reload()", "fast")
    async with runner:
        names = [result.name async for result in runner.stream([slow, fast])]
    assert names == ["fast", "slow"]


async def test_fail_fast_skips_unstarted_jobs() -> None:
    backend = FakeBackend(driver_factory=lambda: FakeDriver(fail={"click": -1}))
    jobs = [Job.of(flow('click("#a")', "bad"))] + [
        Job.of(flow("reload()", f"ok{i}")) for i in range(3)
    ]
    report = await Runner(config(concurrency=1), backend=backend).run(jobs, fail_fast=True)
    assert [job.status for job in report.jobs] == [Status.FAILED] + [Status.SKIPPED] * 3
    assert report.skipped == 3
    assert "fail-fast" in (report.jobs[1].error or "")


async def test_job_timeout_keeps_partial_results() -> None:
    backend = FakeBackend()
    job = Job.of(flow("reload()\nsleep(5)\nreload()"))
    report = await Runner(config(job_timeout=0.2), backend=backend).run([job])
    (result,) = report.jobs
    assert result.status is Status.FAILED
    assert result.error == "job timed out after 0.2s"
    steps = result.workflows[0].steps
    assert [step.status for step in steps] == [Status.PASSED, Status.FAILED, Status.SKIPPED]
    assert steps[1].error == "job timed out after 0.2s"
    assert backend.open_sessions == 0


async def test_browser_crash_is_retried_on_a_new_pod() -> None:
    backend = FakeBackend()
    crashed: list[bool] = []

    def crash_once(step: Step) -> None:
        if not crashed:
            crashed.append(True)
            backend.browsers[0].connected = False
            raise RuntimeError("Target page, context or browser has been closed")

    backend.driver_factory = lambda: FakeDriver(on_run=crash_once)
    report = await Runner(config(job_retries=1), backend=backend).run([flow("reload()")])
    (result,) = report.jobs
    assert result.status is Status.PASSED
    assert result.attempts == 2
    assert len(backend.browsers) == 2


async def test_launch_failures_exhaust_retries() -> None:
    backend = FakeBackend(launch_failures=5)
    report = await Runner(config(job_retries=1), backend=backend).run([flow("reload()")])
    (result,) = report.jobs
    assert result.status is Status.FAILED
    assert result.attempts == 2
    assert "could not launch a browser" in (result.error or "")


async def test_chained_job_shares_variables_and_skips_after_failure() -> None:
    backend = FakeBackend(driver_factory=lambda: FakeDriver(values={"#token": "t-123"}))
    login = flow('goto("https://app/login")\nextract("#token", "token")', "login")
    use = flow('log("token=${token} user=${user}")', "use")
    job = Job.of(login, use, variables={"user": "ann"}, secrets={"password": "pw"})
    report = await Runner(config(), backend=backend).run([job])
    (result,) = report.jobs
    assert result.ok
    assert result.name == "login+use"
    assert result.outputs == ("token=t-123 user=ann",)
    assert result.variables == {"user": "ann", "token": "t-123"}, "secrets never reported"

    backend = FakeBackend(driver_factory=lambda: FakeDriver(fail={"goto": -1}))
    report = await Runner(config(), backend=backend).run([Job.of(login, use)])
    assert [w.status for w in report.jobs[0].workflows] == [Status.FAILED, Status.SKIPPED]


async def test_cancellation_closes_everything() -> None:
    backend = FakeBackend(driver_factory=lambda: FakeDriver(delay=10))
    async with Runner(config(), backend=backend) as runner:
        task = asyncio.create_task(runner.run([flow("reload()", f"j{i}") for i in range(3)]))
        await asyncio.sleep(0.1)
        assert backend.open_sessions == 3
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert backend.open_sessions == 0
    assert all(browser.closed for browser in backend.browsers)


def test_matrix() -> None:
    a, b = flow("reload()", "a"), flow("reload()", "b")
    rows = [{"user": "ann"}, {"user": "bob"}]
    jobs = Job.matrix([a, b], rows, variables={"user": "x", "env": "test"})
    assert [job.label for job in jobs] == ["a[1]", "b[1]", "a[2]", "b[2]"]
    assert jobs[2].variables == {"user": "bob", "env": "test"}
    chained = Job.matrix([a, b], rows, chain=True)
    assert [job.label for job in chained] == ["a+b[1]", "a+b[2]"]
    assert [job.label for job in Job.matrix([a], [{}])] == ["a"]
    with pytest.raises(ValueError, match="invalid variable name"):
        Job.of(a, variables={"bad name": "x"})
    with pytest.raises(ValueError, match="at least one workflow"):
        Job(runs=())


def test_sync_run_refuses_running_loop() -> None:
    async def inner() -> None:
        with pytest.raises(RuntimeError, match="running event loop"):
            nauto.run([flow("reload()")])

    asyncio.run(inner())
