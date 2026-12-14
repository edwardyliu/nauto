"""Python scripts on the job service: library, runs, the script host and access control."""

from __future__ import annotations

import json
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from flask.testing import FlaskClient
from rq import Queue
from rq.serializers import JSONSerializer

from nauto.core.errors import ConfigError
from nauto.core.events import RunEvent
from nauto.server import app as app_module
from nauto.server import cli as server_cli
from nauto.server import hosting
from nauto.server.hosting import ScriptHost, ScriptHostError, host_environment
from nauto.server.settings import ServerSettings
from tests.server.test_live import _Worker, make_client, send

SHOP = textwrap.dedent(
    '''
    """Shop tasks."""
    import nauto

    @nauto.task
    def buy(page: nauto.Page, sku: str, qty: int = 1) -> dict:
        """Buy something."""
        page.goto("https://shop.example/" + sku)
        return {"sku": sku, "qty": qty}

    @nauto.task(retries=1)
    def browse(page):
        page.goto("https://shop.example/")
    '''
)
TOKEN = "a-long-random-access-token"

FAKE_HOST = textwrap.dedent(
    r'''
    """Speaks the script host protocol with canned messages (no browser)."""
    import base64, json, os, sys
    spec = json.loads(sys.stdin.read())
    mode = spec.get("mode", "ok")
    out = sys.stdout

    def send(message):
        out.write(json.dumps(message) + "\n")
        out.flush()

    if mode == "error":
        send({"type": "error", "message": "shop.py:3: NameError: name 'x' is not defined"})
        sys.exit(1)
    if mode == "crash":
        print("Traceback: the host died", file=sys.stderr)
        sys.exit(3)
    if mode == "hang":
        import time
        time.sleep(60)
    print("not json at all")
    send({"type": "log", "level": "warning", "message": "loading " + spec["task"]})
    send({"type": "log", "level": "nonsense", "message": "env " + ",".join(sorted(os.environ))})
    stamp = "2026-12-11T12:00:00+00:00"
    jobs = []
    for job in spec["jobs"]:
        jid, name = job["id"], job["name"]
        send({"type": "event", "event": {"kind": "job_started", "job_id": jid, "job": "spoofed",
              "ts": 1.0, "attempt": 1, "workflows": [spec["task"]]}})
        send({"type": "event", "event": {"kind": "log", "job_id": jid, "job": name,
              "level": "info", "message": "x" * 50000}})
        send({"type": "event", "event": {"kind": "job_started", "job_id": "f" * 32, "job": "?"}})
        send({"type": "event", "event": {"kind": "shutdown", "job_id": jid, "job": name}})
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0frame").decode()
        send({"type": "frame", "job_id": jid, "job": name, "ts": 2.0, "data": jpeg})
        gif = base64.b64encode(b"GIF89a").decode()
        send({"type": "frame", "job_id": jid, "job": name, "data": gif})
        send({"type": "event", "event": {"kind": "job_finished", "job_id": jid, "job": name,
              "status": "passed", "duration_ms": 3.0, "attempts": 1, "error": None}})
        jobs.append({"job_id": jid, "name": name, "status": "passed", "started_at": stamp,
                     "finished_at": stamp, "value": {"inputs": job["inputs"]}})
    if mode == "foreign":
        jobs.append({"job_id": "e" * 32, "name": "extra", "status": "passed",
                     "started_at": stamp, "finished_at": stamp})
    send({"type": "report", "report": {"started_at": stamp, "finished_at": stamp,
          "duration_ms": 5, "jobs": jobs}})
    '''
)


@pytest.fixture
def connection() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis()


@pytest.fixture
def scripts(tmp_path: Path) -> Path:
    return tmp_path / "scripts"


@pytest.fixture
def client(connection: fakeredis.FakeRedis, scripts: Path) -> Iterator[FlaskClient]:
    with make_client(connection, scripts) as client:
        yield client


@pytest.fixture
def fake_host(tmp_path: Path) -> list[str]:
    path = tmp_path / "fake_host.py"
    path.write_text(FAKE_HOST, encoding="utf-8")
    return [sys.executable, str(path)]


# ---------------------------------------------------------------- library and validation
def test_python_scripts_in_the_library(client: FlaskClient, scripts: Path) -> None:
    created = send(client, "PUT", "/api/scripts/shop", {"format": "python", "source": SHOP})
    assert created.status_code == 201, created.get_json()
    assert (scripts / "shop.py").read_text(encoding="utf-8") == SHOP
    listed = {s["id"]: s for s in client.get("/api/scripts").get_json()["data"]}
    shop = listed["shop"]
    assert (shop["format"], shop["description"], shop["workflows"]) == ("python", "Shop tasks.", [])
    assert [task["name"] for task in shop["tasks"]] == ["buy", "browse"]
    assert shop["tasks"][0]["params"] == [
        {"name": "sku", "annotation": "str", "default": None, "required": True},
        {"name": "qty", "annotation": "int", "default": "1", "required": False},
    ]
    assert shop["tasks"][1]["retries"] == 1
    detail = client.get("/api/scripts/shop").get_json()["data"]
    assert detail["source"] == SHOP


def test_validating_python_never_runs_it(client: FlaskClient, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    source = f"open({str(marker)!r}, 'w')\nimport nauto\n@nauto.task\ndef t(page): ...\n"
    checked = send(client, "POST", "/api/scripts/validate", {"source": source})
    assert checked.status_code == 200
    assert [task["name"] for task in checked.get_json()["data"]["tasks"]] == ["t"]
    assert not marker.exists()
    broken = send(client, "POST", "/api/scripts/validate", {"source": "def t(:\n", "name": "x"})
    assert broken.status_code == 400
    assert (broken.get_json()["line"], broken.get_json()["message"].startswith("x.py:1")) == (
        1,
        True,
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"variables": {"qty": "2"}}, "needs a value for sku"),
        ({"variables": {"sku": "A1", "colour": "red"}}, "no input named 'colour'"),
        ({"rows": [{"sku": "A1"}, {"qty": "3"}]}, "needs a value for sku"),
        ({"task": "nope"}, "no task named 'nope'"),
    ],
)
def test_python_runs_check_inputs_first(
    client: FlaskClient, body: dict[str, Any], message: str
) -> None:
    request = {"script": {"source": SHOP, "name": "shop"}, "task": "buy", **body}
    response = send(client, "POST", "/api/run", request)
    assert response.status_code == 400
    assert message in response.get_json()["message"]


def test_a_script_with_several_tasks_needs_a_choice(client: FlaskClient) -> None:
    response = send(client, "POST", "/api/run", {"script": {"source": SHOP, "name": "shop"}})
    assert "several tasks (buy, browse)" in response.get_json()["message"]


# ---------------------------------------------------------------- script host protocol
def _spec(**extra: Any) -> dict[str, Any]:
    jobs = [{"id": "a" * 32, "name": "buy[1]", "inputs": {"sku": "A1"}}]
    return {"task": "buy", "jobs": jobs, "config": {}, **extra}


def test_script_host_relays_valid_messages_only(fake_host: list[str], tmp_path: Path) -> None:
    events: list[RunEvent] = []
    logs: list[tuple[str, str]] = []
    environment = host_environment(
        {"PATH": "x", "NAUTO_REDIS_URL": "redis://:pw@redis", "NAUTO_SECRET_SHOP": "s3"}
    )
    environment["SYSTEMROOT"] = __import__("os").environ.get("SYSTEMROOT", "")
    host = ScriptHost(cwd=tmp_path, command=fake_host, environment=environment)
    report = host.run(
        _spec(), on_event=events.append, on_log=lambda level, text: logs.append((level, text))
    )
    assert report.jobs[0].value == {"inputs": {"sku": "A1"}}
    assert logs[0] == ("warning", "loading buy")
    level, env_line = logs[1]
    assert level == "info", "unknown levels become info"
    assert "NAUTO_SECRET_SHOP" in env_line
    assert "NAUTO_REDIS_URL" not in env_line, "the host never sees worker credentials"
    kinds = [event.kind for event in events]
    assert kinds == ["job_started", "log", "frame", "job_finished"], "unknown jobs/kinds dropped"
    assert {event.job for event in events} == {"buy[1]"}, "job names come from the spec"
    assert len(str(events[1].data["message"])) == hosting.MAX_TEXT
    assert events[2].frame == b"\xff\xd8\xff\xe0frame", "only JPEG frames are accepted"


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("error", "NameError: name 'x' is not defined"),
        ("crash", "exit code 3"),
        ("foreign", "jobs it was not given"),
    ],
)
def test_script_host_failures(
    fake_host: list[str], tmp_path: Path, mode: str, message: str
) -> None:
    host = ScriptHost(cwd=tmp_path, command=fake_host)
    with pytest.raises(ScriptHostError, match=message):
        host.run(_spec(mode=mode), on_event=lambda event: None, on_log=lambda *args: None)


def test_script_host_is_killed_after_its_timeout(fake_host: list[str], tmp_path: Path) -> None:
    host = ScriptHost(cwd=tmp_path, command=fake_host)
    with pytest.raises(ScriptHostError, match="did not finish within 1s"):
        host.run(_spec(mode="hang"), on_event=lambda e: None, on_log=lambda *a: None, timeout=1)


# ---------------------------------------------------------------- end to end (fake host)
def test_python_task_end_to_end(
    client: FlaskClient,
    connection: fakeredis.FakeRedis,
    scripts: Path,
    fake_host: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NAUTO_SCRIPTS_DIR", str(scripts))
    monkeypatch.setattr(hosting, "host_command", lambda: fake_host)
    body = {
        "script": {"source": SHOP, "name": "shop"},
        "task": "buy",
        "variables": {"qty": "2"},
        "rows": [{"sku": "A1"}, {"sku": "B2"}],
    }
    response = send(client, "POST", "/api/run", body)
    assert response.status_code == 202, response.get_json()
    task_id = response.get_json()["data"]["task_id"]
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    _Worker([queue], connection=connection, serializer=JSONSerializer).work(burst=True)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "passed", task
    assert task["title"] == "shop, buy (2 rows)"
    assert [job["name"] for job in task["jobs"]] == ["buy[1]", "buy[2]"]
    assert all(job["steps_total"] is None for job in task["jobs"]), "a task's steps are unknown"
    assert [row["value"] for row in task["result"]["rows"]] == [
        {"inputs": {"qty": "2", "sku": "A1"}},
        {"inputs": {"qty": "2", "sku": "B2"}},
    ]
    assert task["result"]["kind"] == "python"
    events = client.get(f"/api/tasks/{task_id}/events").get_json()["data"]["events"]
    messages = [event.get("message", "") for event in events if event["kind"] == "log"]
    assert "loading buy" in messages
    job_id = task["jobs"][0]["id"]
    assert client.get(f"/api/tasks/{task_id}/frames/{job_id}").data.startswith(b"\xff\xd8\xff")


def test_stored_python_scripts_run_by_id(
    client: FlaskClient,
    connection: fakeredis.FakeRedis,
    scripts: Path,
    fake_host: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert send(client, "PUT", "/api/scripts/shop", {"source": SHOP}).status_code == 201
    monkeypatch.setenv("NAUTO_SCRIPTS_DIR", str(scripts))
    monkeypatch.setattr(hosting, "host_command", lambda: fake_host)
    body = {"script_id": "shop", "task": "browse"}
    task_id = send(client, "POST", "/api/run", body).get_json()["data"]["task_id"]
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    _Worker([queue], connection=connection, serializer=JSONSerializer).work(burst=True)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "passed", task


def test_script_load_errors_are_reported(
    client: FlaskClient,
    connection: fakeredis.FakeRedis,
    scripts: Path,
    fake_host: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NAUTO_SCRIPTS_DIR", str(scripts))
    monkeypatch.setattr(hosting, "host_command", lambda: [*fake_host, "error"])
    monkeypatch.setattr(
        "nauto.server.tasks.ScriptHost",
        lambda **kwargs: _ErrorHost(ScriptHost(**kwargs)),
    )
    body = {"script": {"source": SHOP, "name": "shop"}, "task": "browse"}
    task_id = send(client, "POST", "/api/run", body).get_json()["data"]["task_id"]
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    _Worker([queue], connection=connection, serializer=JSONSerializer).work(burst=True)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "error"
    assert "NameError" in task["error"]
    assert task["jobs"][0]["status"] == "error", "jobs that never ran are closed"


class _ErrorHost:
    def __init__(self, inner: ScriptHost) -> None:
        self._inner = inner

    def run(self, spec: dict[str, Any], **kwargs: Any) -> Any:
        return self._inner.run({**spec, "mode": "error"}, **kwargs)


# ---------------------------------------------------------------- reference
def test_python_reference(client: FlaskClient) -> None:
    reference = client.get("/api/reference").get_json()["data"]["python"]
    classes = {cls["name"]: cls for cls in reference["classes"]}
    assert set(classes) == {"Page", "Element", "Frame", "Browser"}
    click = next(m for m in classes["Page"]["members"] if m["name"] == "click")
    assert click["signature"].startswith("(selector: str, *, button: MouseButton = 'left'")
    assert click["snippet"] == '"selector"'
    assert "the element matching" in click["doc"]
    fill = next(m for m in classes["Page"]["members"] if m["name"] == "fill")
    assert fill["snippet"] == '"selector", "value"'
    url = next(m for m in classes["Page"]["members"] if m["name"] == "url")
    assert (url["kind"], url["signature"]) == ("property", " -> str")
    functions = {function["name"] for function in reference["functions"]}
    assert {"nauto.task", "nauto.log", "nauto.secret", "nauto.each"} <= functions
    assert "nauto.TimeoutError" in {error["name"] for error in reference["errors"]}


# ---------------------------------------------------------------- access control
@pytest.fixture
def locked(
    connection: fakeredis.FakeRedis, scripts: Path, monkeypatch: pytest.MonkeyPatch
) -> FlaskClient:
    monkeypatch.setattr(app_module, "_SIGN_IN_DELAY", 0)
    return make_client(connection, scripts, api_token=TOKEN)


def test_the_api_needs_the_token(locked: FlaskClient) -> None:
    assert locked.get("/api/health").status_code in (200, 503), "health stays open"
    denied = locked.get("/api/scripts")
    assert denied.status_code == 401
    assert denied.get_json()["auth"] == "required"
    assert send(locked, "POST", "/api/run", {"script": {"source": SHOP}}).status_code == 401
    assert locked.get("/api/scripts", headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = locked.get("/api/scripts", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200
    assert locked.get("/api/session").get_json()["data"] == {
        "required": True,
        "authenticated": False,
    }


def test_signing_in_sets_a_strict_http_only_cookie(locked: FlaskClient) -> None:
    wrong = send(locked, "POST", "/api/session", {"token": "guess"})
    assert wrong.status_code == 401
    signed_in = send(locked, "POST", "/api/session", {"token": TOKEN})
    assert signed_in.status_code == 200
    cookie = signed_in.headers["Set-Cookie"]
    assert "nauto_session=" in cookie
    assert TOKEN not in cookie, "the cookie holds a derived value, not the token"
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    assert locked.get("/api/scripts").status_code == 200
    assert locked.get("/api/config").get_json()["data"]["auth"] is True
    assert locked.delete("/api/session").status_code == 200
    assert locked.get("/api/scripts").status_code == 401


def test_sign_in_needs_json(locked: FlaskClient) -> None:
    form = locked.post("/api/session", data={"token": TOKEN})
    assert form.status_code == 415, "cross-site form posts cannot sign in"


def test_weak_tokens_are_refused() -> None:
    with pytest.raises(ConfigError, match="16 random characters"):
        ServerSettings.from_env({"NAUTO_API_TOKEN": "short"})


def test_serve_refuses_open_hosts_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NAUTO_API_TOKEN", raising=False)
    started: list[str] = []
    monkeypatch.setattr(server_cli, "waitress_serve", lambda app, **kw: started.append(kw["host"]))
    monkeypatch.setattr(server_cli, "create_app", lambda settings: object())
    with pytest.raises(ConfigError, match="without NAUTO_API_TOKEN"):
        server_cli.serve(host="0.0.0.0", port=5000)
    server_cli.serve(host="127.0.0.1", port=5000)
    monkeypatch.setenv("NAUTO_API_TOKEN", TOKEN)
    server_cli.serve(host="0.0.0.0", port=5000)
    assert started == ["127.0.0.1", "0.0.0.0"]


def test_submit_client_against_the_api(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``nauto submit`` sends the script as an unsaved Python run."""
    from nauto import client as nauto_client

    sent: list[tuple[str, str, Any]] = []

    def fake_request(self: Any, method: str, path: str, body: object = None) -> Any:
        sent.append((method, path, body))
        response = send(client, method, path, body) if body is not None else client.get(path)
        return response.get_json()

    monkeypatch.setattr(nauto_client.Client, "request", fake_request)
    script = tmp_path / "Shop Tasks.py"
    script.write_text(SHOP, encoding="utf-8")
    code = nauto_client.submit_script(
        script, server="http://127.0.0.1:5000", task="buy", inputs={"sku": "A1"}, follow=False
    )
    assert code == 0
    method, path, body = sent[0]
    assert (method, path) == ("POST", "/api/run")
    assert body["script"]["name"] == "shop-tasks"
    assert body["task"] == "buy"
    assert json.loads(json.dumps(body))["variables"] == {"sku": "A1"}
