"""Running Python tasks for workers in a separate script host process.

See :mod:`nauto.scripting.host` for the protocol. This side starts the host, feeds it the
job specification and turns what it prints back into run events and a report.

**Everything from the host is untrusted**: it runs a user's code. Messages are parsed as
JSON (never unpickled), lines and frames are size-limited, events for unknown jobs are
dropped, strings are truncated and the report is validated. The host gets a scrubbed
environment (:func:`host_environment`): no Redis URL, SMTP password or API token, only
``NAUTO_SECRET_*`` values meant for scripts. On POSIX it runs in its own process group,
so stopping it also stops the browsers it started.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Any, Final, cast, get_args

from pydantic import ValidationError

from nauto.core.environment import scrubbed_environment
from nauto.core.events import EventKind, RunEvent
from nauto.core.results import RunReport

__all__ = ["ScriptHost", "ScriptHostError", "host_command", "host_environment"]

MAX_LINE: Final = 16 * 1024 * 1024
MAX_FRAME: Final = 4 * 1024 * 1024
MAX_TEXT: Final = 20_000
_KINDS: Final = frozenset(get_args(EventKind)) - {"frame"}
_LEVELS: Final = frozenset({"debug", "info", "warning", "error"})
_RESERVED: Final = frozenset({"kind", "job_id", "job", "ts"})
_SECRET_PREFIX: Final = "NAUTO_SECRET_"  # noqa: S105 - a name prefix, not a secret


class ScriptHostError(RuntimeError):
    """The script host failed: the script did not load, or the process died."""


def host_command() -> list[str]:
    """``python -I -m nauto.scripting.host`` with this interpreter (isolated mode: no
    ``PYTHON*`` variables, no user site, no current directory on ``sys.path``)."""
    return [sys.executable, "-I", "-m", "nauto.scripting.host"]


def host_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The script host's environment: the minimal browser environment plus script secrets."""
    source = os.environ if environ is None else environ
    env = scrubbed_environment(source)
    env.update({key: value for key, value in source.items() if key.startswith(_SECRET_PREFIX)})
    env.update(PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    return env


def _clean(value: object, depth: int = 0) -> object:
    """A JSON-like value with bounded size."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if depth >= 4:
        return str(value)[:MAX_TEXT]
    if isinstance(value, list):
        return [_clean(item, depth + 1) for item in value[:200]]
    if isinstance(value, dict):
        return {str(key)[:200]: _clean(item, depth + 1) for key, item in list(value.items())[:200]}
    return str(value)[:MAX_TEXT]


def _pump(stream: IO[bytes], lines: queue.Queue[bytes | None]) -> None:
    try:
        for raw in iter(lambda: stream.readline(MAX_LINE), b""):
            lines.put(raw)
    finally:
        lines.put(None)


def _drain(stream: IO[bytes], tail: deque[str]) -> None:
    for raw in iter(lambda: stream.readline(MAX_LINE), b""):
        tail.append(raw.decode("utf-8", errors="replace").rstrip())


def _kill(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            process.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)  # the host and every browser it started
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=10)


class ScriptHost:
    """Runs one specification in a fresh script host process."""

    def __init__(
        self,
        *,
        cwd: Path,
        command: Sequence[str] | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self._cwd = cwd
        self._command = list(command or host_command())
        self._environment = dict(environment) if environment is not None else host_environment()

    def run(
        self,
        spec: Mapping[str, Any],
        *,
        on_event: Callable[[RunEvent], None],
        on_log: Callable[[str, str], None],
        timeout: float | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> RunReport:
        """Run ``spec``; events and task-level log lines are passed on as they arrive."""
        jobs = {str(job["id"]): str(job["name"]) for job in spec["jobs"]}
        group: dict[str, Any]
        if sys.platform == "win32":
            group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        else:
            group = {"start_new_session": True}
        process = subprocess.Popen(  # noqa: S603 - fixed interpreter command, no shell
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self._environment,
            cwd=self._cwd,
            **group,
        )
        lines: queue.Queue[bytes | None] = queue.Queue(maxsize=10_000)
        tail: deque[str] = deque(maxlen=60)
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise ScriptHostError("could not open pipes to the script host")
        readers = [
            threading.Thread(target=_pump, args=(process.stdout, lines), daemon=True),
            threading.Thread(target=_drain, args=(process.stderr, tail), daemon=True),
        ]
        for reader in readers:
            reader.start()
        report: RunReport | None = None
        error: str | None = None
        try:
            with contextlib.suppress(BrokenPipeError):
                process.stdin.write(json.dumps(spec).encode("utf-8"))
                process.stdin.close()
            deadline = None if timeout is None else time.monotonic() + timeout
            while True:
                try:
                    raw = lines.get(timeout=0.5)  # short waits keep the thread interruptible
                except queue.Empty:
                    if stop is not None and stop():
                        raise ScriptHostError("the run was cancelled") from None
                    if deadline is not None and time.monotonic() > deadline:
                        raise ScriptHostError(
                            f"the script did not finish within {timeout:g}s"
                        ) from None
                    continue
                if raw is None:
                    break
                outcome = self._handle(raw, jobs, on_event, on_log)
                if isinstance(outcome, RunReport):
                    report = outcome
                elif isinstance(outcome, str):
                    error = outcome
            code = process.wait(timeout=30)
        finally:
            if process.poll() is None:
                _kill(process)
            for reader in readers:
                reader.join(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                with contextlib.suppress(OSError):
                    stream.close()
        if error is not None:
            raise ScriptHostError(error)
        if report is None:
            detail = " | ".join(line for line in list(tail)[-5:] if line)
            raise ScriptHostError(
                f"the script host stopped (exit code {code}) without a report"
                + (f": {detail}" if detail else "")
            )
        return report

    def _handle(
        self,
        raw: bytes,
        jobs: Mapping[str, str],
        on_event: Callable[[RunEvent], None],
        on_log: Callable[[str, str], None],
    ) -> RunReport | str | None:
        try:
            message = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None  # an oversized or garbled line
        if not isinstance(message, dict):
            return None
        kind = message.get("type")
        if kind == "event":
            event = _event(message.get("event"), jobs)
            if event is not None:
                on_event(event)
        elif kind == "frame":
            frame = _frame(message, jobs)
            if frame is not None:
                on_event(frame)
        elif kind == "log":
            level = message.get("level")
            on_log(
                level if level in _LEVELS else "info", str(message.get("message", ""))[:MAX_TEXT]
            )
        elif kind == "report":
            return _report(message.get("report"), jobs)
        elif kind == "error":
            return str(message.get("message", "the script could not be loaded"))[:MAX_TEXT]
        return None


def _event(data: object, jobs: Mapping[str, str]) -> RunEvent | None:
    if not isinstance(data, dict):
        return None
    kind, job_id = data.get("kind"), data.get("job_id")
    if kind not in _KINDS or not isinstance(job_id, str) or job_id not in jobs:
        return None
    stamp = data.get("ts")
    payload = {str(key): _clean(value) for key, value in data.items() if key not in _RESERVED}
    return RunEvent(
        kind=cast(EventKind, kind),
        job_id=job_id,
        job=jobs[job_id],
        data=payload,
        ts=float(stamp) if isinstance(stamp, int | float) else time.time(),
    )


def _frame(message: Mapping[str, Any], jobs: Mapping[str, str]) -> RunEvent | None:
    job_id = message.get("job_id")
    encoded = message.get("data")
    if not isinstance(job_id, str) or job_id not in jobs or not isinstance(encoded, str):
        return None
    if len(encoded) > MAX_FRAME * 4 // 3 + 4:
        return None
    try:
        frame = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not frame.startswith(b"\xff\xd8\xff"):  # JPEG only
        return None
    return RunEvent(kind="frame", job_id=job_id, job=jobs[job_id], frame=frame)


def _report(data: object, jobs: Mapping[str, str]) -> RunReport | str:
    try:
        report = RunReport.model_validate(data)
    except ValidationError:
        return "the script host sent an invalid report"
    if {job.job_id for job in report.jobs} - set(jobs):
        return "the script host reported jobs it was not given"
    return report
