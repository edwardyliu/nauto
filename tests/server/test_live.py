"""Live task tracking, script editing and direct runs (API + worker, browser faked)."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from flask.testing import FlaskClient
from redis.exceptions import ConnectionError as RedisConnectionError
from rq import Queue, SimpleWorker
from rq.job import Job as QueueJob
from rq.job import JobStatus
from rq.serializers import JSONSerializer
from rq.timeouts import TimerDeathPenalty

from nauto import Job, Runner
from nauto.events import RunEvent
from nauto.server import create_app, tasks
from nauto.server.catalog import Catalog, CatalogCache
from nauto.server.settings import ServerSettings
from nauto.server.store import TaskPublisher, TaskStore, task_log_handler, task_store
from tests.support import FAKE_JPEG, FakeBackend, FakeDriver

HELLO = json.dumps(
    {
        "description": "Say hello.",
        "steps": [
            {"action": "goto", "url": "https://example.com"},
            {"action": "log", "message": "hello ${who}"},
        ],
    },
    indent=2,
)


def doc(*steps: Mapping[str, object], **fields: object) -> str:
    """A JSON workflow document."""
    return json.dumps({**fields, "steps": list(steps)})


RELOAD = {"action": "reload"}


class _Worker(SimpleWorker):
    death_penalty_class = TimerDeathPenalty


@pytest.fixture
def connection() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis()


@pytest.fixture
def scripts(tmp_path: Path) -> Path:
    return tmp_path / "scripts"


def make_client(
    connection: fakeredis.FakeRedis, scripts_dir: Path | None, **settings: Any
) -> FlaskClient:
    server = ServerSettings(trusted_hosts=("localhost",), scripts_dir=scripts_dir, **settings)
    cache = CatalogCache(internal_envs=("DELTA",), scripts_dir=scripts_dir, interval=0)
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    return create_app(server, queue=queue, catalog=cache).test_client()


@pytest.fixture
def client(connection: fakeredis.FakeRedis, scripts: Path) -> Iterator[FlaskClient]:
    with make_client(connection, scripts) as client:
        yield client


def send(client: FlaskClient, method: str, path: str, body: object) -> Any:
    return client.open(path, method=method, data=json.dumps(body), content_type="application/json")


def work(
    connection: fakeredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
    scripts: Path | None,
    driver: Callable[[], FakeDriver] = FakeDriver,
) -> None:
    """Run every queued task with a fake browser (no DNS: private-network checks off)."""
    monkeypatch.setenv("NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS", "false")
    if scripts is not None:
        monkeypatch.setenv("NAUTO_SCRIPTS_DIR", str(scripts))
    monkeypatch.setattr(
        "nauto.server.tasks.Runner",
        lambda config, **kwargs: Runner(config, **{**kwargs, "backend": FakeBackend(driver)}),
    )
    monkeypatch.setattr(tasks, "send", lambda message, smtp: False)
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    _Worker([queue], connection=connection, serializer=JSONSerializer).work(burst=True)


# ---------------------------------------------------------------- publisher
def test_publisher_tracks_jobs_events_and_frames(connection: fakeredis.FakeRedis) -> None:
    store = TaskStore(connection, namespace="nauto:test")
    store.create("t" * 32, kind="run", title="demo", jobs=2)
    jobs = [Job.of(*_hello(), name="a"), Job.of(*_hello(), name="b")]
    publisher = TaskPublisher(store, "t" * 32)
    publisher.start(jobs)
    first, second = jobs[0].id, jobs[1].id
    for event in [
        RunEvent("job_started", first, "a", {"attempt": 1, "workflows": ["hello"]}),
        RunEvent("step_started", first, "a", {"workflow": "hello", "step": 0, "action": "goto"}),
        RunEvent("frame", first, "a", frame=b"old"),
        RunEvent("frame", first, "a", frame=FAKE_JPEG),
        RunEvent("step_finished", first, "a", {"step": 0, "status": "passed"}),
        RunEvent("log", first, "a", {"level": "info", "message": "hello ann"}),
        RunEvent("job_finished", first, "a", {"status": "passed", "duration_ms": 5.0}),
        RunEvent("job_started", second, "b", {"attempt": 1}),
        RunEvent("step_finished", second, "b", {"step": 0, "status": "failed", "error": "boom"}),
        RunEvent("job_finished", second, "b", {"status": "failed", "error": "boom"}),
    ]:
        publisher.handle(event)
    publisher.note("warning", "something odd")
    publisher.finish("failed", result={"passed": 1, "failed": 1}, emailed=False)

    record = store.get("t" * 32)
    assert record is not None
    assert record["status"] == "failed"
    assert (record["jobs_total"], record["jobs_done"]) == (2, 2)
    assert (record["jobs_passed"], record["jobs_failed"]) == (1, 1)
    assert record["result"] == {"passed": 1, "failed": 1}
    assert record["title"] == "demo", "the API's fields survive"
    by_name = {job["name"]: job for job in store.jobs("t" * 32)}
    assert by_name["a"]["status"] == "passed"
    assert by_name["a"]["frame"] is True
    assert by_name["a"]["steps_total"] == 2
    assert (by_name["b"]["status"], by_name["b"]["error"]) == ("failed", "boom")
    assert store.frame("t" * 32, first) == FAKE_JPEG, "newest frame wins"
    events, cursor = store.events("t" * 32)
    kinds = [event["kind"] for event in events]
    assert "step_started" not in kinds, "progress lives in the jobs hash"
    assert "frame" not in kinds
    assert kinds.count("job_finished") == 2
    assert events[-1] == {**events[-1], "kind": "log", "level": "warning", "source": "worker"}
    more, same = store.events("t" * 32, after=cursor)
    assert (more, same) == ([], cursor)
    assert 0 < connection.ttl(store.task_key("t" * 32)) <= 86_400


def _hello() -> list[Any]:
    from nauto.server.catalog import parse_script

    return parse_script(HELLO, format="json", name="hello")


def test_interrupted_tasks_close_their_jobs(connection: fakeredis.FakeRedis) -> None:
    store = TaskStore(connection)
    jobs = [Job.of(*_hello(), name="a"), Job.of(*_hello(), name="b")]
    publisher = TaskPublisher(store, "i" * 32)
    publisher.start(jobs)
    publisher.handle(RunEvent("job_started", jobs[0].id, "a", {"attempt": 1}))
    publisher.finish("error", error="JobTimeoutException: task exceeded 3600 s")
    states = {job["name"]: (job["status"], job["error"]) for job in store.jobs("i" * 32)}
    reason = "JobTimeoutException: task exceeded 3600 s"
    assert states == {"a": ("error", reason), "b": ("error", reason)}


def test_publisher_survives_redis_outages() -> None:
    class Down(fakeredis.FakeRedis):
        def execute_command(self, *args: Any, **kwargs: Any) -> Any:
            raise RedisConnectionError("down")

    publisher = TaskPublisher(TaskStore(Down()), "x" * 32)
    publisher.start([Job.of(*_hello())])
    publisher.handle(RunEvent("job_started", "j", "job"))
    publisher.finish("passed")  # must neither raise nor hang


def test_worker_warnings_reach_the_task_log(connection: fakeredis.FakeRedis) -> None:
    store = TaskStore(connection)
    publisher = TaskPublisher(store, "w" * 32)
    publisher.start([])
    handler = task_log_handler(publisher)
    logger = logging.getLogger("nauto")
    logger.addHandler(handler)
    try:
        logging.getLogger("nauto.runner").warning("job x: browser crashed; retrying")
        logging.getLogger("nauto.runner").info("too chatty")
        logging.getLogger("nauto.script").warning("already a log event")
    finally:
        logger.removeHandler(handler)
    publisher.finish("passed")
    events, _ = store.events("w" * 32)
    assert [event["message"] for event in events] == ["job x: browser crashed; retrying"]


# ---------------------------------------------------------------- tasks API
def test_task_list_detail_events_and_frames(
    client: FlaskClient, connection: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = send(
        client,
        "POST",
        "/api/run",
        {
            "workflow": {"env": "TEST", "name": "TEST PRINTF"},
            "rows": [{"who": "ann"}, {"who": "bob"}],
        },
    )
    assert response.status_code == 202, response.get_json()
    task_id = response.get_json()["data"]["task_id"]
    listed = client.get("/api/tasks").get_json()["data"]
    assert listed[0]["id"] == task_id
    assert (listed[0]["status"], listed[0]["kind"], listed[0]["jobs_total"]) == ("queued", "run", 2)
    assert listed[0]["title"] == "TEST/TEST PRINTF (2 rows)"

    work(connection, monkeypatch, None)

    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "passed", task
    assert [job["status"] for job in task["jobs"]] == ["passed", "passed"]
    assert task["result"]["passed"] == 2
    job_id = task["jobs"][0]["id"]
    assert task["jobs"][0]["frame"] is True, "final live-view frame"
    with client.get(f"/api/tasks/{task_id}/frames/{job_id}") as frame:
        assert frame.status_code == 200
        assert frame.mimetype == "image/jpeg"
        assert frame.get_data() == FAKE_JPEG
        assert frame.headers["Cache-Control"] == "no-store"
    page = client.get(f"/api/tasks/{task_id}/events?limit=3").get_json()["data"]
    assert len(page["events"]) == 3
    rest = client.get(f"/api/tasks/{task_id}/events?after={page['next']}").get_json()["data"]
    assert {e["id"] for e in page["events"]}.isdisjoint(e["id"] for e in rest["events"])
    printed = [e["message"] for e in page["events"] + rest["events"] if e["kind"] == "log"]
    assert any("I am Hyper!" in message for message in printed)


@pytest.mark.parametrize(
    "path",
    [
        "/api/tasks/" + "0" * 32,
        "/api/tasks/not-a-task",
        "/api/tasks/" + "0" * 32 + "/frames/" + "1" * 32,
        "/api/tasks/" + "0" * 32 + "/frames/..%2f..%2fetc",
    ],
)
def test_unknown_tasks_and_frames(client: FlaskClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_bad_event_cursor(client: FlaskClient) -> None:
    response = client.get("/api/tasks/" + "0" * 32 + "/events?after=$(rm)")
    assert response.status_code == 400
    assert client.get("/api/tasks?limit=abc").status_code == 400


def test_dead_workers_are_reported(client: FlaskClient, connection: fakeredis.FakeRedis) -> None:
    body = {"workflow": {"env": "TEST", "name": "TEST LUT"}}
    task_id = send(client, "POST", "/api/run", body).get_json()["data"]["task_id"]
    job = QueueJob.fetch(task_id, connection=connection, serializer=JSONSerializer)
    job.set_status(JobStatus.FAILED)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "error"
    assert "stopped" in task["error"]
    store = task_store(connection, ServerSettings())
    assert store.get(task_id)["status"] == "error", "persisted"  # type: ignore[index]


def test_lost_tasks_are_reported(client: FlaskClient, connection: fakeredis.FakeRedis) -> None:
    store = task_store(connection, ServerSettings())
    store.create("a" * 32, kind="run", title="ghost", jobs=1)
    connection.hset(store.task_key("a" * 32), "created", "1.0")  # long ago, never queued
    task = client.get("/api/tasks/" + "a" * 32).get_json()["data"]
    assert (task["status"], task["error"]) == ("error", "the task is no longer in the queue")


# ---------------------------------------------------------------- scripts API
def test_scripts_are_listed_without_internal_ones(client: FlaskClient) -> None:
    scripts = client.get("/api/scripts").get_json()["data"]
    ids = {script["id"] for script in scripts}
    assert "catalog/TEST/test_printf.json" in ids
    assert not any(script_id.startswith("catalog/DELTA/") for script_id in ids)
    detail = client.get("/api/scripts/catalog/TEST/test_printf.json").get_json()["data"]
    assert detail["editable"] is False
    assert '"TEST PRINTF"' in detail["source"]
    assert client.get("/api/scripts/catalog/DELTA/swap_user.json").status_code == 404
    assert client.get("/api/scripts/catalog/../settings.py").status_code == 404


def test_validate_reports_locations(client: FlaskClient) -> None:
    ok = send(
        client,
        "POST",
        "/api/scripts/validate",
        {"format": "json", "source": HELLO, "name": "hello"},
    )
    assert ok.status_code == 200
    (workflow,) = ok.get_json()["data"]["workflows"]
    assert workflow == {"env": "CUSTOM", "name": "hello", "description": "Say hello.", "steps": 2}
    clik = doc(RELOAD, {"action": "clik", "selector": "#a"})
    bad = send(client, "POST", "/api/scripts/validate", {"format": "json", "source": clik})
    assert bad.status_code == 400
    body = bad.get_json()
    assert "did you mean 'click'" in body["message"]
    assert body["location"] == "steps.1"
    reserved = send(
        client,
        "POST",
        "/api/scripts/validate",
        {"format": "json", "source": doc(RELOAD, name="x", env="DELTA")},
    )
    assert "reserved" in reserved.get_json()["message"]
    xml = send(
        client,
        "POST",
        "/api/scripts/validate",
        {"format": "xml", "source": '<!DOCTYPE x [<!ENTITY a "b">]><workflow/>'},
    )
    assert xml.status_code == 400


def test_create_update_run_and_delete_a_script(
    client: FlaskClient,
    connection: fakeredis.FakeRedis,
    scripts: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = send(client, "PUT", "/api/scripts/hello", {"format": "json", "source": HELLO})
    assert created.status_code == 201, created.get_json()
    assert (scripts / "hello.json").read_text(encoding="utf-8") == HELLO
    assert {"env": "CUSTOM", "name": "hello"} in client.get("/api/keys").get_json()
    updated = send(
        client,
        "PUT",
        "/api/scripts/hello",
        {"format": "xml", "source": '<workflow name="hello"><reload/></workflow>'},
    )
    assert updated.status_code == 200
    assert sorted(path.name for path in scripts.iterdir()) == ["hello.xml"], "format replaced"
    listed = {s["id"]: s for s in client.get("/api/scripts").get_json()["data"]}
    assert listed["hello"]["editable"] is True
    assert listed["hello"]["format"] == "xml"

    run = send(
        client,
        "POST",
        "/api/run",
        {"workflow": {"env": "CUSTOM", "name": "hello"}, "variables": "who=ann"},
    )
    assert run.status_code == 202
    task_id = run.get_json()["data"]["task_id"]
    work(connection, monkeypatch, scripts)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "passed", task

    assert client.delete("/api/scripts/hello").status_code == 200
    assert client.delete("/api/scripts/hello").status_code == 404
    assert {"env": "CUSTOM", "name": "hello"} not in client.get("/api/keys").get_json()


@pytest.mark.parametrize(
    ("script_id", "body", "status", "message"),
    [
        ("Bad Name", {"format": "json", "source": HELLO}, 400, "lowercase"),
        ("x", {"format": "json", "source": doc({"action": "clik"})}, 400, "did you mean"),
        (
            "x",
            {"format": "json", "source": doc(RELOAD, name="TEST PRINTF", env="TEST")},
            409,
            "catalog/TEST",
        ),
        (
            "x",
            {
                "format": "json",
                "source": json.dumps(
                    {
                        "workflows": [
                            {"name": "a", "steps": [RELOAD]},
                            {"name": "b", "steps": [RELOAD]},
                        ]
                    }
                ),
            },
            201,
            "",
        ),
        ("x", {"source": HELLO, "format": "yaml"}, 400, "format"),
        ("x", {"source": "def task(:\n"}, 400, "invalid syntax"),
    ],
)
def test_script_save_rules(
    client: FlaskClient, script_id: str, body: dict[str, str], status: int, message: str
) -> None:
    response = send(client, "PUT", f"/api/scripts/{script_id}", body)
    assert response.status_code == status, response.get_json()
    assert message in response.get_json().get("message", "")


def test_library_conflicts_between_scripts(client: FlaskClient) -> None:
    body = {"format": "json", "source": HELLO}
    assert send(client, "PUT", "/api/scripts/one", body).status_code == 201
    clash = doc(RELOAD, name="one", env="CUSTOM")
    response = send(client, "PUT", "/api/scripts/two", {"format": "json", "source": clash})
    assert response.status_code == 409
    assert "already defined by one" in response.get_json()["message"]


def test_broken_library_files_are_reported_not_fatal(
    connection: fakeredis.FakeRedis, scripts: Path
) -> None:
    scripts.mkdir()
    (scripts / "broken.json").write_text(doc({"action": "clik"}), encoding="utf-8")
    (scripts / "good.json").write_text(HELLO, encoding="utf-8")
    (scripts / "IGNORED NAME.json").write_text(HELLO, encoding="utf-8")
    (scripts / "bad-python.py").write_text("@nauto.task\ndef t(:\n", encoding="utf-8")
    catalog = Catalog.load(internal_envs=("DELTA",), scripts_dir=scripts)
    assert catalog.get("CUSTOM", "good") is not None
    broken = catalog.script("broken")
    assert broken is not None
    assert broken.error is not None
    assert "did you mean" in broken.error
    assert catalog.script("IGNORED NAME") is None
    python = catalog.script("bad-python")
    assert python is not None
    assert python.error is not None
    assert "bad-python.py:2" in python.error


def test_workers_refuse_unsaved_scripts_when_read_only(
    client: FlaskClient, connection: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defence in depth: the worker re-checks what the API allowed."""
    task_id = send(client, "POST", "/api/run", {"script": {"format": "json", "source": HELLO}})
    task_id = task_id.get_json()["data"]["task_id"]
    monkeypatch.delenv("NAUTO_SCRIPTS_DIR", raising=False)
    work(connection, monkeypatch, None)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "error"
    assert task["error"].startswith("PermissionError: running unsaved scripts is disabled")


def test_read_only_service(connection: fakeredis.FakeRedis) -> None:
    client = make_client(connection, None)
    assert client.get("/api/config").get_json()["data"]["editable"] is False
    body = {"format": "json", "source": HELLO}
    assert send(client, "PUT", "/api/scripts/x", body).status_code == 403
    assert client.delete("/api/scripts/x").status_code == 403
    response = send(client, "POST", "/api/run", {"script": body})
    assert response.status_code == 403
    python = {"script": {"source": "import nauto\n@nauto.task\ndef t(page): ...\n"}}
    assert send(client, "POST", "/api/run", python).status_code == 403
    validate = send(client, "POST", "/api/scripts/validate", body)
    assert validate.status_code == 200, "validation is always allowed"


# ---------------------------------------------------------------- direct runs
def test_unsaved_scripts_run_per_row(
    client: FlaskClient,
    connection: fakeredis.FakeRedis,
    scripts: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = {
        "script": {"format": "json", "source": HELLO, "name": "draft"},
        "rows": [{"who": "ann"}, {"who": "bob"}, {"who": "cy"}],
    }
    response = send(client, "POST", "/api/run", body)
    assert response.status_code == 202
    task_id = response.get_json()["data"]["task_id"]
    work(connection, monkeypatch, scripts)
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "passed"
    assert [job["name"] for job in task["jobs"]] == ["draft[1]", "draft[2]", "draft[3]"]
    events = client.get(f"/api/tasks/{task_id}/events").get_json()["data"]["events"]
    hellos = sorted(e["message"] for e in events if e["kind"] == "log" and "hello" in e["message"])
    assert hellos == ["hello ann", "hello bob", "hello cy"]


@pytest.mark.parametrize(
    ("body", "status", "message"),
    [
        ({}, 400, "give one of"),
        (
            {"workflow": {"env": "TEST", "name": "TEST LUT"}, "script": {"source": HELLO}},
            400,
            "give one of",
        ),
        ({"workflow": {"env": "DELTA", "name": "SWAP USER"}}, 400, "no workflow"),
        ({"workflow": {"env": "TEST", "name": "NOPE"}}, 400, "no workflow"),
        ({"script": {"format": "json", "source": "{"}}, 400, "Expecting property name"),
        ({"script": {"source": "def task(:\n"}}, 400, "invalid syntax"),
        ({"script": {"source": "x = 1\n"}}, 400, "defines no task"),
        ({"workflow": {"env": "TEST", "name": "TEST LUT"}, "task": "x"}, 400, "Python scripts"),
        ({"script_id": "nope"}, 400, "no Python script"),
        ({"workflow": {"env": "TEST", "name": "TEST LUT"}, "receipt": "bad"}, 400, "receipt"),
        ({"workflow": {"env": "TEST", "name": "TEST LUT"}, "rows": [{"bad key": "x"}]}, 400, "key"),
    ],
)
def test_invalid_runs(client: FlaskClient, body: object, status: int, message: str) -> None:
    response = send(client, "POST", "/api/run", body)
    assert response.status_code == status
    assert message in response.get_json()["message"]


def test_failed_runs_are_reported(
    client: FlaskClient,
    connection: fakeredis.FakeRedis,
    scripts: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = doc(
        {"action": "goto", "url": "https://example.com"},
        {"action": "click", "selector": "#missing"},
    )
    body = {"script": {"format": "json", "source": steps}}
    task_id = send(client, "POST", "/api/run", body).get_json()["data"]["task_id"]
    work(connection, monkeypatch, scripts, lambda: FakeDriver(fail={"click": -1}))
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert (task["status"], task["jobs_failed"]) == ("failed", 1)
    (job,) = task["jobs"]
    assert job["error"] == "click failed on purpose"
    assert task["result"]["rows"][0]["error"] == "click failed on purpose"


def test_reference_and_config(client: FlaskClient) -> None:
    reference = client.get("/api/reference").get_json()["data"]["workflows"]
    assert client.get("/api/actions").get_json()["data"] == reference
    actions = {action["name"]: action for action in reference["actions"]}
    assert actions["click"]["positional"] == ["selector"]
    fill = {field["name"]: field for field in actions["fill"]["fields"]}
    assert (fill["selector"]["required"], fill["selector"]["templated"]) == (True, True)
    assert fill["value"]["description"] == "New value."
    click = {field["name"]: field for field in actions["click"]["fields"]}
    assert (click["selector"]["required"], click["button"]["default"]) == (False, "left")
    assert {"name": "warn", "target": "log", "preset": {"level": "warning"}} in reference["aliases"]
    config = client.get("/api/config").get_json()["data"]
    assert config == {
        "editable": True,
        "email": False,
        "formats": ["python", "json", "xml", "csv", "tsv"],
        "custom_env": "CUSTOM",
        "max_rows": 500,
        "auth": False,
    }


def test_publisher_heartbeats_while_idle(
    connection: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("nauto.server.store.HEARTBEAT_INTERVAL", 0.05)
    store = TaskStore(connection)
    publisher = TaskPublisher(store, "h" * 32)
    publisher.start([])
    first = store.get("h" * 32)
    assert first is not None
    assert first["heartbeat"] is not None
    time.sleep(0.3)  # no events at all: the thread still beats
    later = store.get("h" * 32)
    assert later is not None
    assert later["heartbeat"] > first["heartbeat"]
    publisher.finish("passed")


def test_silent_workers_are_reported(client: FlaskClient, connection: fakeredis.FakeRedis) -> None:
    body = {"workflow": {"env": "TEST", "name": "TEST LUT"}}
    task_id = send(client, "POST", "/api/run", body).get_json()["data"]["task_id"]
    QueueJob.fetch(task_id, connection=connection, serializer=JSONSerializer).set_status(
        JobStatus.STARTED
    )
    key = task_store(connection, ServerSettings()).task_key(task_id)
    connection.hset(key, mapping={"status": "running", "heartbeat": repr(time.time() - 5)})
    running = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert running["status"] == "running", "a recent heartbeat means the worker is alive"
    jobs_key = task_store(connection, ServerSettings()).jobs_key(task_id)
    connection.hset(jobs_key, "j1", json.dumps({"id": "j1", "status": "running", "error": None}))
    connection.hset(jobs_key, "j2", json.dumps({"id": "j2", "status": "passed", "error": None}))
    connection.hset(key, "heartbeat", repr(time.time() - 120))
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert task["status"] == "error"
    assert task["error"].startswith("the worker stopped responding (no heartbeat for 1")
    jobs = {job["id"]: job for job in task["jobs"]}
    assert (jobs["j1"]["status"], jobs["j2"]["status"]) == ("error", "passed")
    assert jobs["j1"]["error"] == task["error"]


def test_workers_are_listed(client: FlaskClient, connection: fakeredis.FakeRedis) -> None:
    assert client.get("/api/workers").get_json()["data"] == []
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    worker = _Worker([queue], connection=connection, serializer=JSONSerializer)
    worker.register_birth()  # type: ignore[no-untyped-call]
    worker.set_state("busy")
    (listed,) = client.get("/api/workers").get_json()["data"]
    assert (listed["name"], listed["state"]) == (worker.name, "busy")
    assert listed["birth"] is not None
    worker.register_death()  # type: ignore[no-untyped-call]
    assert client.get("/api/workers").get_json()["data"] == []
