"""Executes workflows step by step through the automation API.

A workflow step is a call to the same :class:`~nauto.api.aio.AsyncPage` method a Python
script would make (``click`` -> ``page.click``), so workflows and scripts share one
implementation of every action and behave identically on every browser driver.
Workflows act on the **first** element a selector matches.

Per step the executor:

1. renders ``${variable}`` templates (single pass, re-validated);
2. runs data steps (``log``, ``set``, ``sleep``) itself and browser steps through the
   API (which checks ``goto`` URLs against the network policy), inside a safety-net
   timeout slightly longer than the step's own timeout;
3. records a :class:`~nauto.core.results.StepResult`. Failures never propagate: a failed
   step either stops the workflow (remaining steps are ``skipped``) or, for ``optional``
   steps, is recorded as ``ignored``. ``retries`` re-attempts failing browser steps with
   a short backoff; template and policy errors are deterministic and never retried;
4. emits ``step_started`` / ``step_finished`` (and ``log`` for log steps) run events.
   Log steps are also written to the ``nauto.script`` logger at their level.

Secrets are redacted from everything recorded. Cancellation (job timeout, Ctrl+C,
fail-fast) is never swallowed; the :class:`WorkflowRecorder` keeps partial results.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from nauto.api.context import RunContext
from nauto.core.artifacts import ArtifactStore
from nauto.core.config import RunnerConfig
from nauto.core.errors import NautoError, PolicyViolationError, TemplateError, describe_error
from nauto.core.events import JobEvents
from nauto.core.network import NetworkGuard
from nauto.core.redact import Redactor
from nauto.core.results import Artifact, Status, StepResult, WorkflowResult
from nauto.engine.jobs import WorkflowRun
from nauto.workflows.ir import (
    AssertCount,
    AssertHidden,
    AssertText,
    AssertTitle,
    AssertUrl,
    AssertValue,
    AssertVisible,
    Back,
    BaseStep,
    Check,
    Clear,
    Click,
    Dispatch,
    DoubleClick,
    Drag,
    DragAndDrop,
    Extract,
    Fill,
    Focus,
    Forward,
    Goto,
    Hover,
    KeyDown,
    KeyUp,
    Log,
    MouseDown,
    MouseMove,
    MouseUp,
    Press,
    Reload,
    Screenshot,
    Scroll,
    SelectOption,
    SetVariable,
    Sleep,
    Snapshot,
    Step,
    TypeText,
    Uncheck,
    WaitFor,
    WaitForLoadState,
    WaitForUrl,
    Workflow,
    action_name,
)
from nauto.workflows.template import render_step

if TYPE_CHECKING:
    from nauto.api.aio import AsyncBrowser, AsyncPage
    from nauto.engine.sessions import Session

__all__ = ["Executor", "JobState", "WorkflowRecorder", "describe_error", "perform_step"]

logger = logging.getLogger("nauto.executor")
script_logger = logging.getLogger("nauto.script")

_GRACE_SECONDS: Final = 5.0
_NAVIGATION_STEPS: Final = (Goto, Reload, Back, Forward, WaitForUrl, WaitForLoadState)
_LOG_LEVELS: Final = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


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
    context: RunContext | None = None
    """The run context workflow steps call the API with (created on first use)."""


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
    code: str | None = None,
    hint: str | None = None,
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
        code=code,
        hint=hint,
        value=value,
    )


class Executor:
    def __init__(self, config: RunnerConfig, guard: NetworkGuard) -> None:
        self._config = config
        self._guard = guard

    def _browser(self, session: Session, state: JobState, workflow: Workflow) -> AsyncBrowser:
        if state.context is None:
            state.context = RunContext(
                config=self._config,
                name=workflow.name,
                artifacts=state.artifacts,
                redact=state.redact,
                events=state.events,
                guard=self._guard,
                strict=False,  # workflows act on the first match, as nauto 1 did
                saved=state.saved,
            )
            state.context.bind(asyncio.get_running_loop())
        state.context.name = workflow.name
        return session.automation(state.context)

    async def run_workflow(
        self,
        run: WorkflowRun,
        session: Session,
        state: JobState,
        recorder: WorkflowRecorder,
        *,
        job_variables: dict[str, str],
        job_id: str,
    ) -> WorkflowResult:
        """Run every step of ``run.workflow``; results go to ``recorder``."""
        workflow = run.workflow
        browser = self._browser(session, state, workflow)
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
            result = await self._run_step(index, step, browser, variables, state, recorder.outputs)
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
                code=result.code,
            )
            if result.status is Status.FAILED and self._config.screenshot_on_failure:
                await self._failure_screenshot(browser, workflow.name, index)
        return recorder.result()

    async def _run_step(
        self,
        index: int,
        step: Step,
        browser: AsyncBrowser,
        variables: dict[str, str],
        state: JobState,
        outputs: list[str],
    ) -> StepResult:
        started = time.perf_counter()
        attempts = 0
        error: str | None = None
        code: str | None = None
        hint: str | None = None
        value: str | None = None
        while True:
            attempts += 1
            try:
                value = await self._execute(step, browser, variables, state, outputs)
                error = code = hint = None
                break
            except (TemplateError, PolicyViolationError) as exc:
                error, code, hint = str(exc), exc.code, exc.hint
                break
            except Exception as exc:
                error = describe_error(exc)
                code, hint = (exc.code, exc.hint) if isinstance(exc, NautoError) else (None, None)
                if not isinstance(exc, AssertionError | TimeoutError | NautoError):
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
            code=code,
            hint=state.redact.optional(hint),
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
        browser: AsyncBrowser,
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

        timeout = self._timeout(rendered)
        with RunContext.unrecorded():
            async with asyncio.timeout(timeout + _GRACE_SECONDS):
                extracted = await perform_step(rendered, browser.page, timeout)
        if isinstance(rendered, Extract):
            value = extracted or ""
            self._store(rendered.into, value, variables, state)
            return value
        return None

    @staticmethod
    def _store(name: str, value: str, variables: dict[str, str], state: JobState) -> None:
        variables[name] = value
        state.carried[name] = value

    async def _failure_screenshot(self, browser: AsyncBrowser, workflow: str, index: int) -> None:
        try:
            with RunContext.unrecorded():
                async with asyncio.timeout(10):
                    await browser.page.screenshot(f"failure-{workflow}-step{index}")
        except Exception as exc:  # noqa: BLE001 - best effort; the page may be gone
            logger.debug("failure screenshot skipped: %s", describe_error(exc))


async def perform_step(step: Step, page: AsyncPage, seconds: float) -> str | None:
    """Perform one rendered browser step with the API (``click`` -> ``page.click``);
    ``extract`` returns its value."""
    t = seconds
    match step:
        # --- navigation
        case Goto():
            await page.goto(step.url, wait_until=step.wait_until, timeout=t)
        case Reload():
            await page.reload(wait_until=step.wait_until, timeout=t)
        case Back():
            await page.back(wait_until=step.wait_until, timeout=t)
        case Forward():
            await page.forward(wait_until=step.wait_until, timeout=t)
        # --- mouse
        case Click() | DoubleClick():
            await _click(step, page, t)
        case Hover():
            position = (step.x, step.y) if step.x is not None and step.y is not None else None
            await page.hover(step.selector, modifiers=step.modifiers, position=position, timeout=t)
        case MouseMove():
            await page.mouse_move(step.x, step.y, steps=step.steps)
        case MouseDown():
            if step.selector:
                await page.hover(step.selector, timeout=t)
            await page.mouse_down(button=step.button)
        case MouseUp():
            if step.selector:
                await page.hover(step.selector, timeout=t)
            await page.mouse_up(button=step.button)
        case Drag():
            await page.drag_by(step.selector, step.dx, step.dy, steps=step.steps, timeout=t)
        case DragAndDrop():
            await page.drag_to(step.source, step.target, steps=step.steps, timeout=t)
        case Scroll():
            if step.selector:
                await page.scroll_into_view(step.selector, timeout=t)
            if step.dx or step.dy:
                await page.scroll_by(step.dx, step.dy)
        # --- keyboard & input
        case TypeText():
            if step.selector:
                await page.type(step.selector, step.text, delay=step.delay, timeout=t)
            else:
                await page.type_text(step.text, delay=step.delay)
        case Fill():
            await page.fill(step.selector, step.value, timeout=t)
        case Clear():
            await page.clear(step.selector, timeout=t)
        case Press():
            if step.selector:
                await page.press(step.selector, step.key, timeout=t)
            else:
                await page.press_key(step.key)
        case KeyDown():
            await page.key_down(step.key)
        case KeyUp():
            await page.key_up(step.key)
        case SelectOption():
            await page.select(
                step.selector, step.value, label=step.text, index=step.index, timeout=t
            )
        case Check():
            await page.check(step.selector, timeout=t)
        case Uncheck():
            await page.uncheck(step.selector, timeout=t)
        case Focus():
            await page.focus(step.selector, timeout=t)
        case Dispatch():
            init = dict(step.init or {})
            detail = init.pop("detail", None)
            await page.dispatch(step.selector, step.event, detail, init=init, timeout=t)
        # --- waits
        case WaitFor():
            await page.wait_for(step.selector, step.state, timeout=t)
        case WaitForUrl():
            await page.wait_for_url(step.url, wait_until=step.wait_until, timeout=t)
        case WaitForLoadState():
            await page.wait_for_load(step.state, timeout=t)
        # --- assertions (auto-retrying until the timeout)
        case AssertVisible():
            await page.assert_visible(step.selector, timeout=t)
        case AssertHidden():
            await page.assert_hidden(step.selector, timeout=t)
        case AssertText():
            await page.assert_text(step.selector, step.text, exact=step.exact, timeout=t)
        case AssertValue():
            await page.assert_value(step.selector, step.value, timeout=t)
        case AssertUrl():
            await page.assert_url(step.url, timeout=t)
        case AssertTitle():
            await page.assert_title(step.title, exact=step.exact, timeout=t)
        case AssertCount():
            await page.assert_count(step.selector, step.count, timeout=t)
        # --- data & artifacts
        case Extract():
            return await _extract(step, page, t)
        case Snapshot():
            await page.save_html(step.name)
        case Screenshot():
            name = step.name or "screenshot"
            if step.selector:
                await page.find(step.selector).screenshot(name, timeout=t)
            else:
                await page.screenshot(name, full_page=step.full_page)
        case _:
            raise TypeError(f"{type(step).__name__} is not a browser step")
    return None


async def _click(step: Click | DoubleClick, page: AsyncPage, seconds: float) -> None:
    position = (step.x, step.y) if step.x is not None and step.y is not None else None
    if step.selector is not None:
        if isinstance(step, DoubleClick):
            await page.double_click(
                step.selector,
                button=step.button,
                modifiers=step.modifiers,
                position=position,
                timeout=seconds,
            )
        else:
            await page.click(
                step.selector,
                button=step.button,
                count=step.click_count,
                modifiers=step.modifiers,
                position=position,
                timeout=seconds,
            )
        return
    if position is None:  # guaranteed by the IR validator
        raise ValueError("click needs a selector or x and y")
    count = 2 if isinstance(step, DoubleClick) else step.click_count
    await page.mouse_click(
        position[0], position[1], button=step.button, count=count, modifiers=step.modifiers
    )


async def _extract(step: Extract, page: AsyncPage, seconds: float) -> str:
    if step.all:
        await page.wait_for(step.selector, "attached", timeout=seconds)
        if step.attribute:
            values = [value or "" for value in await page.attrs(step.selector, step.attribute)]
        else:
            values = await page.texts(step.selector)
        return step.separator.join(values)
    if step.attribute:
        return await page.attr(step.selector, step.attribute, timeout=seconds) or ""
    return await page.text(step.selector, timeout=seconds)
