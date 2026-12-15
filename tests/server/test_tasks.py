from __future__ import annotations

import json
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from rq import Queue, SimpleWorker
from rq.job import Job as QueueJob
from rq.serializers import JSONSerializer
from rq.timeouts import TimerDeathPenalty

from nauto import Runner
from nauto.errors import ConfigError
from nauto.jobs import Run, WorkflowRun
from nauto.results import JobResult, RunReport, Status, StepResult, WorkflowResult
from nauto.server import create_app, tasks
from nauto.server.catalog import Catalog, CatalogCache
from nauto.server.planning import ReportLine, plan_jobs, plan_scan
from nauto.server.report import build_csv, build_message, csv_safe
from nauto.server.requests import TaskRequest
from nauto.server.settings import ServerSettings, runner_config
from nauto.server.store import task_store
from tests.support import FakeBackend, FakeDriver


def workflow_run(run: Run) -> WorkflowRun:
    assert isinstance(run, WorkflowRun)
    return run


CATALOG = Catalog.load(internal_envs=("DELTA",))


def request(*rows: dict[str, Any]) -> TaskRequest:
    return TaskRequest.model_validate({"receipt": "ops@example.com", "data": list(rows)})


def test_bundled_catalog() -> None:
    assert len(CATALOG) == 10
    assert CATALOG.get("DELTA", "SWAP USER") is not None
    assert {key["name"] for key in CATALOG.public_keys()} == {
        "TEST ALL",
        "TEST EXPECTED CONDITION",
        "TEST KEYBOARD",
        "TEST LUT",
        "TEST MOUSE",
        "TEST PRINTF",
    }


def test_plan_jobs_gives_each_user_an_isolated_session() -> None:
    plan = plan_jobs(
        request(
            {"usrId": "bob", "env": "TEST", "name": "TEST LUT"},
            {"usrId": "ann", "env": "TEST", "name": "TEST MOUSE", "lut": "k=v"},
            {"usrId": "ann", "env": "TEST", "name": "TEST LUT"},
            {"usrId": "ann", "env": "TEST", "name": "MISSING"},
            {"env": "TEST", "name": "TEST LUT"},  # no user: ignored (v1 behaviour)
        ),
        CATALOG,
    )
    assert [job.label for job in plan.jobs] == ["user ann", "user bob"]
    ann = plan.jobs[0]
    assert [run.name for run in ann.runs] == ["SWAP USER", "TEST MOUSE", "TEST LUT"]
    assert workflow_run(ann.runs[1]).variables == {"k": "v", "usrId": "ann"}
    assert [(t.user, t.name) for t in plan.traced] == [
        ("ann", "TEST MOUSE"),
        ("ann", "TEST LUT"),
        ("bob", "TEST LUT"),
    ]
    assert plan.skipped == [ReportLine("ann", "TEST", "MISSING", "skipped", error="not in catalog")]


def test_plan_scan() -> None:
    plan = plan_scan(
        request(
            {"orderId": "o-1"},
            {"usrId": "ann", "name": "widgets"},
            {"usrId": "ann", "name": "gadgets"},
        ),
        CATALOG,
    )
    assert [job.label for job in plan.jobs] == ["order o-1", "user ann"]
    assert workflow_run(plan.jobs[0].runs[0]).variables == {"usrId": "N/A", "orderId": "o-1"}
    assert [run.name for run in plan.jobs[1].runs] == [
        "SWAP USER",
        "FIND ORDER",
        "FIND ORDER",
    ]
    with pytest.raises(ConfigError, match="need both usrId and name"):
        plan_scan(request({"usrId": "ann"}), CATALOG)


def test_report_neutralises_formulas_and_escapes_html(tmp_path: Path) -> None:
    assert csv_safe('=HYPERLINK("http://evil")') == '\'=HYPERLINK("http://evil")'
    assert csv_safe("-1+1") == "'-1+1"
    assert csv_safe("plain") == "plain"
    lines = [
        ReportLine("ann", "TEST", "LUT", "passed", order_id="=cmd|' /C calc'!A0", memos="a, b"),
        ReportLine("<script>alert(1)</script>", "TEST", "X", "failed", error="boom"),
    ]
    rows = build_csv(lines).decode().splitlines()
    assert rows[0] == "usrId,env,name,orderId,memos,status,error"
    assert rows[1] == "ann,TEST,LUT,'=cmd|' /C calc'!A0,\"a, b\",passed,"
    snapshot = tmp_path / "001-page.html"
    snapshot.write_text("<html>snap</html>", encoding="utf-8")
    now = datetime.now(UTC)
    message = build_message(
        sender="nauto@example.com",
        recipient="ops@example.com",
        task_id="task-1",
        opened=now,
        closed=now,
        lines=lines,
        snapshots=[snapshot],
    )
    html_part = message.get_body(("html",))
    assert html_part is not None
    body = html_part.get_content()
    assert "<script>" not in body
    assert "&lt;script&gt;" in body
    names = [part.get_filename() for part in message.iter_attachments()]
    assert names == ["task-1.csv", "001-page.html"]
    assert message["Subject"] == "nauto report: 1/2 passed"
    with pytest.raises(ValueError, match="linefeed or carriage return"):
        build_message(
            sender="nauto@example.com",
            recipient="a@example.com\r\nBcc: evil@example.com",
            task_id="t",
            opened=now,
            closed=now,
            lines=lines,
        )


def test_execute_plan_runs_jobs_and_emails(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[EmailMessage] = []

    def capture(message: EmailMessage, smtp: object) -> bool:
        sent.append(message)
        return True

    monkeypatch.setattr(tasks, "send", capture)
    backend = FakeBackend(driver_factory=lambda: FakeDriver(values={}))
    connection = fakeredis.FakeRedis()
    task = request(
        {"orderId": "o-1"},
        {"usrId": "ann", "env": "TEST", "name": "TEST PRINTF"},
    )
    summary = tasks.execute_plan(
        plan_jobs(task, CATALOG),
        "t1",
        ServerSettings(),
        receipt=task.receipt,
        connection=connection,
        backend=backend,
    )
    assert summary["passed"] == 1
    assert summary["emailed"] is True
    assert summary["rows"][0]["name"] == "TEST PRINTF"
    (message,) = sent
    csv_part = next(message.iter_attachments())
    assert "I am Hyper! my name is Edward Y. Liu!" in csv_part.get_content()
    record = task_store(connection, ServerSettings()).get("t1")
    assert record is not None
    assert (record["status"], record["jobs_done"], record["emailed"]) == ("passed", 1, True)
    assert record["result"]["rows"][0]["name"] == "TEST PRINTF"


def test_tasks_without_receipt_are_not_emailed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "send", lambda message, smtp: pytest.fail("no email expected"))
    task = TaskRequest.model_validate(
        {"data": [{"usrId": "ann", "env": "TEST", "name": "TEST PRINTF"}]}
    )
    summary = tasks.execute_plan(
        plan_jobs(task, CATALOG),
        "t2",
        ServerSettings(),
        connection=fakeredis.FakeRedis(),
        backend=FakeBackend(),
    )
    assert (summary["passed"], summary["emailed"]) == (1, False)


def test_api_queue_worker_round_trip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """POST -> Redis (JSON) -> worker -> task -> GET status, with the browser faked."""
    connection = fakeredis.FakeRedis()
    queue = Queue("nauto", connection=connection, serializer=JSONSerializer)
    app = create_app(ServerSettings(trusted_hosts=("localhost",)), queue=queue, catalog=CATALOG)
    client = app.test_client()
    monkeypatch.setattr(
        "nauto.server.tasks.Runner",
        lambda config, **kwargs: Runner(config, **{**kwargs, "backend": FakeBackend()}),
    )
    monkeypatch.setattr(tasks, "send", lambda message, smtp: False)
    response = client.post(
        "/api/job",
        data=json.dumps(
            {
                "receipt": "ops@example.com",
                "data": [{"usrId": "ann", "env": "TEST", "name": "TEST LUT"}],
            }
        ),
        content_type="application/json",
    )
    task_id = response.get_json()["data"]["job_id"]

    class Worker(SimpleWorker):
        death_penalty_class = TimerDeathPenalty

    Worker([queue], connection=connection, serializer=JSONSerializer).work(burst=True)
    status = client.get(f"/api/job/{task_id}").get_json()["data"]
    assert status["job_status"] == "finished", QueueJob.fetch(
        task_id, connection=connection, serializer=JSONSerializer
    ).latest_result()
    assert status["job_result"]["passed"] == 1
    assert status["job_result"]["rows"][0]["usrId"] == "ann"
    task = client.get(f"/api/tasks/{task_id}").get_json()["data"]
    assert (task["status"], task["kind"], task["jobs_passed"]) == ("passed", "job", 1)
    assert [job["status"] for job in task["jobs"]] == ["passed"]
    events = client.get(f"/api/tasks/{task_id}/events").get_json()["data"]["events"]
    kinds = [event["kind"] for event in events]
    assert (kinds[0], kinds[-1]) == ("log", "log"), "worker notes frame the run"
    assert "job_finished" in kinds


def test_settings_from_env() -> None:
    settings = ServerSettings.from_env(
        {
            "NAUTO_REDIS_URL": "redis://:hunter2@redis:6379/0",
            "NAUTO_TRUSTED_HOSTS": "nauto.example.com, localhost",
            "NAUTO_ALLOWED_RECIPIENT_DOMAINS": "@Example.com",
            "NAUTO_SMTP_HOST": "smtp.example.com",
            "NAUTO_SMTP_PASSWORD": "mail-secret",
            "NAUTO_CONCURRENCY": "8",  # a runner setting: ignored here
        }
    )
    assert settings.trusted_hosts == ("nauto.example.com", "localhost")
    assert settings.allowed_recipient_domains == ("example.com",)
    assert settings.smtp.host == "smtp.example.com"
    assert "hunter2" not in repr(settings)
    assert "mail-secret" not in repr(settings)


def test_service_blocks_private_networks_unless_opted_out() -> None:
    assert runner_config({}).network.block_private_networks is True
    opted_out = runner_config({"NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS": "false"})
    assert opted_out.network.block_private_networks is False


def test_report_explains_rows_skipped_after_an_earlier_failure() -> None:
    plan = plan_jobs(request({"usrId": "ann", "env": "TEST", "name": "TEST LUT"}), CATALOG)
    now = datetime.now(UTC)
    blocked = StepResult(index=0, action="goto", status=Status.FAILED, error="host 'x' is blocked")
    job = JobResult(
        job_id="j",
        name="user ann",
        status=Status.FAILED,
        started_at=now,
        finished_at=now,
        workflows=(
            WorkflowResult(name="SWAP USER", env="DELTA", status=Status.FAILED, steps=(blocked,)),
            WorkflowResult(name="TEST LUT", env="TEST", status=Status.SKIPPED),
        ),
    )
    report = RunReport(started_at=now, finished_at=now, duration_ms=1, jobs=(job,))
    (line,) = plan.report(report)
    assert line.status == "skipped"
    assert line.error == "not run: SWAP USER failed at step 0 (goto): host 'x' is blocked"


def test_catalog_cache_reloads_changed_files_and_survives_bad_ones(tmp_path: Path) -> None:
    def write(name: str, env: str, body: str) -> None:
        (tmp_path / env).mkdir(exist_ok=True)
        (tmp_path / env / f"{name}.json").write_text(body, encoding="utf-8")

    write("swap", "DELTA", '{"name": "SWAP USER", "env": "DELTA", "steps": [{"action": "reload"}]}')
    cache = CatalogCache(tmp_path, internal_envs=("DELTA",), interval=0)
    assert cache.get().public_keys() == []

    write("new", "TEST", '{"name": "NEW", "env": "TEST", "steps": [{"action": "reload"}]}')
    assert cache.get().public_keys() == [{"env": "TEST", "name": "NEW"}]

    write("broken", "TEST", '{"name": "BROKEN", "steps": [{"action": "clik"}]}')
    assert cache.get().public_keys() == [{"env": "TEST", "name": "NEW"}], "keeps the last good"

    (tmp_path / "TEST" / "broken.json").unlink()
    write("other", "TEST", '{"name": "OTHER", "env": "TEST", "steps": [{"action": "reload"}]}')
    assert [key["name"] for key in cache.get().public_keys()] == ["NEW", "OTHER"]
