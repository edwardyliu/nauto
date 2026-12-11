"""Run events: the live feed the service and UI are built on."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

import nauto
from nauto import Job, Runner, RunnerConfig
from nauto.events import EventEmitter, RunEvent
from tests.support import FAKE_JPEG, FakeBackend, FakeDriver


def flow(source: str, name: str = "wf") -> nauto.Workflow:
    (workflow,) = nauto.loads(source, format="dsl", name=name)
    return workflow


def config(**overrides: object) -> RunnerConfig:
    return RunnerConfig(**{"concurrency": 2, "screenshot_on_failure": False, **overrides})


async def collect(
    jobs: list[Job], backend: FakeBackend | None = None, **overrides: object
) -> list[RunEvent]:
    events: list[RunEvent] = []
    async with Runner(
        config(**overrides), backend=backend or FakeBackend(), on_event=events.append
    ) as runner:
        await runner.run(jobs)
    return events


async def test_event_sequence_for_a_job() -> None:
    job = Job.of(
        flow("goto('https://a.example')\nlog('hello ${who}', level='warning')\nsnapshot()"),
        variables={"who": "ada"},
    )
    events = await collect([job])
    assert [event.kind for event in events] == [
        "job_started",
        "workflow_started",
        "step_started",
        "step_finished",
        "step_started",
        "log",
        "step_finished",
        "step_started",
        "artifact",
        "step_finished",
        "job_finished",
    ]
    assert {event.job_id for event in events} == {job.id}
    started, workflow_started = events[0], events[1]
    assert started.data == {"attempt": 1, "workflows": ["wf"]}
    assert workflow_started.data == {"workflow": "wf", "env": None, "steps": 3}
    log = events[5]
    assert log.data == {"workflow": "wf", "step": 1, "level": "warning", "message": "hello ada"}
    finished_step = events[3]
    assert finished_step.data["action"] == "goto"
    assert finished_step.data["status"] == "passed"
    artifact = events[8]
    assert artifact.data == {"name": "001-Page-Title.html", "type": "snapshot", "size": 13}
    assert artifact.to_dict()["kind"] == "artifact"
    assert events[-1].data["status"] == "passed"
    # Every event serialises to JSON.
    for event in events:
        json.dumps(event.to_dict())


async def test_failures_and_secrets_in_events() -> None:
    driver = FakeDriver(fail={"click": -1})
    job = Job.of(
        flow("log('token=${token}')\nclick('#go')\nreload()"),
        secrets={"token": "s3cr3t-value"},
    )
    events = await collect([job], FakeBackend(driver_factory=lambda: driver))
    text = json.dumps([event.to_dict() for event in events])
    assert "s3cr3t-value" not in text
    log = next(event for event in events if event.kind == "log")
    assert log.data["message"] == "token=***"
    failed = [e for e in events if e.kind == "step_finished" and e.data["status"] == "failed"]
    assert [e.data["action"] for e in failed] == ["click"]
    assert failed[0].data["error"] == "click failed on purpose"
    assert events[-1].kind == "job_finished"
    assert events[-1].data["status"] == "failed"
    assert not any(e.kind == "step_started" and e.data["step"] == 2 for e in events)


async def test_fail_fast_skipped_jobs_still_finish() -> None:
    jobs = [Job.of(flow("click('#x')", f"j{i}")) for i in range(4)]
    events: list[RunEvent] = []
    backend = FakeBackend(driver_factory=lambda: FakeDriver(fail={"click": -1}))
    async with Runner(config(concurrency=1), backend=backend, on_event=events.append) as runner:
        await runner.run(jobs, fail_fast=True)
    finished = [e for e in events if e.kind == "job_finished"]
    assert [e.data["status"] for e in finished] == ["failed", "skipped", "skipped", "skipped"]


async def test_async_handlers_and_broken_handlers(caplog: pytest.LogCaptureFixture) -> None:
    seen: list[str] = []

    async def handler(event: RunEvent) -> None:
        await asyncio.sleep(0)
        seen.append(event.kind)
        if event.kind == "step_started":
            raise RuntimeError("handler bug")

    async with Runner(config(), backend=FakeBackend(), on_event=handler) as runner:
        report = await runner.run([flow("reload()")])
    assert report.ok, "a broken handler never breaks the run"
    assert seen[-1] == "job_finished"
    assert "event handler failed on step_started" in caplog.text


async def test_live_view_frames() -> None:
    backend = FakeBackend(driver_factory=lambda: FakeDriver(delay=0.15))
    events = await collect([Job.of(flow("reload()\nreload()"))], backend, live_view_interval=0.2)
    frames = [event for event in events if event.kind == "frame"]
    assert len(frames) >= 2, "periodic frames plus a final one"
    assert all(event.frame == FAKE_JPEG for event in frames)
    assert set(frames[0].to_dict()) == {"kind", "job_id", "job", "ts"}, "no frame bytes"
    kinds = [event.kind for event in events]
    assert kinds.index("frame") > kinds.index("job_started")
    assert kinds[-2:] == ["frame", "job_finished"], "final frame before the context closes"
    assert backend.sessions[0].closed


async def test_live_view_needs_a_handler() -> None:
    backend = FakeBackend()
    async with Runner(config(live_view_interval=0.2), backend=backend) as runner:
        await runner.run([flow("reload()")])
    assert backend.sessions[0].frames == 0


async def test_log_steps_go_to_the_script_logger(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="nauto.script")
    await collect([Job.of(flow("log('quiet', level='debug')\nwarn('loud')"))])
    records = [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "nauto.script"]
    assert records == [("DEBUG", "quiet"), ("WARNING", "loud")]


async def test_emitter_without_handler_is_a_no_op() -> None:
    emitter = EventEmitter()
    assert not emitter.enabled
    await emitter.emit("log", "id", "job", message="x")


def test_sync_run_accepts_handler() -> None:
    events: list[RunEvent] = []
    original = nauto.Runner.__init__

    def patched(self: Runner, config: RunnerConfig | None = None, **kwargs: object) -> None:
        original(self, config, backend=FakeBackend(), on_event=kwargs.get("on_event"))  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(nauto.Runner, "__init__", patched)
        report = nauto.run([flow("reload()")], on_event=events.append)
    assert report.ok
    assert events[-1].kind == "job_finished"
