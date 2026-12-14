from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime

import pytest

import nauto
from nauto import Job, Runner, RunnerConfig, Status
from tests.support import Call, FakeDriver
from tests.support import flow as build_flow


def flow(source: str, name: str = "wf") -> nauto.Workflow:
    return build_flow(source, name)


def config(**overrides: object) -> RunnerConfig:
    defaults: dict[str, object] = {
        "concurrency": 3,
        "contexts_per_pod": 2,
        "screenshot_on_failure": False,
    }
    return RunnerConfig(**{**defaults, **overrides})


async def test_parallel_execution_respects_concurrency() -> None:
    driver = FakeDriver(delay=0.05)
    jobs = [Job.of(flow("reload()\nreload()", f"j{i}")) for i in range(9)]
    async with Runner(config(), driver=driver) as runner:
        report = await runner.run(jobs)
        stats = runner.pool.stats if runner.pool else None
    assert report.ok
    assert [job.name for job in report.jobs] == [f"j{i}" for i in range(9)], "input order"
    assert driver.peak_contexts == 3
    assert driver.open_contexts == 0, "every context closed"
    assert stats is not None
    assert stats.launched == 2, "ceil(3 / 2) pods"
    assert all(browser.closed for browser in driver.browsers)
    assert driver.stopped
    assert report.duration_ms < 9 * 2 * 50, "faster than sequential"


async def test_run_starts_and_closes_automatically() -> None:
    driver = FakeDriver()
    report = await Runner(config(), driver=driver).run([flow("reload()")])
    assert report.ok
    assert driver.started
    assert driver.stopped


async def test_stream_requires_start_and_yields_in_completion_order() -> None:
    driver = FakeDriver()
    runner = Runner(config(concurrency=2), driver=driver)
    with pytest.raises(RuntimeError, match="start the runner"):
        async for _ in runner.stream([flow("reload()")]):
            pass
    slow = flow("sleep(0.1)", "slow")
    fast = flow("reload()", "fast")
    async with runner:
        names = [result.name async for result in runner.stream([slow, fast])]
    assert names == ["fast", "slow"]


async def test_fail_fast_skips_unstarted_jobs() -> None:
    driver = FakeDriver(fail={"click": -1})
    jobs = [Job.of(flow('click("#a")', "bad"))] + [
        Job.of(flow("reload()", f"ok{i}")) for i in range(3)
    ]
    report = await Runner(config(concurrency=1), driver=driver).run(jobs, fail_fast=True)
    assert [job.status for job in report.jobs] == [Status.FAILED] + [Status.SKIPPED] * 3
    assert report.skipped == 3
    assert "fail-fast" in (report.jobs[1].error or "")


async def test_job_timeout_keeps_partial_results() -> None:
    driver = FakeDriver()
    job = Job.of(flow("reload()\nsleep(5)\nreload()"))
    report = await Runner(config(job_timeout=0.2), driver=driver).run([job])
    (result,) = report.jobs
    assert result.status is Status.FAILED
    assert result.error == "job timed out after 0.2s"
    steps = result.workflows[0].steps
    assert [step.status for step in steps] == [Status.PASSED, Status.FAILED, Status.SKIPPED]
    assert steps[1].error == "job timed out after 0.2s"
    assert driver.open_contexts == 0


async def test_browser_crash_is_retried_on_a_new_pod() -> None:
    crashed: list[bool] = []

    def crash_once(call: Call) -> None:
        if not crashed and call.name == "reload":
            crashed.append(True)
            driver.browsers[0].connected = False
            raise nauto.ActionError("Target page, context or browser has been closed")

    driver = FakeDriver(on_call=crash_once)
    report = await Runner(config(job_retries=1), driver=driver).run([flow("reload()")])
    (result,) = report.jobs
    assert result.status is Status.PASSED
    assert result.attempts == 2
    assert len(driver.browsers) == 2


async def test_launch_failures_exhaust_retries() -> None:
    driver = FakeDriver(launch_failures=5)
    report = await Runner(config(job_retries=1), driver=driver).run([flow("reload()")])
    (result,) = report.jobs
    assert result.status is Status.FAILED
    assert result.attempts == 2
    assert "could not launch a browser" in (result.error or "")


async def test_chained_job_shares_variables_and_skips_after_failure() -> None:
    driver = FakeDriver(values={"#token": "t-123"})
    login = flow('goto("https://app/login")\nextract("#token", "token")', "login")
    use = flow('log("token=${token} user=${user}")', "use")
    job = Job.of(login, use, variables={"user": "ann"}, secrets={"password": "pw"})
    report = await Runner(config(), driver=driver).run([job])
    (result,) = report.jobs
    assert result.ok
    assert result.name == "login+use"
    assert result.outputs == ("token=t-123 user=ann",)
    assert result.variables == {"user": "ann", "token": "t-123"}, "secrets never reported"

    driver = FakeDriver(fail={"goto": -1})
    report = await Runner(config(), driver=driver).run([Job.of(login, use)])
    assert [w.status for w in report.jobs[0].workflows] == [Status.FAILED, Status.SKIPPED]


async def test_cancellation_closes_everything() -> None:
    driver = FakeDriver(delay=10)
    async with Runner(config(), driver=driver) as runner:
        task = asyncio.create_task(runner.run([flow("reload()", f"j{i}") for i in range(3)]))
        await asyncio.sleep(0.1)
        assert driver.open_contexts == 3
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert driver.open_contexts == 0
    assert all(browser.closed for browser in driver.browsers)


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


async def test_jobs_run_in_their_own_browser() -> None:
    driver = FakeDriver()
    jobs = Job.across(
        [Job.of(flow("reload()", "a")), Job.of(flow("reload()", "b"))], ["chrome", "firefox"]
    )
    assert [job.label for job in jobs] == ["a@chrome", "a@firefox", "b@chrome", "b@firefox"]
    async with Runner(config(), driver=driver) as runner:
        report = await runner.run([*jobs, Job.of(flow("reload()", "default"))])
        pools = runner.pools()
    assert report.ok
    assert [job.browser for job in report.jobs] == [
        "chrome",
        "firefox",
        "chrome",
        "firefox",
        "chromium",
    ]
    assert set(pools) == {"chromium", "chrome", "firefox"}, "one pool per browser"
    assert {browser.spec.name for browser in driver.browsers} == {"chrome", "firefox", "chromium"}
    assert driver.stopped


def test_one_browser_keeps_job_names() -> None:
    (job,) = Job.across([Job.of(flow("reload()", "a"))], ["webkit"])
    assert (job.label, job.browser and job.browser.name) == ("a", "webkit")
    with pytest.raises(ValueError, match="at least one browser"):
        Job.across([job], [])


def test_nauto_run_takes_browsers(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Job] = []

    async def fake_run(
        self: Runner, jobs: list[Job], *, fail_fast: bool = False
    ) -> nauto.RunReport:
        seen.extend(jobs)
        return nauto.RunReport(started_at=_now(), finished_at=_now(), duration_ms=0, jobs=())

    monkeypatch.setattr(Runner, "run", fake_run)
    nauto.run([flow("reload()", "a")], browsers=["chrome", "msedge"])
    assert [job.label for job in seen] == ["a@chrome", "a@msedge"]


def _now() -> datetime:
    return datetime.now(UTC)
