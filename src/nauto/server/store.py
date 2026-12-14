"""Task records, live events and frames, kept in Redis for the API and web UI.

The API creates a task record when it queues a task; the worker's :class:`TaskPublisher`
updates it while the task runs. Keys, under ``nauto:<queue>``:

* ``…:tasks``                    sorted set of task ids by creation time (newest kept)
* ``…:task:<id>``                hash: the task record (never the request or its email)
* ``…:task:<id>:jobs``           hash: job id -> JSON job state
* ``…:task:<id>:events``         stream of JSON run events (capped)
* ``…:task:<id>:frame:<job id>`` latest live-view JPEG of a job

Everything expires: records ``task_timeout + result_ttl`` after creation, shortened to
``result_ttl`` when the task ends; frames after ``frame_ttl``.

While a task runs, its publisher refreshes the record's ``heartbeat`` every
:data:`HEARTBEAT_INTERVAL` seconds, even when nothing else happens, so the API can tell a
dead worker (killed container, crashed host) from a slow task: see :func:`is_stale`.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

from redis import Redis
from redis.exceptions import RedisError

from nauto.core.events import RunEvent
from nauto.engine.jobs import Job
from nauto.server.settings import ServerSettings

__all__ = [
    "ACTIVE",
    "HEARTBEAT_INTERVAL",
    "STALE_AFTER",
    "JobInfo",
    "TaskPublisher",
    "TaskStatus",
    "TaskStore",
    "describe_jobs",
    "is_stale",
    "task_log_handler",
    "task_store",
]


@dataclass(frozen=True)
class JobInfo:
    """What the task record shows about a job before it runs."""

    id: str
    name: str
    workflows: tuple[str, ...]
    steps_total: int | None
    """``None`` for Python tasks, whose steps are not known in advance."""


def describe_jobs(jobs: Sequence[Job]) -> list[JobInfo]:
    """Job descriptions for nauto :class:`~nauto.engine.jobs.Job` objects."""
    infos = []
    for job in jobs:
        counts = [run.step_count for run in job.runs]
        total = None if any(count is None for count in counts) else sum(c or 0 for c in counts)
        infos.append(JobInfo(job.id, job.label, tuple(run.name for run in job.runs), total))
    return infos


logger = logging.getLogger("nauto.server.store")

TaskStatus = Literal["queued", "running", "passed", "failed", "error"]
ACTIVE: Final = frozenset({"queued", "running"})

MAX_EVENTS: Final = 5_000
"""Events kept per task (older ones are trimmed)."""
MAX_LISTED: Final = 1_000
"""Tasks kept in the task list."""
HEARTBEAT_INTERVAL: Final = 5.0
"""Seconds between heartbeats of a running task's publisher."""
STALE_AFTER: Final = 60.0
"""Seconds without a heartbeat after which a running task's worker is presumed dead."""
_MIN_TTL: Final = 60
_STREAMED: Final = frozenset(
    {"job_started", "workflow_started", "step_finished", "log", "artifact", "job_finished"}
)
_INTEGERS: Final = ("jobs_total", "jobs_done", "jobs_passed", "jobs_failed")
_FLOATS: Final = ("created", "started", "finished", "heartbeat")


def _decode(raw: Mapping[bytes, bytes]) -> dict[str, Any]:
    record: dict[str, Any] = {key.decode(): value.decode() for key, value in raw.items()}
    for name in _INTEGERS:
        record[name] = int(record.get(name, 0))
    for name in _FLOATS:
        record[name] = float(record[name]) if record.get(name) else None
    record["emailed"] = record.get("emailed") == "1"
    record["result"] = json.loads(record["result"]) if record.get("result") else None
    return record


def _strand(job: dict[str, Any], error: str) -> bool:
    """Close a job that can no longer finish; returns whether it was still active."""
    if job.get("status") not in ACTIVE:
        return False
    job.update(status="error", step=None, finished=time.time(), error=job.get("error") or error)
    return True


def is_stale(record: Mapping[str, Any], now: float | None = None) -> bool:
    """Whether a running task has stopped sending heartbeats (its worker died)."""
    beat = record.get("heartbeat")
    if record.get("status") != "running" or beat is None:
        return False
    return (time.time() if now is None else now) - float(beat) > STALE_AFTER


@dataclass(frozen=True)
class TaskStore:
    """Reads and writes task state (synchronous Redis client)."""

    redis: Redis
    namespace: str = "nauto:nauto"
    ttl: int = 90_000
    """Seconds a record lives while queued or running."""
    result_ttl: int = 86_400
    frame_ttl: int = 3_600

    # ------------------------------------------------------------ keys
    @property
    def index_key(self) -> str:
        return f"{self.namespace}:tasks"

    def task_key(self, task_id: str) -> str:
        return f"{self.namespace}:task:{task_id}"

    def jobs_key(self, task_id: str) -> str:
        return f"{self.task_key(task_id)}:jobs"

    def events_key(self, task_id: str) -> str:
        return f"{self.task_key(task_id)}:events"

    def frame_key(self, task_id: str, job_id: str) -> str:
        return f"{self.task_key(task_id)}:frame:{job_id}"

    # ------------------------------------------------------------ API side
    def create(self, task_id: str, *, kind: str, title: str, jobs: int) -> None:
        """Record a newly queued task."""
        now = time.time()
        key = self.task_key(task_id)
        pipe = self.redis.pipeline()
        pipe.hset(
            key,
            mapping={
                "id": task_id,
                "kind": kind,
                "title": title,
                "status": "queued",
                "created": repr(now),
                "jobs_total": jobs,
            },
        )
        pipe.expire(key, self.ttl)
        pipe.zadd(self.index_key, {task_id: now})
        pipe.zremrangebyrank(self.index_key, 0, -(MAX_LISTED + 1))
        pipe.execute()

    def delete(self, task_id: str) -> None:
        keys = [self.task_key(task_id), self.jobs_key(task_id), self.events_key(task_id)]
        pipe = self.redis.pipeline()
        pipe.delete(*keys)
        pipe.zrem(self.index_key, task_id)
        pipe.execute()

    def get(self, task_id: str) -> dict[str, Any] | None:
        raw = cast(dict[bytes, bytes], self.redis.hgetall(self.task_key(task_id)))
        return _decode(raw) if raw else None

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """Newest tasks first; expired ones are dropped from the index."""
        members = cast(list[bytes], self.redis.zrevrange(self.index_key, 0, limit - 1))
        ids = [value.decode() for value in members]
        if not ids:
            return []
        pipe = self.redis.pipeline(transaction=False)
        for task_id in ids:
            pipe.hgetall(self.task_key(task_id))
        records, expired = [], []
        for task_id, raw in zip(ids, pipe.execute(), strict=True):
            if raw:
                records.append(_decode(raw))
            else:
                expired.append(task_id)
        if expired:
            self.redis.zrem(self.index_key, *expired)
        return records

    def jobs(self, task_id: str) -> list[dict[str, Any]]:
        raw = cast(dict[bytes, bytes], self.redis.hgetall(self.jobs_key(task_id)))
        jobs = [json.loads(value) for value in raw.values()]
        return sorted(jobs, key=lambda job: job.get("order", 0))

    def events(self, task_id: str, after: str = "0", limit: int = 500) -> tuple[list[Any], str]:
        """Events newer than stream id ``after`` and the id to continue from."""
        response = cast(Any, self.redis.xread({self.events_key(task_id): after}, count=limit))
        events: list[Any] = []
        cursor = after
        for _, entries in response or []:
            for entry_id, fields in entries:
                cursor = entry_id.decode()
                event = json.loads(fields[b"e"])
                event["id"] = cursor
                events.append(event)
        return events, cursor

    def frame(self, task_id: str, job_id: str) -> bytes | None:
        data = self.redis.get(self.frame_key(task_id, job_id))
        return data if isinstance(data, bytes) else None

    def close(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        error: str | None = None,
        result: Mapping[str, Any] | None = None,
    ) -> None:
        """Close a task whose worker could not report its end (crash, kill, timeout).

        Jobs still queued or running are closed too, as ``error``: nothing will finish them.
        """
        fields: dict[Any, Any] = {"status": status, "finished": repr(time.time())}
        if error is not None:
            fields["error"] = error
        if result is not None:
            fields["result"] = json.dumps(result)
        stranded: dict[Any, Any] = {}
        raw = cast(dict[bytes, bytes], self.redis.hgetall(self.jobs_key(task_id)))
        for job_id, value in raw.items():
            job = json.loads(value)
            if _strand(job, error or "the task ended before this job finished"):
                stranded[job_id] = json.dumps(job)
        pipe = self.redis.pipeline()
        pipe.hset(self.task_key(task_id), mapping=fields)
        if stranded:
            pipe.hset(self.jobs_key(task_id), mapping=stranded)
        self._expire_all(pipe, task_id, self.result_ttl)
        pipe.execute()

    def _expire_all(self, pipe: Any, task_id: str, ttl: int) -> None:
        seconds = max(ttl, _MIN_TTL)
        for key in (self.task_key(task_id), self.jobs_key(task_id), self.events_key(task_id)):
            pipe.expire(key, seconds)


def task_store(connection: Redis, settings: ServerSettings) -> TaskStore:
    """The task store shared by the API and the workers of one queue."""
    return TaskStore(
        connection,
        namespace=f"nauto:{settings.queue}",
        ttl=settings.task_timeout + settings.result_ttl,
        result_ttl=settings.result_ttl,
        frame_ttl=settings.frame_ttl,
    )


# ---------------------------------------------------------------- worker side
@dataclass
class _Finish:
    fields: dict[Any, Any]


@dataclass
class _Note:
    """A task-level log line (not tied to a job)."""

    level: str
    message: str
    ts: float


_STOP: Final = object()


class TaskPublisher:
    """Streams a running task's progress to Redis from a background thread.

    :meth:`handle` is the runner's ``on_event`` callback. It only enqueues, so a slow or
    unavailable Redis never stalls browser work; Redis errors are logged and dropped.
    Frames are coalesced (the newest frame of a job wins).
    """

    def __init__(self, store: TaskStore, task_id: str) -> None:
        self.store = store
        self.task_id = task_id
        self._queue: queue.SimpleQueue[object] = queue.SimpleQueue()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._thread = threading.Thread(
            target=self._loop, name=f"nauto-publisher-{task_id[:8]}", daemon=True
        )

    # ------------------------------------------------------------ producer API
    def start(self, jobs: Sequence[Job] | Sequence[JobInfo]) -> None:
        """Mark the task running and list its jobs as queued."""
        infos = [job if isinstance(job, JobInfo) else describe_jobs([job])[0] for job in jobs]
        for order, info in enumerate(infos):
            self._jobs[info.id] = {
                "id": info.id,
                "name": info.name,
                "order": order,
                "status": "queued",
                "workflows": list(info.workflows),
                "steps_total": info.steps_total,
                "steps_done": 0,
                "step": None,
                "attempt": 0,
                "started": None,
                "finished": None,
                "error": None,
                "frame": False,
            }
        store, key = self.store, self.store.task_key(self.task_id)
        try:
            pipe = store.redis.pipeline()
            pipe.hset(
                key,
                mapping={
                    "id": self.task_id,
                    "status": "running",
                    "started": repr(time.time()),
                    "heartbeat": repr(time.time()),
                    "jobs_total": len(jobs),
                    "jobs_done": 0,
                    "jobs_passed": 0,
                    "jobs_failed": 0,
                },
            )
            if self._jobs:
                pipe.hset(
                    store.jobs_key(self.task_id),
                    mapping={job_id: json.dumps(job) for job_id, job in self._jobs.items()},
                )
            store._expire_all(pipe, self.task_id, store.ttl)
            pipe.execute()
        except RedisError as exc:
            logger.warning("task %s: could not record its start: %s", self.task_id, exc)
        self._thread.start()

    def handle(self, event: RunEvent) -> None:
        self._queue.put(event)

    def note(self, level: str, message: str) -> None:
        """Add a task-level log line (thread-safe)."""
        self._queue.put(_Note(level, message, time.time()))

    def finish(self, status: str, **fields: Any) -> None:
        """Record the outcome, flush everything and stop the thread."""
        record: dict[Any, Any] = {"status": status, "finished": repr(time.time())}
        for name, value in fields.items():
            if name == "result":
                record[name] = json.dumps(value)
            elif isinstance(value, bool):
                record[name] = "1" if value else "0"
            elif value is not None:
                record[name] = value
        self._queue.put(_Finish(record))
        self._queue.put(_STOP)
        if self._thread.is_alive():
            self._thread.join(timeout=30)
        else:  # start() was never called: write directly
            self._drain_now()

    # ------------------------------------------------------------ consumer thread
    def _loop(self) -> None:
        while True:
            try:
                batch = [self._queue.get(timeout=HEARTBEAT_INTERVAL)]
            except queue.Empty:
                batch = []  # nothing happened: flush just the heartbeat
            while len(batch) < 500:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            stop = any(item is _STOP for item in batch)
            try:
                self._flush([item for item in batch if item is not _STOP])
            except RedisError as exc:
                logger.warning("task %s: dropped live updates: %s", self.task_id, exc)
            except Exception:  # never let the publisher die with updates pending
                logger.exception("task %s: publishing live updates failed", self.task_id)
            if stop:
                return

    def _drain_now(self) -> None:
        items = []
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is not _STOP:
                items.append(item)
        try:
            self._flush(items)
        except RedisError as exc:
            logger.warning("task %s: could not record its outcome: %s", self.task_id, exc)

    def _flush(self, items: Iterable[object]) -> None:
        store, task_id = self.store, self.task_id
        pipe = store.redis.pipeline(transaction=False)
        frames: dict[str, bytes] = {}
        changed: set[str] = set()
        counters = {"jobs_done": 0, "jobs_passed": 0, "jobs_failed": 0}
        finish: _Finish | None = None
        for item in items:
            if isinstance(item, _Finish):
                finish = item
                continue
            if isinstance(item, _Note):
                entry = {"kind": "log", "job_id": "", "job": "", "ts": round(item.ts, 3)}
                entry |= {"level": item.level, "message": item.message, "source": "worker"}
                self._stream(pipe, entry)
                continue
            if not isinstance(item, RunEvent):
                continue
            if item.kind == "frame":
                if item.frame:
                    frames[item.job_id] = item.frame
                continue
            self._apply(item, counters)
            changed.add(item.job_id)
            if item.kind in _STREAMED:
                self._stream(pipe, item.to_dict())
        for job_id, frame in frames.items():
            pipe.set(store.frame_key(task_id, job_id), frame, ex=max(store.frame_ttl, _MIN_TTL))
            job = self._jobs.get(job_id)
            if job is not None and not job["frame"]:
                job["frame"] = True
                changed.add(job_id)
        for job_id in changed:
            if job_id in self._jobs:
                pipe.hset(store.jobs_key(task_id), job_id, json.dumps(self._jobs[job_id]))
        for name, amount in counters.items():
            if amount:
                pipe.hincrby(store.task_key(task_id), name, amount)
        pipe.hset(store.task_key(task_id), "heartbeat", repr(time.time()))
        if finish is not None:
            if finish.fields.get("status") == "error":  # the run was cut short
                reason = str(finish.fields.get("error") or "the task stopped")
                for job_id, job in self._jobs.items():
                    if _strand(job, reason):
                        pipe.hset(store.jobs_key(task_id), job_id, json.dumps(job))
            pipe.hset(store.task_key(task_id), mapping=finish.fields)
            store._expire_all(pipe, task_id, store.result_ttl)
        pipe.execute()

    def _stream(self, pipe: Any, entry: Mapping[str, object]) -> None:
        pipe.xadd(
            self.store.events_key(self.task_id),
            {"e": json.dumps(entry, default=str)},
            maxlen=MAX_EVENTS,
            approximate=True,
        )

    def _apply(self, event: RunEvent, counters: dict[str, int]) -> None:
        job = self._jobs.setdefault(
            event.job_id,
            {
                "id": event.job_id,
                "name": event.job,
                "order": len(self._jobs),
                "status": "queued",
                "workflows": [],
                "steps_total": 0,
                "steps_done": 0,
                "step": None,
                "attempt": 0,
                "started": None,
                "finished": None,
                "error": None,
                "frame": False,
            },
        )
        data = event.data
        if event.kind == "job_started":
            job.update(status="running", started=event.ts, attempt=data.get("attempt", 1))
            job.update(steps_done=0, step=None, error=None)
        elif event.kind == "step_started":
            job["step"] = {
                "workflow": data.get("workflow"),
                "index": data.get("step"),
                "action": data.get("action"),
                "label": data.get("label"),
            }
        elif event.kind == "step_finished":
            job["steps_done"] += 1
            if data.get("status") == "failed":
                job["error"] = data.get("error")
        elif event.kind == "job_finished":
            status = str(data.get("status"))
            job.update(status=status, finished=event.ts, step=None)
            if data.get("error"):
                job["error"] = data.get("error")
            counters["jobs_done"] += 1
            if status == "passed":
                counters["jobs_passed"] += 1
            elif status == "failed":
                counters["jobs_failed"] += 1


class _TaskLogHandler(logging.Handler):
    """Copies worker warnings (retries, crashes, email failures) into the task's log."""

    _SKIPPED: Final = ("nauto.script", "nauto.executor", "nauto.server.store", "nauto.core.events")

    def __init__(self, publisher: TaskPublisher) -> None:
        super().__init__(logging.WARNING)
        self._publisher = publisher

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING and not record.name.startswith(self._SKIPPED)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = record.levelname.lower()
            self._publisher.note("error" if level == "critical" else level, record.getMessage())
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)


def task_log_handler(publisher: TaskPublisher) -> logging.Handler:
    """A handler to attach to the ``nauto`` logger while a task runs."""
    return _TaskLogHandler(publisher)
