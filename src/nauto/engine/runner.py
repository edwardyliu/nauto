"""The runner: schedules jobs onto browser pods and collects results.

Concurrency model
-----------------
One asyncio event loop drives everything. ``concurrency`` worker coroutines pull jobs
from a shared iterator (memory stays flat however many jobs there are), lease capacity
from the :class:`~nauto.engine.pool.BrowserPool`, open an isolated context, run the job's
workflows in order and close the context in a ``finally`` block. Browser work is I/O
bound (IPC with the browser processes), so one Python process drives many contexts;
scale further by running more worker processes or containers.

Failure handling
----------------
* Step failures are recorded by the executor and never escape.
* A job exceeding ``job_timeout`` is cancelled; its running step is marked failed.
* Infrastructure failures (browser launch failure, browser crash, context creation
  failure) are retried up to ``job_retries`` times on a healthy pod.
* A job that fails is started again from scratch up to its own ``retries`` times (a
  Python task's ``@nauto.task(retries=...)``).
* ``fail_fast`` stops *starting* jobs after the first failure; jobs that never started
  are reported as ``skipped``.
* Cancelling the run (Ctrl+C) cancels in-flight jobs; every context and browser is still
  closed on the way out.

Observability
-------------
``on_event`` receives :class:`~nauto.core.events.RunEvent` objects as jobs progress (see
:mod:`nauto.core.events`). With ``live_view_interval`` set, a frame task per job sends JPEG
screenshots of the page as ``frame`` events, plus a final one before the context closes.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Final, Self

from nauto.core.artifacts import ArtifactStore
from nauto.core.config import RunnerConfig
from nauto.core.errors import BrowserCrashedError, BrowserLaunchError, describe_error
from nauto.core.events import EventEmitter, EventHandler, JobEvents
from nauto.core.network import NetworkGuard
from nauto.core.redact import Redactor
from nauto.core.results import JobResult, RunReport, Status, WorkflowResult
from nauto.core.specs import BrowserSpec
from nauto.drivers import get_driver
from nauto.drivers.base import Driver
from nauto.engine.executor import Executor, JobState, WorkflowRecorder
from nauto.engine.jobs import Job, TaskRun
from nauto.engine.pool import BrowserPool, Lease
from nauto.engine.sessions import Browsers, Session
from nauto.engine.tasks import TaskExecutor, TaskRecorder
from nauto.workflows.ir import Workflow

__all__ = ["Runner"]

logger = logging.getLogger("nauto.runner")

_SESSION_CLOSE_TIMEOUT: Final = 10.0
_FRAME_TIMEOUT: Final = 5.0
_TRACE_TIMEOUT: Final = 30.0


@dataclass(eq=False)
class _Fleet:
    """The pods of one browser spec."""

    browsers: Browsers
    pool: BrowserPool[Any]
    started: bool = False


def _now() -> datetime:
    return datetime.now(UTC)


def _as_job(item: Job | Workflow) -> Job:
    return item if isinstance(item, Job) else Job.of(item)


class Runner:
    """Runs jobs in parallel on a pool of browser pods.

    Use as an async context manager so browsers are always cleaned up::

        async with Runner(RunnerConfig(concurrency=8)) as runner:
            report = await runner.run(jobs)
    """

    def __init__(
        self,
        config: RunnerConfig | None = None,
        *,
        driver: Driver | None = None,
        on_event: EventHandler | None = None,
    ) -> None:
        self.config = config or RunnerConfig()
        self._events = EventEmitter(on_event)
        self._driver = driver
        self._drivers: dict[str, Driver] = {}
        self._fleets: dict[BrowserSpec, _Fleet] = {}
        self._fleet_lock = asyncio.Lock()
        self._started_up = False
        self._default = self._new_fleet(self.config.spec)  # validates the configuration now
        guard = NetworkGuard(self.config.network)
        self._executor = Executor(self.config, guard)
        self._tasks = TaskExecutor(self.config, guard)

    def _driver_for(self, spec: BrowserSpec) -> Driver:
        if self._driver is not None:
            return self._driver
        driver = self._drivers.get(spec.driver)
        if driver is None:
            driver = self._drivers[spec.driver] = get_driver(spec.driver)
        return driver

    def _new_fleet(self, spec: BrowserSpec) -> _Fleet:
        browsers = Browsers(self.config, self._driver_for(spec), spec=spec, owns_driver=False)
        fleet = _Fleet(
            browsers,
            BrowserPool(
                browsers.launch,
                pods=self.config.pod_count,
                contexts_per_pod=self.config.contexts_per_pod,
                recycle_after=self.config.recycle_after,
            ),
        )
        self._fleets[spec] = fleet
        return fleet

    async def _fleet(self, spec: BrowserSpec | None) -> _Fleet:
        """The pods for ``spec`` (the runner's browser when ``None``), started on first use."""
        async with self._fleet_lock:
            fleet = self._fleets.get(spec or self.config.spec) or self._new_fleet(
                spec or self.config.spec
            )
            if not fleet.started:
                await fleet.browsers.start()
                fleet.started = True
            return fleet

    # ------------------------------------------------------------ lifecycle
    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    @property
    def pool(self) -> BrowserPool[Any] | None:
        """The pod pool of the runner's own browser while it is started (``stats``)."""
        return self._default.pool if self._started_up else None

    def pools(self) -> dict[str, BrowserPool[Any]]:
        """The pod pool of every browser used so far, by browser name."""
        return {spec.name: fleet.pool for spec, fleet in self._fleets.items() if fleet.started}

    async def start(self) -> None:
        """Start the browser driver. Pods themselves launch lazily, per browser."""
        if self._started_up:
            return
        if self._default.pool.closed:
            self._fleets.clear()
            self._default = self._new_fleet(self.config.spec)
        await self._fleet(None)
        self._started_up = True

    async def close(self) -> None:
        """Close every browser and stop the drivers (idempotent)."""
        if not self._started_up:
            return
        self._started_up = False
        try:
            for fleet in list(self._fleets.values()):
                try:
                    await fleet.pool.close()
                finally:
                    if fleet.started:
                        await fleet.browsers.stop()
        finally:
            drivers = [self._driver] if self._driver is not None else list(self._drivers.values())
            for driver in drivers:
                await driver.stop()

    # ------------------------------------------------------------ running
    async def run(self, jobs: Iterable[Job | Workflow], *, fail_fast: bool = False) -> RunReport:
        """Run ``jobs`` (workflows are wrapped in single-workflow jobs) and wait for all.

        Results are returned in input order. Starts and closes the runner if needed.
        """
        job_list = [_as_job(item) for item in jobs]
        started, clock = _now(), time.perf_counter()
        results: list[JobResult | None] = [None] * len(job_list)
        async with (
            self._started(),
            contextlib.aclosing(self._stream(job_list, fail_fast)) as stream,
        ):
            async for index, result in stream:
                results[index] = result
        return RunReport(
            started_at=started,
            finished_at=_now(),
            duration_ms=round((time.perf_counter() - clock) * 1000, 1),
            jobs=tuple(result for result in results if result is not None),
        )

    async def stream(
        self, jobs: Iterable[Job | Workflow], *, fail_fast: bool = False
    ) -> AsyncIterator[JobResult]:
        """Yield results as jobs finish (completion order). The runner must be started.

        Wrap in :func:`contextlib.aclosing` if you may stop iterating early, so in-flight
        jobs are cancelled and cleaned up promptly.
        """
        if not self._started_up:
            raise RuntimeError("start the runner first (use 'async with Runner(...)')")
        job_list = [_as_job(item) for item in jobs]
        async with contextlib.aclosing(self._stream(job_list, fail_fast)) as stream:
            async for _, result in stream:
                yield result

    @contextlib.asynccontextmanager
    async def _started(self) -> AsyncIterator[None]:
        if self._started_up:
            yield
            return
        await self.start()
        try:
            yield
        finally:
            await self.close()

    async def _stream(
        self, jobs: Sequence[Job], fail_fast: bool
    ) -> AsyncGenerator[tuple[int, JobResult]]:
        if not jobs:
            return
        queue: asyncio.Queue[tuple[int, JobResult]] = asyncio.Queue()
        pending = iter(enumerate(jobs))
        stop = asyncio.Event()

        async def worker() -> None:
            for index, job in pending:  # shared iterator: each job is taken exactly once
                if stop.is_set():
                    result = self._skipped(job, "not started: an earlier job failed (fail-fast)")
                    await self._finished(result)
                else:
                    result = await self.run_job(job)
                    if fail_fast and not result.ok:
                        stop.set()
                queue.put_nowait((index, result))

        workers = {
            asyncio.create_task(worker(), name=f"nauto-worker-{n}")
            for n in range(min(self.config.concurrency, len(jobs)))
        }
        remaining = len(jobs)
        try:
            while remaining:
                getter = asyncio.ensure_future(queue.get())
                done, _ = await asyncio.wait(
                    {getter, *workers}, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done - {getter}:
                    workers.discard(task)
                    error = task.exception()
                    if error is not None:  # a bug in nauto, not a job failure
                        getter.cancel()
                        raise error
                if getter in done:
                    remaining -= 1
                    yield getter.result()
                else:
                    getter.cancel()
        finally:
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    async def run_job(self, job: Job) -> JobResult:
        """Run one job, retrying infrastructure failures (and failures, up to the job's
        ``retries``). Never raises for job failures."""
        if not self._started_up:
            raise RuntimeError("start the runner first (use 'async with Runner(...)')")
        started, clock = _now(), time.perf_counter()
        attempt = crashes = failures = 0
        while True:
            attempt += 1
            try:
                result = await self._attempt(job, attempt, started, clock)
            except (BrowserCrashedError, BrowserLaunchError) as exc:
                if crashes < self.config.job_retries:
                    crashes += 1
                    logger.warning(
                        "job %s: %s; retrying (%d/%d)",
                        job.id,
                        exc,
                        crashes,
                        self.config.job_retries,
                        extra={"nauto": {"job": job.id, "attempt": attempt}},
                    )
                    continue
                result = JobResult(
                    job_id=job.id,
                    name=job.label,
                    browser=(job.browser or self.config.spec).name,
                    status=Status.FAILED,
                    attempts=attempt,
                    started_at=started,
                    finished_at=_now(),
                    duration_ms=round((time.perf_counter() - clock) * 1000, 1),
                    error=str(exc),
                )
            else:
                if result.status is Status.FAILED and failures < job.retries:
                    failures += 1
                    logger.warning(
                        "job %s failed; starting it again (%d/%d): %s",
                        job.label,
                        failures,
                        job.retries,
                        result.error or "a step failed",
                        extra={"nauto": {"job": job.id, "attempt": attempt}},
                    )
                    continue
            await self._finished(result)
            return result

    async def _finished(self, result: JobResult) -> None:
        await self._events.emit(
            "job_finished",
            result.job_id,
            result.name,
            status=result.status.value,
            duration_ms=result.duration_ms,
            attempts=result.attempts,
            error=result.error,
        )

    async def _attempt(self, job: Job, attempt: int, started: datetime, clock: float) -> JobResult:
        fleet = await self._fleet(job.browser)
        browser = fleet.browsers.spec.name
        redact = Redactor(job.secrets.values())
        events = JobEvents(self._events, job.id, job.label)
        timeout = job.timeout if job.timeout is not None else self.config.job_timeout
        async with fleet.pool.lease() as lease:
            session = await self._open_session(fleet, lease, downloads=job.runs_tasks)
            state = JobState(
                redact=redact,
                artifacts=ArtifactStore(self.config.artifacts_dir, job.id),
                events=events,
            )
            job_variables = {**job.variables, **job.secrets}
            recorders: list[WorkflowRecorder | TaskRecorder] = []
            interrupted: str | None = None
            live_view = self._live_view(session, events)
            try:
                await events(
                    "job_started",
                    attempt=attempt,
                    workflows=[run.name for run in job.runs],
                )
                async with asyncio.timeout(timeout):
                    for run in job.runs:
                        if isinstance(run, TaskRun):
                            task_recorder = TaskRecorder(run)
                            recorders.append(task_recorder)
                            await self._tasks.run(run, session, state, task_recorder, job=job)
                            if task_recorder.failed:
                                break
                            continue
                        recorder = WorkflowRecorder(run.workflow)
                        recorders.append(recorder)
                        await self._executor.run_workflow(
                            run,
                            session,
                            state,
                            recorder,
                            job_variables=job_variables,
                            job_id=job.id,
                        )
                        if recorder.failed:
                            break
            except TimeoutError:
                interrupted = f"job timed out after {timeout:g}s"
            finally:
                if live_view is not None:
                    await self._stop_live_view(live_view, session, events)
                failed_so_far = interrupted is not None or any(r.failed for r in recorders)
                await self._save_trace(session, state, keep=failed_so_far)
                await self._close_session(session)
            if not lease.browser.is_connected():
                lease.mark_unhealthy()
                raise BrowserCrashedError("the browser disconnected while the job was running")

        workflows = [recorder.result(interrupted=interrupted) for recorder in recorders]
        workflows += [
            WorkflowResult(
                name=run.name,
                env=run.workflow.env if not isinstance(run, TaskRun) else None,
                status=Status.SKIPPED,
            )
            for run in job.runs[len(recorders) :]
        ]
        tasks = [recorder for recorder in recorders if isinstance(recorder, TaskRecorder)]
        last_task = tasks[-1] if tasks else None
        failed = interrupted is not None or any(w.status is Status.FAILED for w in workflows)
        secret_names = set(job.secrets)
        variables = {
            name: redact(value)
            for name, value in {**job.variables, **state.carried}.items()
            if name not in secret_names
        }
        result = JobResult(
            job_id=job.id,
            name=job.label,
            browser=browser,
            status=Status.FAILED if failed else Status.PASSED,
            attempts=attempt,
            started_at=started,
            finished_at=_now(),
            duration_ms=round((time.perf_counter() - clock) * 1000, 1),
            workflows=tuple(workflows),
            outputs=tuple(state.outputs),
            variables=variables,
            artifacts=tuple(state.saved),
            error=interrupted or (last_task.error if last_task else None),
            value=last_task.value if last_task and not failed else None,
            traceback=last_task.traceback if last_task else None,
        )
        logger.info(
            "job %s %s in %.0f ms",
            job.label,
            result.status.value,
            result.duration_ms,
            extra={"nauto": {"job": job.id, "status": result.status.value, "attempt": attempt}},
        )
        return result

    # ------------------------------------------------------------ live view
    def _live_view(self, session: Session, events: JobEvents) -> asyncio.Task[None] | None:
        interval = self.config.live_view_interval
        if interval is None or not events.enabled:
            return None
        return asyncio.create_task(
            self._frames(session, events, interval), name=f"nauto-frames-{events.job_id}"
        )

    async def _frames(self, session: Session, events: JobEvents, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            await self._send_frame(session, events)

    async def _send_frame(self, session: Session, events: JobEvents) -> None:
        try:
            async with asyncio.timeout(_FRAME_TIMEOUT + 1):
                frame = await session.capture_frame(
                    quality=self.config.live_view_quality, timeout_ms=_FRAME_TIMEOUT * 1000
                )
        except Exception as exc:  # noqa: BLE001 - navigating or closing pages cannot be captured
            logger.debug("live-view frame skipped: %s", describe_error(exc))
            return
        if frame:
            await events("frame", frame=frame)

    async def _stop_live_view(
        self, task: asyncio.Task[None], session: Session, events: JobEvents
    ) -> None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        current = asyncio.current_task()
        if current is None or not current.cancelling():
            await self._send_frame(session, events)  # the page as the job left it

    async def _save_trace(self, session: Session, state: JobState, *, keep: bool) -> None:
        if self.config.trace == "off":
            return
        try:
            async with asyncio.timeout(_TRACE_TIMEOUT):
                data = await session.stop_trace(keep=keep or self.config.trace == "on")
                if data:
                    artifact = await state.artifacts.save(
                        name="trace",
                        kind="trace",
                        data=data,
                        media_type="application/zip",
                        extension="zip",
                    )
                    state.saved.append(artifact)
                    await state.events(
                        "artifact", name=artifact.name, type=artifact.kind, size=artifact.size
                    )
        except Exception as exc:  # noqa: BLE001 - a trace is a debugging aid, never fatal
            logger.warning("could not save the trace: %s", describe_error(exc))

    @staticmethod
    async def _open_session(
        fleet: _Fleet, lease: Lease[Any], *, downloads: bool = False
    ) -> Session:
        try:
            return await fleet.browsers.open_session(lease.browser, downloads=downloads)
        except Exception as exc:
            lease.mark_unhealthy()
            raise BrowserCrashedError(
                f"could not open a browser context: {describe_error(exc)}"
            ) from exc

    @staticmethod
    async def _close_session(session: Session) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(session.close()), _SESSION_CLOSE_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - the browser may already be gone
            logger.debug("closing a browser context failed: %s", describe_error(exc))

    @staticmethod
    def _skipped(job: Job, reason: str) -> JobResult:
        now = _now()
        return JobResult(
            job_id=job.id,
            name=job.label,
            browser=job.browser.name if job.browser else None,
            status=Status.SKIPPED,
            attempts=0,
            started_at=now,
            finished_at=now,
            workflows=tuple(
                WorkflowResult(
                    name=run.name,
                    env=None if isinstance(run, TaskRun) else run.workflow.env,
                    status=Status.SKIPPED,
                )
                for run in job.runs
            ),
            error=reason,
        )
