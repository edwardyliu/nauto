"""``nauto submit``: run a script on a nauto cluster and follow it.

The script you run locally with ``nauto run script.py`` runs on the cluster unchanged:
its workers run one job per data row and browser, in parallel, and stream progress back.
The script is checked locally first (statically: it is not run here), then sent to ``POST
/api/runs`` with ``Authorization: Bearer $NAUTO_API_TOKEN``; the run's live log is
printed until it ends. Exit codes: 0 passed, 1 failed, 2 invalid or refused.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any, Final
from urllib.parse import quote, urlsplit

from nauto.core.errors import ConfigError
from nauto.scripting.analyze import analyze
from nauto.workflows.parsers import read_text

__all__ = ["Client", "ServiceError", "submit_script"]

_TERMINAL: Final = frozenset({"passed", "failed", "error", "cancelled"})
_POLL: Final = 1.0
_TIMEOUT: Final = 30.0
_PREVIEW: Final = 160


class ServiceError(Exception):
    """The service refused a request."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class Client:
    """A minimal JSON client for the cluster gateway's API."""

    def __init__(self, server: str, token: str | None = None) -> None:
        parts = urlsplit(server)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ConfigError(f"the service URL must start with http:// or https://: {server!r}")
        self.base = server.rstrip("/")
        self.token = token

    def request(self, method: str, path: str, body: object = None) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        message = urllib.request.Request(  # noqa: S310 - the URL scheme is checked above
            self.base + path, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(message, timeout=_TIMEOUT) as response:  # noqa: S310
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read() or b"{}")
            except ValueError:
                payload = {}
            if exc.code == 401:
                raise ConfigError(
                    "the service wants its access token: set the NAUTO_API_TOKEN environment "
                    "variable"
                ) from None
            text = payload.get("message") if isinstance(payload, dict) else None
            raise ServiceError(text or f"HTTP {exc.code}", exc.code) from None
        except urllib.error.URLError as exc:
            raise ConfigError(f"cannot reach the cluster at {self.base}: {exc.reason}") from None


def _slug(stem: str) -> str:
    text = re.sub(r"[^a-z0-9_-]+", "-", stem.lower()).strip("-_")[:64]
    return text if text and text[0].isalnum() else f"script-{text}".strip("-")[:64]


def _cleartext(server: str) -> bool:
    parts = urlsplit(server)
    if parts.scheme != "http":
        return False
    host = parts.hostname or ""
    if host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def submit_script(
    path: Path,
    *,
    server: str,
    task: str | None = None,
    inputs: Mapping[str, str] | None = None,
    rows: Sequence[Mapping[str, str]] | None = None,
    browsers: Sequence[str] = (),
    follow: bool = True,
    out: IO[str] | None = None,
) -> int:
    """Submit ``path``'s task to the service at ``server``; follow it unless told not to."""
    stream = out or sys.stdout
    source = read_text(path)
    info = analyze(source, filename=str(path))  # checked here, never run here
    chosen = info.task(task, source=path.name)
    chosen.check_inputs(set(inputs or {}), [set(row) for row in rows] if rows else None)
    token = os.environ.get("NAUTO_API_TOKEN") or None
    if token and _cleartext(server):
        print("warning: sending the access token over plain HTTP", file=sys.stderr)
    client = Client(server, token)
    body: dict[str, Any] = {
        "script": {"source": source, "filename": f"{_slug(path.stem).replace('-', '_')}.py"},
        "task": chosen.name,
        "inputs": dict(inputs or {}),
    }
    if rows:
        body["rows"] = [dict(row) for row in rows]
    if browsers:
        body["browsers"] = list(browsers)
    try:
        reply = client.request("POST", "/api/runs", body)
    except ServiceError as exc:
        print(f"error: the cluster refused the script: {exc}", file=sys.stderr)
        return 2
    data = reply["data"]
    run_id = str(data["run_id"])
    print(
        f"submitted {path.name} ({chosen.name}) as run {run_id} ({data['jobs']} jobs)", file=stream
    )
    if data.get("warning"):
        print(f"  warning: {data['warning']}", file=stream)
    print(f"  watch it: {client.base}/#/runs/{quote(run_id)}", file=stream)
    if not follow:
        return 0
    return follow_run(client, run_id, stream)


def follow_run(client: Client, run_id: str, out: IO[str]) -> int:
    """Print the run's log until it ends; return 0 if it passed."""
    cursor = "0"
    while True:
        record = client.request("GET", f"/api/runs/{quote(run_id)}")["data"]
        cursor = _print_events(client, run_id, cursor, out)
        if record["status"] in _TERMINAL:
            _print_events(client, run_id, cursor, out)
            return _print_summary(record, out)
        time.sleep(_POLL)


def _print_events(client: Client, run_id: str, cursor: str, out: IO[str]) -> str:
    while True:
        page = client.request("GET", f"/api/runs/{quote(run_id)}/events?after={quote(cursor)}")[
            "data"
        ]
        for event in page["events"]:
            _print_event(event, out)
        if page["cursor"] == cursor or not page["events"]:
            return str(page["cursor"])
        cursor = str(page["cursor"])


def _print_event(event: Mapping[str, Any], out: IO[str]) -> None:
    job = event.get("job") or "service"
    kind = event.get("kind")
    if kind == "log":
        level = str(event.get("level", "info"))
        prefix = "" if level == "info" else f"{level.upper()}: "
        for number, line in enumerate(str(event.get("message", "")).splitlines() or [""]):
            print(f"  [{job}] {prefix if number == 0 else '  '}{line}", file=out)
    elif kind == "step_finished" and event.get("status") == "failed":
        label = f" {event['label']}" if event.get("label") else ""
        print(f"  [{job}] FAIL {event.get('action')}{label}: {event.get('error')}", file=out)
    elif kind == "artifact":
        print(f"  [{job}] saved {event.get('type')} {event.get('name')}", file=out)


def _print_summary(record: Mapping[str, Any], out: IO[str]) -> int:
    status = record["status"]
    result = record.get("result") or {}
    for row in result.get("rows", []):
        symbol = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}.get(row["status"], "????")
        detail = row.get("error") or ""
        if row["status"] == "passed" and row.get("value") is not None:
            text = json.dumps(row["value"], ensure_ascii=False)
            detail = "-> " + (text if len(text) <= _PREVIEW else text[: _PREVIEW - 3] + "...")
        print(f"{symbol}  {row.get('name')}  {detail}".rstrip(), file=out)
    if status == "error":
        print(f"error: {record.get('error') or 'the run stopped'}", file=out)
        return 1
    print(f"{result.get('passed', 0)} passed, {result.get('failed', 0)} failed", file=out)
    return 0 if status == "passed" else 1
