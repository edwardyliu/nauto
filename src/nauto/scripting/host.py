"""The script host: runs one Python task's jobs in a process of its own.

``nauto worker`` never imports a submitted script into its own process. For each Python
run it starts ``python -I -m nauto.scripting.host`` with a minimal environment (no Redis,
SMTP or API credentials; only ``NAUTO_SECRET_*`` script secrets), writes the job
specification to the host's stdin as one JSON document and reads its progress from the
host's stdout, one JSON object per line:

* ``{"type": "event", "event": {...}}``: a :class:`~nauto.core.events.RunEvent` (``to_dict()``);
* ``{"type": "frame", "job_id": ..., "job": ..., "ts": ..., "data": "<base64 JPEG>"}``;
* ``{"type": "log", "level": ..., "message": ...}``: output not tied to a job;
* ``{"type": "report", "report": {...}}``: the :class:`~nauto.core.results.RunReport`;
* ``{"type": "error", "message": ...}``: the script could not be loaded.

Only JSON crosses the pipe (never pickle), so a script cannot make the worker deserialise
objects. What the script prints, or logs with :mod:`logging`, becomes log lines of the job
that wrote them. The host writes the protocol to a duplicate of its original stdout and
points file descriptor 1 at stderr, so nothing else can corrupt the stream.

The specification::

    {"script": "/path/to/script.py", "task": "name", "search_path": ["/scripts"],
     "config": {...RunnerConfig...}, "jobs": [{"id": "...", "name": "...", "inputs": {}}]}
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import IO, Any, Final

from nauto.api.context import current
from nauto.core.config import RunnerConfig
from nauto.core.errors import NautoError
from nauto.core.events import RunEvent
from nauto.engine.jobs import Job
from nauto.engine.runner import Runner
from nauto.scripting.loader import load_script

__all__ = ["main"]

_MAX_MESSAGE: Final = 20_000


class Channel:
    """Writes protocol messages, one JSON object per line (thread-safe)."""

    def __init__(self, stream: IO[str]) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=False, default=str)
        with self._lock:
            self._stream.write(line + "\n")
            self._stream.flush()

    def event(self, event: RunEvent) -> None:
        if event.kind == "frame":
            if event.frame:
                self.send(
                    {
                        "type": "frame",
                        "job_id": event.job_id,
                        "job": event.job,
                        "ts": event.ts,
                        "data": base64.b64encode(event.frame).decode("ascii"),
                    }
                )
            return
        self.send({"type": "event", "event": event.to_dict()})

    def log(self, level: str, message: str) -> None:
        """A line of output: the current job's log, or the task's when outside a job."""
        text = message[:_MAX_MESSAGE]
        context = current()
        if context is not None:
            context.note(level, text)
        else:
            self.send({"type": "log", "level": level, "message": text})


class _Printed(io.TextIOBase):
    """``sys.stdout`` replacement: complete lines become log lines (per thread)."""

    def __init__(self, channel: Channel) -> None:
        self._channel = channel
        self._local = threading.local()

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        pending: str = getattr(self._local, "pending", "") + text
        *lines, rest = pending.split("\n")
        self._local.pending = rest
        for line in lines:
            self._channel.log("info", line)
        return len(text)

    def flush(self) -> None:
        pending: str = getattr(self._local, "pending", "")
        if pending:
            self._local.pending = ""
            self._channel.log("info", pending)


class _Forward(logging.Handler):
    """Script loggers (info and up) and nauto's own warnings become log lines."""

    def __init__(self, channel: Channel) -> None:
        super().__init__(logging.INFO)
        self._channel = channel

    def emit(self, record: logging.LogRecord) -> None:
        name = record.name
        if name == "nauto.script" or name.startswith("nauto.script."):
            return  # already reported as run events
        if name.startswith("nauto") and record.levelno < logging.WARNING:
            return
        try:
            level = "error" if record.levelno >= logging.ERROR else record.levelname.lower()
            level = level if level in {"debug", "info", "warning", "error"} else "info"
            self._channel.log(level, record.getMessage())
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)


def _run(spec: dict[str, Any], channel: Channel) -> int:
    try:
        script = load_script(
            spec["script"],
            search_path=[Path(entry) for entry in spec.get("search_path", [])],
            script_dir_first=False,
        )
        task = script.task(spec.get("task"))
    except NautoError as exc:
        channel.send({"type": "error", "message": str(exc)})
        return 1
    config = RunnerConfig.model_validate(spec["config"])
    jobs = [
        replace(
            Job.of_task(task, job.get("inputs", {}), id=job["id"], name=job["name"]),
            browser=config.browser_spec(job["browser"]) if job.get("browser") else None,
        )
        for job in spec["jobs"]
    ]
    report = asyncio.run(Runner(config, on_event=channel.event).run(jobs))
    channel.send({"type": "report", "report": report.model_dump(mode="json")})
    return 0


def main() -> int:
    """Run the specification read from stdin; the protocol goes to stdout."""
    spec = json.loads(sys.stdin.read())
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    channel = Channel(protocol)
    sys.stdout = _Printed(channel)
    root = logging.getLogger()
    root.addHandler(_Forward(channel))
    root.setLevel(logging.INFO)
    logging.getLogger("nauto").propagate = True
    try:
        return _run(spec, channel)
    except Exception as exc:  # noqa: BLE001 - report anything unexpected to the worker
        channel.send({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        return 1
    finally:
        sys.stdout.flush()
        protocol.flush()


if __name__ == "__main__":  # pragma: no cover - runs in the script host process
    code = main()
    sys.stderr.flush()
    os._exit(code)  # do not wait for threads a script may have left running
