"""Live view in a real browser: frames are JPEGs and watching never changes the page."""

from __future__ import annotations

import pytest

import nauto
from nauto import Job, RunEvent, Runner
from tests.integration.conftest import failures, integration_config

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]


async def test_frames_are_jpegs_and_do_not_touch_the_dom(runner: Runner, site: str) -> None:
    # `runner` proves a browser is available (and skips otherwise).
    source = """
goto("${base}/observe")
sleep(1.5)
assert_title("mutations: 0")
"""
    (workflow,) = nauto.loads(source, format="dsl", name="live")
    events: list[RunEvent] = []
    config = integration_config(live_view_interval=0.25, live_view_quality=40)
    async with Runner(config, on_event=events.append) as live:
        report = await live.run([Job.of(workflow, variables={"base": site})])
    result = report.jobs[0]
    # assert_title proves capturing frames never mutated the page.
    assert result.ok, failures(result)
    frames = [event.frame for event in events if event.kind == "frame"]
    assert len(frames) >= 3
    assert all(frame and frame[:3] == b"\xff\xd8\xff" for frame in frames), "JPEG data"
