"""Run events: a live feed of what the runner is doing.

Pass ``on_event`` to :class:`~nauto.engine.runner.Runner` to receive them::

    def show(event: RunEvent) -> None:
        if event.kind == "step_finished":
            print(event.job, event.data["action"], event.data["status"])

    async with Runner(config, on_event=show) as runner:
        await runner.run(jobs)

Handlers may be plain functions or coroutines. A failing handler is logged and never
affects the run. Event kinds and their ``data``:

* ``job_started``: ``attempt``, ``workflows`` (names).
* ``workflow_started``: ``workflow``, ``env``, ``steps`` (count).
* ``step_started``: ``workflow``, ``step`` (index), ``action``, ``label``.
* ``step_finished``: as ``step_started`` plus ``status``, ``duration_ms``, ``attempts``
  and ``error``.
* ``log``: ``workflow``, ``step``, ``level``, ``message`` (from ``log`` steps).
* ``artifact``: ``name``, ``type`` (snapshot or screenshot), ``size``.
* ``job_finished``: ``status``, ``duration_ms``, ``attempts``, ``error``.
* ``frame``: no data; :attr:`RunEvent.frame` holds a JPEG of the page. Sent every
  ``RunnerConfig.live_view_interval`` seconds while a job runs, plus one when it ends.

All values are JSON-serialisable (see :meth:`RunEvent.to_dict`); secrets are redacted
before events are emitted.
"""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

__all__ = ["EventEmitter", "EventHandler", "EventKind", "JobEvents", "RunEvent"]

logger = logging.getLogger("nauto.core.events")

EventKind = Literal[
    "job_started",
    "workflow_started",
    "step_started",
    "step_finished",
    "log",
    "artifact",
    "job_finished",
    "frame",
]


@dataclass(frozen=True, slots=True)
class RunEvent:
    """Something that happened in a job."""

    kind: EventKind
    job_id: str
    job: str
    """Job label (its name, or the workflow names joined by ``+``)."""
    data: Mapping[str, object] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    """Unix time in seconds."""
    frame: bytes | None = field(default=None, repr=False)
    """JPEG screenshot for ``frame`` events."""

    def to_dict(self) -> dict[str, object]:
        """JSON-serialisable form (without frame bytes); ``data`` never overrides the
        identifying keys."""
        return {
            **self.data,
            "kind": self.kind,
            "job_id": self.job_id,
            "job": self.job,
            "ts": round(self.ts, 3),
        }


EventHandler = Callable[[RunEvent], Awaitable[None] | None]


class EventEmitter:
    """Delivers events to an optional handler, isolating the run from handler errors."""

    __slots__ = ("_handler",)

    def __init__(self, handler: EventHandler | None = None) -> None:
        self._handler = handler

    @property
    def enabled(self) -> bool:
        return self._handler is not None

    async def emit(
        self,
        kind: EventKind,
        job_id: str,
        job: str,
        /,
        *,
        frame: bytes | None = None,
        **data: object,
    ) -> None:
        if self._handler is None:
            return
        event = RunEvent(kind=kind, job_id=job_id, job=job, data=data, frame=frame)
        try:
            result = self._handler(event)
            if inspect.isawaitable(result):
                await result
        except Exception:  # a broken handler must never break a run
            logger.exception("event handler failed on %s", kind)


class JobEvents:
    """An :class:`EventEmitter` bound to one job."""

    __slots__ = ("_emitter", "job", "job_id")

    def __init__(self, emitter: EventEmitter, job_id: str, job: str) -> None:
        self._emitter = emitter
        self.job_id = job_id
        self.job = job

    @classmethod
    def disabled(cls) -> JobEvents:
        return cls(EventEmitter(), "", "")

    @property
    def enabled(self) -> bool:
        return self._emitter.enabled

    async def __call__(
        self, kind: EventKind, /, *, frame: bytes | None = None, **data: object
    ) -> None:
        await self._emitter.emit(kind, self.job_id, self.job, frame=frame, **data)
