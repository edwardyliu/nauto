from __future__ import annotations

import pytest

import nauto
from nauto.config import RunnerConfig
from nauto.engine import executor as executor_module
from nauto.engine.artifacts import ArtifactStore
from nauto.engine.executor import Executor, JobState, WorkflowRecorder, describe_error
from nauto.engine.network import NetworkGuard
from nauto.engine.redact import Redactor
from nauto.jobs import WorkflowRun
from nauto.results import Status, WorkflowResult
from tests.support import FakeDriver
from tests.support import flow as build_flow


def workflow(source: str) -> nauto.Workflow:
    return build_flow(source, "wf")


async def execute(
    source: str,
    driver: FakeDriver | None = None,
    *,
    variables: dict[str, str] | None = None,
    secrets: tuple[str, ...] = (),
    config: RunnerConfig | None = None,
) -> tuple[WorkflowResult, JobState, FakeDriver]:
    config = config or RunnerConfig(screenshot_on_failure=False)
    driver = driver or FakeDriver()
    state = JobState(redact=Redactor(secrets), artifacts=ArtifactStore(None, "job"))
    flow = workflow(source)
    result = await Executor(config, NetworkGuard(config.network)).run_workflow(
        WorkflowRun(flow),
        driver,
        state,
        WorkflowRecorder(flow),
        job_variables=variables or {},
        job_id="job",
    )
    return result, state, driver


async def test_runs_steps_in_order_with_templates_and_runtime_variables() -> None:
    driver = FakeDriver(values={"#greeting": "Hello Ada"})
    result, state, _ = await execute(
        'workflow("wf", variables={"base": "https://default"})\n'
        'goto("${base}/form")\n'
        'extract("#greeting", "greeting")\n'
        'set("shout", "${greeting}!")\n'
        'log("${shout}", into="logged")\n'
        "sleep(0)\n",
        driver,
        variables={"base": "https://override"},
    )
    assert result.status is Status.PASSED
    assert [step.status for step in result.steps] == [Status.PASSED] * 5
    assert driver.actions == ["goto", "extract"]  # log/set/sleep never reach the browser
    assert driver.calls[0].url == "https://override/form"  # type: ignore[union-attr]
    assert state.outputs == ["Hello Ada!"]
    assert state.carried == {"greeting": "Hello Ada", "shout": "Hello Ada!", "logged": "Hello Ada!"}
    assert result.steps[1].value == "Hello Ada"


async def test_failure_stops_the_workflow_and_captures_a_screenshot() -> None:
    driver = FakeDriver(fail={"click": -1})
    config = RunnerConfig(screenshot_on_failure=True)
    result, state, _ = await execute(
        'reload()\nclick("#a")\nreload()\nlog("never")', driver, config=config
    )
    assert result.status is Status.FAILED
    assert [step.status for step in result.steps] == [
        Status.PASSED,
        Status.FAILED,
        Status.SKIPPED,
        Status.SKIPPED,
    ]
    assert result.failed_step is not None
    assert result.failed_step.error == "click failed on purpose"
    assert [a.name for a in state.saved] == ["001-failure-wf-step1.png"]
    assert state.outputs == []


async def test_optional_steps_are_ignored() -> None:
    result, _, driver = await execute(
        'click("#cookie-banner", optional=True)\nreload()', FakeDriver(fail={"click": -1})
    )
    assert result.status is Status.PASSED
    assert result.steps[0].status is Status.IGNORED
    assert result.steps[0].error == "click failed on purpose"
    assert driver.actions == ["click", "reload"]


async def test_retries() -> None:
    result, _, _ = await execute('click("#a", retries=2)', FakeDriver(fail={"click": 2}))
    assert result.steps[0].status is Status.PASSED
    assert result.steps[0].attempts == 3
    result, _, _ = await execute('click("#a", retries=1)', FakeDriver(fail={"click": 2}))
    assert result.steps[0].status is Status.FAILED
    assert result.steps[0].attempts == 2


async def test_template_and_policy_errors_are_not_retried() -> None:
    result, _, driver = await execute('click("${missing}", retries=3)')
    assert result.steps[0].status is Status.FAILED
    assert result.steps[0].attempts == 1
    assert "undefined variable 'missing'" in (result.steps[0].error or "")
    assert driver.calls == []
    result, _, driver = await execute('goto("file:///etc/passwd", retries=3)')
    assert "scheme 'file' is not allowed" in (result.steps[0].error or "")
    assert driver.calls == []


async def test_secrets_are_redacted_everywhere() -> None:
    driver = FakeDriver(values={"#echo": "your password is hunter2"}, fail={"fill": -1})
    result, state, _ = await execute(
        'extract("#echo", "echo")\n'
        'log("typed ${password}")\n'
        'fill("#p", "${password}", optional=True)',
        driver,
        variables={"password": "hunter2"},
        secrets=("hunter2",),
    )
    assert state.outputs == ["typed ***"]
    assert result.steps[0].value == "your password is ***"
    assert result.steps[1].value == "typed ***"
    assert "hunter2" not in result.model_dump_json()
    assert driver.calls[-1].value == "hunter2"  # type: ignore[union-attr]  # the page still gets it


async def test_safety_net_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executor_module, "_GRACE_SECONDS", 0.01)
    result, _, _ = await execute('click("#a", timeout=0.05)', FakeDriver(delay=1))
    assert result.steps[0].status is Status.FAILED
    assert result.steps[0].error == "timed out"


async def test_snapshot_and_screenshot_artifacts() -> None:
    result, state, _ = await execute('snapshot()\nscreenshot("final")\nsnapshot("named")')
    assert result.status is Status.PASSED
    assert [a.name for a in state.saved] == [
        "001-Page-Title.html",
        "002-final.png",
        "003-named.html",
    ]
    assert [a.media_type for a in state.saved] == ["text/html", "image/png", "text/html"]


def test_describe_error() -> None:
    message = "Locator.click: Timeout 1000ms exceeded.\nCall log:\n  - waiting for locator('#a')"
    assert describe_error(RuntimeError(message)) == "Locator.click: Timeout 1000ms exceeded."
    assert describe_error(AssertionError("expected\nActual: x")).startswith("assertion failed:")
    assert describe_error(TimeoutError()) == "timed out"
    assert describe_error(ValueError()) == "ValueError"
    assert len(describe_error(RuntimeError("x" * 5_000))) == 600
