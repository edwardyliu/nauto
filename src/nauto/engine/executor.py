"""Executes workflows step by step on a :class:`~nauto.engine.backend.PageDriver`.

Per step the executor:

1. renders ``${variable}`` templates (single pass, re-validated);
2. checks ``goto`` URLs against the network policy;
3. runs data steps (``log``, ``set``, ``sleep``) itself and browser steps on the driver,
   inside a safety-net timeout slightly longer than the step's own timeout;
4. records a :class:`~nauto.results.StepResult`. Failures never propagate: a failed step
   either stops the workflow (remaining steps are ``skipped``) or, for ``optional`` steps,
   is recorded as ``ignored``. ``retries`` re-attempts failing browser steps with a short
   backoff; template and policy errors are deterministic and never retried;
5. emits ``step_started`` / ``step_finished`` (and ``log`` for log steps) run events.
   Log steps are also written to the ``nauto.script`` logger at their level.

Secrets are redacted from everything recorded. Cancellation (job timeout, Ctrl+C,
fail-fast) is never swallowed; the :class:`WorkflowRecorder` keeps partial results.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Final

from nauto.config import RunnerConfig
from nauto.engine.artifacts import ArtifactStore
from nauto.engine.backend import DriverOutput, PageDriver
from nauto.engine.network import NetworkGuard
from nauto.engine.redact import Redactor
from nauto.errors import PolicyViolationError, TemplateError
from nauto.events import JobEvents
from nauto.ir import (
    Back,
    BaseStep,
    Extract,
    Forward,
    Goto,
    Log,
    Reload,
    Screenshot,
    SetVariable,
    Sleep,
    Snapshot,
    Step,
    WaitForLoadState,
    WaitForUrl,
    Workflow,
    action_name,
)
from nauto.jobs import WorkflowRun
from nauto.results import Artifact, Status, StepResult, WorkflowResult
from nauto.template import render_step

__all__ = ["Executor", "JobState", "WorkflowRecorder", "describe_error"]

logger = logging.getLogger("nauto.executor")
script_logger = logging.getLogger("nauto.script")

_GRACE_SECONDS: Final = 5.0
_NAVIGATION_STEPS: Final = (Goto, Reload, Back, Forward, WaitForUrl, WaitForLoadState)
_MAX_ERROR_LENGTH: Final = 600
_LOG_LEVELS: Final = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def describe_error(exc: BaseException) -> str:
    """One-line, bounded description of a step failure (Playwright call logs dropped)."""
    message = str(exc).strip()
    head = message.split("\nCall log:", 1)[0]
    lines = [line.strip() for line in head.splitlines() if line.strip()]
    text = " | ".join(lines)
    if isinstance(exc, AssertionError):
        text = f"assertion failed: {text or 'condition not met'}"
    elif isinstance(exc, TimeoutError) and not text:
        text = "timed out"
    elif not text:
        text = type(exc).__name__
    return text[:_MAX_ERROR_LENGTH]


@dataclass
class JobState:
    """Mutable state shared by the workflows of one job."""

    redact: Redactor
    artifacts: ArtifactStore
    carried: dict[str, str] = field(default_factory=dict)
    """Variables written at runtime; visible to later workflows of the job."""
    outputs: list[str] = field(default_factory=list)
    saved: list[Artifact] = field(default_factory=list)
    events: JobEvents = field(default_factory=JobEvents.disabled)


@dataclass
class WorkflowRecorder:
    """Accumulates step results so they survive cancellation of the workflow."""

    workflow: Workflow
    started: float = field(default_factory=time.perf_counter)
    steps: list[StepResult] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    running: int | None = None

    @property
    def failed(self) -> bool:
        return any(step.status is Status.FAILED for step in self.steps)

    def result(self, *, interrupted: str | None = None) -> WorkflowResult:
        """Finalise; with ``interrupted`` the running step fails and the rest are skipped."""
        steps = list(self.steps)
        done = {step.index for step in steps}
        for index, step in enumerate(self.workflow.steps):
            if index in done:
                continue
            if interrupted is not None and index == self.running:
                steps.append(_result(index, step, Status.FAILED, error=interrupted))
            else:
                steps.append(_result(index, step, Status.SKIPPED))
        status = Status.PASSED
        if interrupted is not None or any(step.status is Status.FAILED for step in steps):
            status = Status.FAILED
        return WorkflowResult(
            name=self.workflow.name,
            env=self.workflow.env,
            status=status,
            duration_ms=round((time.perf_counter() - self.started) * 1000, 1),
            steps=tuple(sorted(steps, key=lambda step: step.index)),
            outputs=tuple(self.outputs),
        )


def _result(
    index: int,
    step: BaseStep,
    status: Status,
    *,
    attempts: int = 0,
    duration_ms: float = 0.0,
    error: str | None = None,
    value: str | None = None,
) -> StepResult:
    return StepResult(
        index=index,
        action=str(type(step).model_fields["action"].default),
        label=step.label,
        status=status,
        attempts=attempts,
        duration_ms=duration_ms,
        error=error,
        value=value,
    )


class Executor:
    def __init__(self, config: RunnerConfig, guard: NetworkGuard) -> None:
        self._config = config
        self._guard = guard

    async def run_workflow(
        self,
        run: WorkflowRun,
        driver: PageDriver,
        state: JobState,
        recorder: WorkflowRecorder,
        *,
        job_variables: dict[str, str],
        job_id: str,
    ) -> WorkflowResult:
        """Run every step of ``run.workflow``; results go to ``recorder``."""
        workflow = run.workflow
        variables = {**workflow.variables, **job_variables, **state.carried, **run.variables}
        context = {"job": job_id, "workflow": workflow.name}
        events = state.events
        await events(
            "workflow_started", workflow=workflow.name, env=workflow.env, steps=len(workflow.steps)
        )
        for index, step in enumerate(workflow.steps):
            if recorder.failed:
                break
            recorder.running = index
            await events(
                "step_started",
                workflow=workflow.name,
                step=index,
                action=action_name(type(step)),
                label=step.label,
            )
            result = await self._run_step(index, step, driver, variables, state, recorder.outputs)
            recorder.steps.append(result)
            recorder.running = None
            if isinstance(step, Log) and result.status is Status.PASSED:
                message = result.value or ""
                script_logger.log(
                    _LOG_LEVELS[step.level],
                    "%s",
                    message,
                    extra={"nauto": {**context, "step": index}},
                )
                await events(
                    "log", workflow=workflow.name, step=index, level=step.level, message=message
                )
            logger.info(
                "step %d %s %s",
                index,
                result.action,
                result.status.value,
                extra={
                    "nauto": {
                        **context,
                        "step": index,
                        "action": result.action,
                        "status": result.status.value,
                        "duration_ms": result.duration_ms,
                        **({"error": result.error} if result.error else {}),
                    }
                },
            )
            await events(
                "step_finished",
                workflow=workflow.name,
                step=index,
                action=result.action,
                label=result.label,
                status=result.status.value,
                duration_ms=result.duration_ms,
                attempts=result.attempts,
                error=result.error,
            )
            if result.status is Status.FAILED and self._config.screenshot_on_failure:
                await self._failure_screenshot(driver, state, workflow.name, index)
        return recorder.result()

    async def _run_step(
        self,
        index: int,
        step: Step,
        driver: PageDriver,
        variables: dict[str, str],
        state: JobState,
        outputs: list[str],
    ) -> StepResult:
        started = time.perf_counter()
        attempts = 0
        error: str | None = None
        value: str | None = None
        while True:
            attempts += 1
            try:
                value = await self._execute(step, driver, variables, state, outputs)
                error = None
                break
            except (TemplateError, PolicyViolationError) as exc:
                error = str(exc)
                break
            except Exception as exc:
                error = describe_error(exc)
                if not isinstance(exc, AssertionError | TimeoutError) and not _is_driver_error(exc):
                    logger.exception("unexpected error in step %d (%s)", index, type(step).__name__)
                if attempts <= step.retries:
                    await asyncio.sleep(min(0.25 * attempts, 2.0))
                    continue
                break
        status = Status.PASSED
        if error is not None:
            status = Status.IGNORED if step.optional else Status.FAILED
        return _result(
            index,
            step,
            status,
            attempts=attempts,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            error=state.redact.optional(error),
            value=state.redact.optional(value),
        )

    def _timeout(self, step: Step) -> float:
        if step.timeout is not None:
            return step.timeout
        if isinstance(step, _NAVIGATION_STEPS):
            return self._config.navigation_timeout
        return self._config.step_timeout

    async def _execute(
        self,
        step: Step,
        driver: PageDriver,
        variables: dict[str, str],
        state: JobState,
        outputs: list[str],
    ) -> str | None:
        rendered = render_step(step, variables)
        if isinstance(rendered, Log):
            message = state.redact(rendered.message)
            state.outputs.append(message)
            outputs.append(message)
            if rendered.into:
                self._store(rendered.into, rendered.message, variables, state)
            return rendered.message
        if isinstance(rendered, SetVariable):
            self._store(rendered.name, rendered.value, variables, state)
            return None
        if isinstance(rendered, Sleep):
            await asyncio.sleep(rendered.seconds)
            return None
        if isinstance(rendered, Goto):
            await self._guard.check(rendered.url, navigation=True)

        timeout = self._timeout(rendered)
        async with asyncio.timeout(timeout + _GRACE_SECONDS):
            output = await driver.run(rendered, timeout_ms=timeout * 1000)

        if isinstance(rendered, Extract):
            extracted = output.value if output and output.value is not None else ""
            self._store(rendered.into, extracted, variables, state)
            return extracted
        if isinstance(rendered, Snapshot | Screenshot):
            await self._save(rendered, output, state)
        return None

    @staticmethod
    def _store(name: str, value: str, variables: dict[str, str], state: JobState) -> None:
        variables[name] = value
        state.carried[name] = value

    async def _save(
        self, step: Snapshot | Screenshot, output: DriverOutput | None, state: JobState
    ) -> None:
        if output is None or output.data is None:
            raise RuntimeError("the driver returned no data")
        if isinstance(step, Snapshot):
            artifact = await state.artifacts.save(
                name=step.name or output.name_hint or "snapshot",
                kind="snapshot",
                data=output.data,
                media_type="text/html",
                extension="html",
            )
        else:
            artifact = await state.artifacts.save(
                name=step.name or "screenshot",
                kind="screenshot",
                data=output.data,
                media_type="image/png",
                extension="png",
            )
        state.saved.append(artifact)
        await state.events("artifact", name=artifact.name, type=artifact.kind, size=artifact.size)

    async def _failure_screenshot(
        self, driver: PageDriver, state: JobState, workflow: str, index: int
    ) -> None:
        step = Screenshot(name=f"failure-{workflow}-step{index}")
        try:
            async with asyncio.timeout(10):
                output = await driver.run(step, timeout_ms=5_000)
            await self._save(step, output, state)
        except Exception as exc:  # noqa: BLE001 - best effort; the page may be gone
            logger.debug("failure screenshot skipped: %s", describe_error(exc))


def _is_driver_error(exc: Exception) -> bool:
    """True for errors raised by the browser layer (as opposed to bugs in nauto)."""
    module = type(exc).__module__
    return module.startswith("playwright") or module.startswith("nauto")
