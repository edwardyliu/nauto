"""The cluster's state in Redis: job queues (Redis Streams), runs, results, events, live
frames, workers and session routes.

Keys live under ``nauto:<queue>:``:

==============================  ==========================================================
``jobs:<browser>``              stream of :class:`~nauto.cluster.protocol.JobSpec`, one per
                                browser label; consumer group ``workers``
``dead``                        jobs given up after ``max_deliveries``
``runs``                        sorted set of run ids by creation time
``run:<id>``                    hash: the run's record (status, counts, times, title)
``run:<id>:jobs``               hash: job id -> live state (status, step, progress, error)
``run:<id>:results``            hash: job id -> its result (written once: idempotent)
``run:<id>:events``             stream of run events (logs, steps), capped
``run:<id>:frame:<job>``        newest live-view JPEG, stored only while ``watch`` exists
``script:<sha256>``             a run's script source
``workers``                     hash: worker id -> registration and heartbeat
``session:<id>``                hash: a remote session's worker and browser
``worker:<id>:commands``        stream of session commands for one worker
``reply:<id>``                  list holding one command's reply
==============================  ==========================================================

Delivery is at least once: a job is acknowledged after its result is stored; a worker
renews the claims of its running jobs; claims nobody renewed for ``lease_seconds`` are
taken over by other workers; jobs delivered ``max_deliveries`` times go to ``dead``.
Results are written with ``HSETNX``, so a job that runs twice is counted once.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from nauto.cluster.protocol import JobSpec

__all__ = ["Delivery", "RunStore"]

GROUP: Final = "workers"
MAX_EVENTS: Final = 5_000
MAX_LISTED: Final = 1_000
ACTIVE: Final = frozenset({"queued", "running"})
_INTS: Final = frozenset({"jobs_total", "jobs_done", "jobs_passed", "jobs_failed", "jobs_skipped"})
_FLOATS: Final = frozenset({"created", "started", "finished"})
_JSONS: Final = frozenset({"result", "browsers"})


@dataclass(frozen=True)
class Delivery:
    """A job claimed from a stream."""

    stream: str
    entry: str
    job: JobSpec
    deliveries: int = 1


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _decode(raw: Mapping[Any, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {}
    for key, value in raw.items():
        name, text = _text(key), _text(value)
        if name in _INTS:
            record[name] = int(text)
        elif name in _FLOATS:
            record[name] = float(text)
        elif name in _JSONS:
            record[name] = json.loads(text)
        elif name == "cancelled":
            record[name] = text == "1"
        else:
            record[name] = text
    return record


class RunStore:
    """Async access to everything the gateway and workers share."""

    def __init__(
        self, redis: Redis, namespace: str = "nauto", *, result_ttl: int = 7 * 86_400
    ) -> None:
        self.redis = redis
        self.prefix = f"nauto:{namespace}"
        self.result_ttl = result_ttl
        self._groups: set[str] = set()

    # ------------------------------------------------------------ keys
    def stream(self, label: str) -> str:
        return f"{self.prefix}:jobs:{label}"

    def run_key(self, run_id: str) -> str:
        return f"{self.prefix}:run:{run_id}"

    def _sub(self, run_id: str, name: str) -> str:
        return f"{self.run_key(run_id)}:{name}"

    @property
    def dead_key(self) -> str:
        return f"{self.prefix}:dead"

    @property
    def workers_key(self) -> str:
        return f"{self.prefix}:workers"

    # ------------------------------------------------------------ queue
    async def _group(self, stream: str) -> None:
        if stream in self._groups:
            return
        try:
            await self.redis.xgroup_create(stream, GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._groups.add(stream)

    async def enqueue(self, jobs: Sequence[JobSpec]) -> None:
        streams = {self.stream(job.browser) for job in jobs}
        for stream in streams:
            await self._group(stream)
        pipe = self.redis.pipeline(transaction=False)
        for job in jobs:
            pipe.xadd(self.stream(job.browser), {"j": job.dumps()})
        await pipe.execute()

    async def claim(
        self, labels: Sequence[str], consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        """Up to ``count`` new jobs for these browsers (waiting up to ``block_ms``)."""
        if count <= 0:
            return []
        for label in labels:
            await self._group(self.stream(label))
        response: Any = await self.redis.xreadgroup(
            GROUP,
            consumer,
            {self.stream(label): ">" for label in labels},
            count=count,
            block=block_ms,
        )
        deliveries: list[Delivery] = []
        for stream, entries in response or []:
            for entry_id, fields in entries:
                deliveries.extend(await self._parse(_text(stream), _text(entry_id), fields, 1))
        return deliveries

    async def _parse(
        self, stream: str, entry: str, fields: Mapping[Any, Any], deliveries: int
    ) -> list[Delivery]:
        raw = fields.get(b"j") or fields.get("j")
        try:
            job = JobSpec.model_validate_json(_text(raw))
        except Exception:  # noqa: BLE001 - a malformed entry is dropped, never run
            await self.redis.xack(stream, GROUP, entry)
            await self.redis.xdel(stream, entry)
            return []
        return [Delivery(stream, entry, job, deliveries)]

    async def ack(self, delivery: Delivery) -> None:
        pipe = self.redis.pipeline(transaction=False)
        pipe.xack(delivery.stream, GROUP, delivery.entry)
        pipe.xdel(delivery.stream, delivery.entry)
        await pipe.execute()

    async def renew(self, deliveries: Iterable[Delivery], consumer: str) -> None:
        """Reset the idle time of claims this worker still holds."""
        by_stream: dict[str, list[str]] = {}
        for delivery in deliveries:
            by_stream.setdefault(delivery.stream, []).append(delivery.entry)
        for stream, entries in by_stream.items():
            await self.redis.xclaim(stream, GROUP, consumer, 0, list[Any](entries), justid=True)

    async def reclaim(
        self, labels: Sequence[str], consumer: str, *, idle_ms: int, count: int
    ) -> list[Delivery]:
        """Jobs other workers claimed and stopped renewing (they died)."""
        found: list[Delivery] = []
        for label in labels:
            if len(found) >= count:
                break
            stream = self.stream(label)
            await self._group(stream)
            result = await self.redis.xautoclaim(
                stream, GROUP, consumer, idle_ms, "0-0", count=count - len(found)
            )
            entries = result[1] if isinstance(result, list | tuple) and len(result) > 1 else []
            if not entries:
                continue
            ids = [_text(entry_id) for entry_id, _ in entries]
            pending = await self.redis.xpending_range(
                stream, GROUP, min=ids[0], max=ids[-1], count=len(ids) + 10
            )
            counts = {_text(p["message_id"]): int(p["times_delivered"]) for p in pending}
            for entry_id, fields in entries:
                if fields is None:  # deleted meanwhile
                    continue
                entry = _text(entry_id)
                found.extend(await self._parse(stream, entry, fields, counts.get(entry, 2)))
        return found

    async def bury(self, delivery: Delivery, reason: str) -> None:
        """Give a job up: keep it in ``dead`` and drop it from its stream."""
        await self.redis.xadd(
            self.dead_key,
            {"j": delivery.job.dumps(), "reason": reason, "ts": repr(time.time())},
            maxlen=MAX_EVENTS,
            approximate=True,
        )
        await self.ack(delivery)

    async def queued(self) -> dict[str, dict[str, int]]:
        """Per browser label: jobs ``waiting`` for a worker (the lag autoscalers watch)
        and jobs ``running`` (claimed, not finished)."""
        queues: dict[str, dict[str, int]] = {}
        async for key in self.redis.scan_iter(match=f"{self.prefix}:jobs:*", count=100):
            name = _text(key)
            total = int(await self.redis.xlen(name))
            try:
                summary = await self.redis.xpending(name, GROUP)
                running = int(summary["pending"] if isinstance(summary, dict) else summary[0])
            except ResponseError:
                running = 0
            queues[name.rsplit(":jobs:", 1)[1]] = {
                "waiting": max(total - running, 0),
                "running": running,
            }
        return dict(sorted(queues.items()))

    # ------------------------------------------------------------ scripts
    async def put_script(self, source: str) -> str:
        sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
        await self.redis.set(f"{self.prefix}:script:{sha}", source, ex=self.result_ttl)
        return sha

    async def script(self, sha: str) -> str | None:
        value = await self.redis.get(f"{self.prefix}:script:{sha}")
        return None if value is None else _text(value)

    # ------------------------------------------------------------ runs
    async def create_run(
        self,
        run_id: str,
        *,
        kind: str,
        title: str,
        jobs: Sequence[JobSpec],
        browsers: Sequence[str],
    ) -> None:
        now = time.time()
        pipe = self.redis.pipeline()
        pipe.hset(
            self.run_key(run_id),
            mapping={
                "id": run_id,
                "kind": kind,
                "title": title,
                "status": "queued",
                "created": repr(now),
                "jobs_total": len(jobs),
                "jobs_done": 0,
                "jobs_passed": 0,
                "jobs_failed": 0,
                "jobs_skipped": 0,
                "browsers": json.dumps(list(browsers)),
            },
        )
        if jobs:
            pipe.hset(
                self._sub(run_id, "jobs"),
                mapping={job.job_id: json.dumps(_queued(job)) for job in jobs},
            )
        pipe.zadd(f"{self.prefix}:runs", {run_id: now})
        pipe.zremrangebyrank(f"{self.prefix}:runs", 0, -(MAX_LISTED + 1))
        await pipe.execute()

    async def run(self, run_id: str) -> dict[str, Any] | None:
        raw = await self.redis.hgetall(self.run_key(run_id))
        return _decode(raw) if raw else None

    async def runs(self, limit: int = 50) -> list[dict[str, Any]]:
        ids = [_text(v) for v in await self.redis.zrevrange(f"{self.prefix}:runs", 0, limit - 1)]
        if not ids:
            return []
        pipe = self.redis.pipeline(transaction=False)
        for run_id in ids:
            pipe.hgetall(self.run_key(run_id))
        records, expired = [], []
        for run_id, raw in zip(ids, await pipe.execute(), strict=True):
            if raw:
                records.append(_decode(raw))
            else:
                expired.append(run_id)
        if expired:
            await self.redis.zrem(f"{self.prefix}:runs", *expired)
        return records

    async def jobs(self, run_id: str) -> list[dict[str, Any]]:
        raw = await self.redis.hgetall(self._sub(run_id, "jobs"))
        jobs = [json.loads(_text(value)) for value in raw.values()]
        return sorted(jobs, key=lambda job: job.get("order", 0))

    async def update_job(self, run_id: str, job: Mapping[str, Any]) -> None:
        await self.redis.hset(
            self._sub(run_id, "jobs"), str(job["id"]), json.dumps(job, default=str)
        )

    async def start_run(self, run_id: str) -> None:
        """Mark the run running when its first job starts."""
        key = self.run_key(run_id)
        if await self.redis.hsetnx(key, "started", repr(time.time())):
            await self.redis.hset(key, "status", "running")

    async def cancel(self, run_id: str) -> bool:
        key = self.run_key(run_id)
        record = await self.run(run_id)
        if record is None:
            return False
        await self.redis.hset(key, "cancelled", "1")
        return True

    async def cancelled(self, run_ids: Iterable[str]) -> set[str]:
        ids = list(dict.fromkeys(run_ids))
        if not ids:
            return set()
        pipe = self.redis.pipeline(transaction=False)
        for run_id in ids:
            pipe.hget(self.run_key(run_id), "cancelled")
        values = await pipe.execute()
        return {
            run_id
            for run_id, value in zip(ids, values, strict=True)
            if value and _text(value) == "1"
        }

    async def finish_job(
        self, run_id: str, job_id: str, result: Mapping[str, Any], status: str
    ) -> bool:
        """Store a job's result once; returns False when it was already stored (a
        redelivered job). Closes the run when this was its last job."""
        stored = await self.redis.hsetnx(
            self._sub(run_id, "results"), job_id, json.dumps(result, default=str)
        )
        if not stored:
            return False
        key = self.run_key(run_id)
        field = {"passed": "jobs_passed", "failed": "jobs_failed"}.get(status, "jobs_skipped")
        pipe = self.redis.pipeline()
        pipe.hincrby(key, field, 1)
        pipe.hincrby(key, "jobs_done", 1)
        pipe.hget(key, "jobs_total")
        _, done, total = await pipe.execute()
        if total is not None and int(done) >= int(_text(total)):
            await self._close(run_id)
        return True

    async def _close(self, run_id: str) -> None:
        record = await self.run(run_id) or {}
        results = await self.results(run_id)
        failed = record.get("jobs_failed", 0)
        status = "cancelled" if record.get("cancelled") else "failed" if failed else "passed"
        summary = {
            "kind": record.get("kind"),
            "passed": record.get("jobs_passed", 0),
            "failed": failed,
            "skipped": record.get("jobs_skipped", 0),
            "rows": [
                {
                    "job": result.get("job_id"),
                    "name": result.get("name"),
                    "browser": result.get("browser"),
                    "status": result.get("status"),
                    "value": result.get("value"),
                    "error": result.get("error"),
                }
                for result in results
            ],
        }
        pipe = self.redis.pipeline()
        pipe.hset(
            self.run_key(run_id),
            mapping={
                "status": status,
                "finished": repr(time.time()),
                "result": json.dumps(summary, default=str),
            },
        )
        for name in ("", ":jobs", ":results", ":events"):
            pipe.expire(self.run_key(run_id) + name, self.result_ttl)
        await pipe.execute()

    async def fail_run(self, run_id: str, error: str) -> None:
        """Close a run that cannot go on (its script is gone, ...)."""
        await self.redis.hset(
            self.run_key(run_id),
            mapping={"status": "error", "error": error[:2_000], "finished": repr(time.time())},
        )

    async def results(self, run_id: str) -> list[dict[str, Any]]:
        raw = await self.redis.hgetall(self._sub(run_id, "results"))
        results = [json.loads(_text(value)) for value in raw.values()]
        return sorted(results, key=lambda result: result.get("index", 0))

    async def result(self, run_id: str, job_id: str) -> dict[str, Any] | None:
        raw = await self.redis.hget(self._sub(run_id, "results"), job_id)
        return None if raw is None else cast(dict[str, Any], json.loads(_text(raw)))

    # ------------------------------------------------------------ events and frames
    async def add_events(self, run_id: str, events: Sequence[Mapping[str, Any]]) -> None:
        if not events:
            return
        pipe = self.redis.pipeline(transaction=False)
        for event in events:
            pipe.xadd(
                self._sub(run_id, "events"),
                {"e": json.dumps(event, default=str)},
                maxlen=MAX_EVENTS,
                approximate=True,
            )
        await pipe.execute()

    async def events(
        self, run_id: str, after: str = "0", limit: int = 500, block_ms: int | None = None
    ) -> tuple[list[dict[str, Any]], str]:
        response: Any = await self.redis.xread(
            {self._sub(run_id, "events"): after}, count=limit, block=block_ms
        )
        events: list[dict[str, Any]] = []
        cursor = after
        for _, entries in response or []:
            for entry_id, fields in entries:
                cursor = _text(entry_id)
                event = json.loads(_text(fields.get(b"e") or fields.get("e")))
                event["id"] = cursor
                events.append(event)
        return events, cursor

    async def watch(self, run_id: str, job_id: str, seconds: int = 10) -> None:
        """Someone watches this job: its worker stores frames for the next ``seconds``."""
        await self.redis.set(self._sub(run_id, f"watch:{job_id}"), "1", ex=seconds)

    async def watched(self, run_id: str, job_ids: Iterable[str]) -> set[str]:
        ids = list(job_ids)
        if not ids:
            return set()
        values = await self.redis.mget([self._sub(run_id, f"watch:{job_id}") for job_id in ids])
        return {job_id for job_id, value in zip(ids, values, strict=True) if value}

    async def put_frame(self, run_id: str, job_id: str, frame: bytes) -> None:
        await self.redis.set(self._sub(run_id, f"frame:{job_id}"), frame, ex=60)

    async def frame(self, run_id: str, job_id: str) -> bytes | None:
        value = await self.redis.get(self._sub(run_id, f"frame:{job_id}"))
        return value if isinstance(value, bytes) else None

    # ------------------------------------------------------------ workers
    async def heartbeat(self, worker_id: str, info: Mapping[str, Any]) -> None:
        await self.redis.hset(
            self.workers_key, worker_id, json.dumps({**info, "heartbeat": time.time()})
        )

    async def leave(self, worker_id: str) -> None:
        await self.redis.hdel(self.workers_key, worker_id)

    async def workers(self, max_age: float = 30) -> list[dict[str, Any]]:
        raw = await self.redis.hgetall(self.workers_key)
        now, alive, stale = time.time(), [], []
        for worker_id, value in raw.items():
            info = json.loads(_text(value))
            if now - float(info.get("heartbeat", 0)) > max_age:
                stale.append(worker_id)
            else:
                alive.append(info)
        if stale:
            await self.redis.hdel(self.workers_key, *stale)
        return sorted(alive, key=lambda info: str(info.get("id")))

    # ------------------------------------------------------------ sessions
    def session_key(self, session_id: str) -> str:
        return f"{self.prefix}:session:{session_id}"

    def commands_key(self, worker_id: str) -> str:
        return f"{self.prefix}:worker:{worker_id}:commands"

    def reply_key(self, request_id: str) -> str:
        return f"{self.prefix}:reply:{request_id}"

    async def route(self, session_id: str, info: Mapping[str, Any], ttl: int) -> None:
        key = self.session_key(session_id)
        await self.redis.hset(key, mapping={k: json.dumps(v) for k, v in info.items()})
        await self.redis.expire(key, ttl)

    async def session(self, session_id: str) -> dict[str, Any] | None:
        raw = await self.redis.hgetall(self.session_key(session_id))
        return {_text(k): json.loads(_text(v)) for k, v in raw.items()} if raw else None

    async def sessions(self) -> list[dict[str, Any]]:
        found = []
        async for key in self.redis.scan_iter(match=f"{self.prefix}:session:*", count=100):
            raw = await self.redis.hgetall(key)
            if raw:
                found.append({_text(k): json.loads(_text(v)) for k, v in raw.items()})
        return sorted(found, key=lambda s: str(s.get("id")))

    async def unroute(self, session_id: str) -> None:
        await self.redis.delete(self.session_key(session_id))

    async def send_command(self, worker_id: str, command: str) -> None:
        await self.redis.xadd(
            self.commands_key(worker_id), {"c": command}, maxlen=10_000, approximate=True
        )

    async def commands(self, worker_id: str, after: str, block_ms: int) -> tuple[list[str], str]:
        response: Any = await self.redis.xread(
            {self.commands_key(worker_id): after}, count=50, block=block_ms
        )
        commands, cursor = [], after
        for _, entries in response or []:
            for entry_id, fields in entries:
                cursor = _text(entry_id)
                commands.append(_text(fields.get(b"c") or fields.get("c")))
        return commands, cursor

    async def reply(self, request_id: str, payload: Mapping[str, Any]) -> None:
        key = self.reply_key(request_id)
        await self.redis.rpush(key, json.dumps(payload, default=str))
        await self.redis.expire(key, 120)

    async def wait_reply(self, request_id: str, timeout: float) -> dict[str, Any] | None:  # noqa: ASYNC109
        """The reply to a command, or ``None`` after ``timeout`` seconds. Waits in short
        slices, so a long wait never outlasts the connection's socket timeout."""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            result = await self.redis.blpop(
                [self.reply_key(request_id)], timeout=min(remaining, 2.0)
            )
            if result is not None:
                return cast(dict[str, Any], json.loads(_text(result[1])))


def _queued(job: JobSpec) -> dict[str, Any]:
    return {
        "id": job.job_id,
        "name": job.name,
        "browser": job.browser,
        "order": job.index,
        "status": "queued",
        "workflows": [workflow.get("name") for workflow in job.workflows],
        "steps_total": sum(len(workflow.get("steps", [])) for workflow in job.workflows) or None,
        "steps_done": 0,
        "step": None,
        "attempt": 0,
        "started": None,
        "finished": None,
        "error": None,
        "frame": False,
        "worker": None,
    }
