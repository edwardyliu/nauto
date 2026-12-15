from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest
import redis
from flask import Flask
from flask.testing import FlaskClient
from rq import Queue
from rq.job import Job as QueueJob
from rq.serializers import JSONSerializer

from nauto.server import create_app
from nauto.server.catalog import Catalog
from nauto.server.settings import ServerSettings

ROW = {"usrId": "ann", "env": "TEST", "name": "TEST LUT", "lut": ""}


@pytest.fixture
def queue() -> Queue:
    return Queue("nauto", connection=fakeredis.FakeRedis(), serializer=JSONSerializer)


def make_app(queue: Queue, **settings: Any) -> Flask:
    return create_app(
        ServerSettings(trusted_hosts=("localhost",), **settings),
        queue=queue,
        catalog=Catalog.load(internal_envs=("DELTA",)),
    )


@pytest.fixture
def client(queue: Queue) -> Iterator[FlaskClient]:
    with make_app(queue).test_client() as client:
        yield client


def post(client: FlaskClient, path: str, body: object) -> Any:
    return client.post(path, data=json.dumps(body), content_type="application/json")


def test_keys_hide_internal_workflows(client: FlaskClient) -> None:
    response = client.get("/api/keys")
    assert response.status_code == 200
    keys = response.get_json()
    assert {"env": "TEST", "name": "TEST ALL"} in keys
    assert all(key["env"] != "DELTA" for key in keys)
    assert keys == sorted(keys, key=lambda key: (key["env"], key["name"]))


def test_submit_job_queues_json_task(client: FlaskClient, queue: Queue) -> None:
    response = post(client, "/api/job", {"receipt": "ann@example.com", "data": [ROW]})
    assert response.status_code == 202
    task_id = response.get_json()["data"]["job_id"]
    job = QueueJob.fetch(task_id, connection=queue.connection, serializer=JSONSerializer)
    assert job.func_name == "nauto.server.tasks.run_job_task"
    payload, queued_id = job.args
    assert queued_id == task_id
    assert payload["data"][0]["lut"] == {}
    status = client.get(f"/api/job/{task_id}").get_json()
    assert status["data"]["job_status"] == "queued"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"receipt": "not-an-email", "data": [ROW]}, "receipt"),
        ({"receipt": "a@example.com\r\nBcc: x@evil.test", "data": [ROW]}, "receipt"),
        ({"receipt": "a@example.com", "data": []}, "data"),
        ({"receipt": "a@example.com"}, "data"),
        ({"receipt": "a@example.com", "data": [{**ROW, "lut": "{bad json"}]}, "not valid JSON"),
        (
            {"receipt": "a@example.com", "data": [{**ROW, "lut": {"bad key": "x"}}]},
            "invalid dictionary key",
        ),
        (
            {"receipt": "a@example.com", "data": [{**ROW, "lut": {"k": {"nested": 1}}}]},
            "string or number",
        ),
        (
            {"receipt": "a@example.com", "data": [{**ROW, "name": "NOT IN CATALOG"}]},
            "nothing to run",
        ),
    ],
)
def test_invalid_requests(client: FlaskClient, body: object, message: str) -> None:
    response = post(client, "/api/job", body)
    assert response.status_code == 400
    assert message in response.get_json()["message"]


def test_dictionary_formats(client: FlaskClient, queue: Queue) -> None:
    rows = [
        {**ROW, "lut": '{"url": "https://example.com", "n": 3}'},
        {**ROW, "usrId": "bob", "lut": "a=1; b = two"},
        {**ROW, "usrId": "cid", "lut": {"flag": True}},
    ]
    response = post(client, "/api/job", {"receipt": "ann@example.com", "data": rows})
    assert response.status_code == 202
    (payload, _) = queue.jobs[0].args
    assert [row["lut"] for row in payload["data"]] == [
        {"url": "https://example.com", "n": "3"},
        {"a": "1", "b": "two"},
        {"flag": "true"},
    ]


def test_scan_requires_names_for_rows_without_order_ids(client: FlaskClient) -> None:
    response = post(client, "/api/scan", {"receipt": "a@example.com", "data": [{"usrId": "ann"}]})
    assert response.status_code == 400
    assert "need both usrId and name" in response.get_json()["message"]
    ok = post(client, "/api/scan", {"receipt": "a@example.com", "data": [{"orderId": "42"}]})
    assert ok.status_code == 202


def test_transport_hardening(queue: Queue) -> None:
    app = make_app(
        queue, max_rows=2, max_request_bytes=2_048, allowed_recipient_domains="example.com"
    )
    client = app.test_client()
    body = {"receipt": "ann@example.com", "data": [ROW]}
    assert (
        client.post("/api/job", data=json.dumps(body), content_type="text/plain").status_code == 415
    )
    too_big = {"receipt": "ann@example.com", "data": [ROW], "pad": "x" * 4_000}
    assert post(client, "/api/job", too_big).status_code == 413
    assert post(client, "/api/job", {**body, "data": [ROW] * 3}).status_code == 400
    elsewhere = post(client, "/api/job", {**body, "receipt": "ann@evil.test"})
    assert elsewhere.status_code == 400
    assert "email domain" in elsewhere.get_json()["message"]
    rebinding = client.get("/api/keys", headers={"Host": "attacker.example"})
    assert rebinding.status_code == 400


def test_security_headers_and_no_cors(client: FlaskClient) -> None:
    response = client.get("/api/keys", headers={"Origin": "https://evil.example"})
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-store"
    assert "Access-Control-Allow-Origin" not in response.headers


def test_status_of_unknown_tasks(client: FlaskClient) -> None:
    assert client.get("/api/job/" + "0" * 32).status_code == 404
    assert client.get("/api/job/../../etc").status_code == 404
    assert client.get("/api/job/not-a-task-id").status_code == 404
    assert client.delete("/api/keys").status_code == 405


def test_health(client: FlaskClient) -> None:
    assert client.get("/api/health").get_json() == {"status": "ok"}


def test_ui_is_served_safely(queue: Queue, tmp_path: Path) -> None:
    ui = tmp_path / "dist"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<html>nauto ui</html>", encoding="utf-8")
    (ui / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    client = make_app(queue, ui_dir=ui).test_client()

    def fetch(path: str) -> tuple[int, bytes]:
        with client.get(path) as response:  # file responses must be closed
            return response.status_code, response.get_data()

    def caching(path: str) -> str | None:
        with client.get(path) as response:
            return response.headers.get("Cache-Control")

    assert fetch("/") == (200, b"<html>nauto ui</html>")
    assert caching("/") == "no-cache"
    assert caching("/assets/app.js") == "public, max-age=31536000, immutable"
    assert fetch("/assets/app.js")[0] == 200
    assert fetch("/../secret.txt")[0] == 404
    assert fetch("/%2e%2e/secret.txt")[0] == 404
    assert fetch("/api/keys")[0] == 200


def test_queue_outage_is_reported_as_json(queue: Queue) -> None:
    class DownRedis(fakeredis.FakeRedis):
        def execute_command(self, *args: Any, **kwargs: Any) -> Any:
            raise redis.exceptions.ConnectionError("connection refused")

    client = make_app(
        Queue("nauto", connection=DownRedis(), serializer=JSONSerializer)
    ).test_client()
    response = post(client, "/api/job", {"receipt": "ann@example.com", "data": [ROW]})
    assert response.status_code == 503
    assert response.get_json()["message"] == "the job queue is unavailable; try again later"
    assert client.get("/api/job/" + "a" * 32).status_code == 503
    assert client.get("/api/health").status_code == 503
