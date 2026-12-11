"""Integration tests drive a real browser against the local demo site.

Browser selection: ``NAUTO_TEST_BROWSER`` (chromium/firefox/webkit, default chromium) and
``NAUTO_TEST_CHANNEL`` (e.g. ``chrome`` to use an installed Google Chrome instead of
Playwright's bundled build). Other ``NAUTO_*`` runner settings apply as usual. Tests are
skipped when no browser can be launched, unless ``NAUTO_REQUIRE_BROWSER=1`` (CI).
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio

import nauto
from nauto import Job, JobResult, Runner, RunnerConfig

BROWSER: Any = os.environ.get("NAUTO_TEST_BROWSER", "chromium")
CHANNEL = os.environ.get("NAUTO_TEST_CHANNEL") or None


def integration_config(**overrides: Any) -> RunnerConfig:
    settings: dict[str, Any] = {
        "browser": BROWSER,
        "channel": CHANNEL,
        "concurrency": 4,
        "screenshot_on_failure": False,
        "step_timeout": 5,
        "job_retries": 0,
    }
    settings.update(overrides)
    return RunnerConfig.from_env(**settings)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def runner() -> AsyncIterator[Runner]:
    runner = Runner(integration_config())
    await runner.start()
    try:
        probe = await runner.run([nauto.loads('goto("about:blank")', format="dsl")[0]])
        if not probe.ok:
            reason = f"no browser available: {probe.jobs[0].error}"
            if os.environ.get("NAUTO_REQUIRE_BROWSER") == "1":
                pytest.fail(reason)
            pytest.skip(reason)
        yield runner
    finally:
        await runner.close()


async def run_script(runner: Runner, site: str, source: str, **variables: str) -> JobResult:
    """Compile a DSL script and run it as one job with ``base`` set to the demo site."""
    workflows = nauto.loads(source, format="dsl", name="test")
    report = await runner.run([Job.of(*workflows, variables={"base": site, **variables})])
    return report.jobs[0]


def failures(result: JobResult) -> list[str]:
    """Human-readable failures, for assertion messages."""
    return [
        f"{step.index} {step.action}: {step.error}"
        for workflow in result.workflows
        for step in workflow.steps
        if step.status.value == "failed"
    ] + ([result.error] if result.error else [])
