"""Isolation between jobs, session sharing within a job, throughput and crash recovery."""

from __future__ import annotations

import time
from typing import Any

import pytest

import nauto
from nauto import Job, Runner, Status
from nauto.drivers.playwright import PlaywrightPage
from tests.integration.conftest import failures, integration_config
from tests.support import flow

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]


SET_COOKIE = flow(
    'goto("${base}/set-cookie?value=${token}")\nassert_text("#set", "${token}")', "set"
)
SHOW_COOKIE = flow(
    'goto("${base}/show-cookie")\nassert_text("#cookie", "${expected}", exact=True)', "show"
)


async def test_jobs_are_isolated_but_workflows_in_a_job_share_a_session(
    runner: Runner, site: str
) -> None:
    jobs = [
        # Same job: the second workflow sees the cookie set by the first.
        Job.of(
            SET_COOKIE,
            SHOW_COOKIE,
            variables={"base": site, "token": "alpha", "expected": "token=alpha"},
        ),
        Job.of(
            SET_COOKIE,
            SHOW_COOKIE,
            variables={"base": site, "token": "beta", "expected": "token=beta"},
        ),
        # Separate jobs running at the same time see no cookies at all.
        Job.of(SHOW_COOKIE, variables={"base": site, "expected": "none"}),
        Job.of(SHOW_COOKIE, variables={"base": site, "expected": "none"}),
    ]
    report = await runner.run(jobs)
    assert report.ok, [failures(job) for job in report.jobs]


async def test_parallel_jobs_beat_sequential_time(runner: Runner, site: str) -> None:
    waiting = flow('goto("${base}/slow?ms=600")\nassert_text("body", "slept")', "slow")
    jobs = [Job.of(waiting, variables={"base": site}, name=f"slow-{n}") for n in range(8)]
    started = time.perf_counter()
    report = await runner.run(jobs)  # concurrency 4
    elapsed = time.perf_counter() - started
    assert report.ok, [failures(job) for job in report.jobs]
    sequential = 8 * 0.6
    assert elapsed < sequential * 0.75, f"{elapsed:.2f}s is not parallel enough"


async def test_browser_crash_is_recovered(site: str, monkeypatch: pytest.MonkeyPatch) -> None:
    original = PlaywrightPage.reload
    crashed: list[bool] = []

    async def reload(self: PlaywrightPage, **options: Any) -> None:
        if not crashed:  # the first reload closes the whole browser under the job
            crashed.append(True)
            browser = self.native.context.browser
            assert browser is not None
            await browser.close()
        await original(self, **options)

    monkeypatch.setattr(PlaywrightPage, "reload", reload)
    config = integration_config(job_retries=1, concurrency=2)
    crash = flow('goto("${base}/index.html")\nreload()\nassert_title("nauto demo")', "crash")
    async with nauto.Runner(config) as runner:
        report = await runner.run([Job.of(crash, variables={"base": site})])
        stats = runner.pool.stats if runner.pool else None
    (result,) = report.jobs
    assert result.status is Status.PASSED, failures(result)
    assert result.attempts == 2
    assert stats is not None
    assert stats.crashed == 1
    assert stats.launched == 2
