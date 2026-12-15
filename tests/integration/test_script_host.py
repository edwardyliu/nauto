"""The worker's script host: a real task in its own process, with a real browser."""

from __future__ import annotations

import os
import textwrap
from pathlib import Path
from typing import Any

import pytest

from nauto.cluster.hosting import ScriptHost, ScriptHostError, host_environment
from nauto.core.events import RunEvent
from tests.integration.conftest import integration_config

pytestmark = [pytest.mark.integration]

SCRIPT = textwrap.dedent(
    """
    import logging
    import nauto

    logger = logging.getLogger("shop")
    print("loading the shop script")


    @nauto.task
    def buy(page: nauto.Page, base: str, sku: str) -> dict:
        page.goto(f"{base}/shop.html")
        print(f"buying {sku}")
        logger.info("a message from the logging module")
        nauto.log(f"bought {sku}")
        key = nauto.secret("SHOP_KEY")
        page.goto(f"{base}/index.html?key={key}")
        return {"sku": sku, "title": page.title(), "key": key}


    @nauto.task
    def broken(page: nauto.Page, base: str) -> None:
        page.goto(f"{base}/index.html")
        raise RuntimeError("out of stock")
    """
)


def _spec(script: Path, task: str, jobs: list[dict[str, Any]], tmp_path: Path) -> dict[str, Any]:
    config = integration_config(live_view_interval=0.2, artifacts_dir=tmp_path / "artifacts")
    return {
        "script": str(script),
        "task": task,
        "search_path": [],
        "config": config.model_dump(mode="json"),
        "jobs": jobs,
    }


def _host(tmp_path: Path) -> ScriptHost:
    environment = host_environment(
        {**os.environ, "NAUTO_SECRET_SHOP_KEY": "k-777", "NAUTO_REDIS_URL": "redis://:pw@x"}
    )
    assert "NAUTO_REDIS_URL" not in environment
    return ScriptHost(cwd=tmp_path, environment=environment)


def test_tasks_run_in_the_script_host(site: str, tmp_path: Path) -> None:
    script = tmp_path / "shop.py"
    script.write_text(SCRIPT, encoding="utf-8")
    jobs = [
        {"id": "a" * 32, "name": "buy[1]", "inputs": {"base": site, "sku": "A1"}},
        {"id": "b" * 32, "name": "buy[2]", "inputs": {"base": site, "sku": "B2"}},
    ]
    events: list[RunEvent] = []
    logs: list[tuple[str, str]] = []
    report = _host(tmp_path).run(
        _spec(script, "buy", jobs, tmp_path),
        on_event=events.append,
        on_log=lambda level, message: logs.append((level, message)),
        timeout=180,
    )
    assert report.ok, [(job.error, job.traceback) for job in report.jobs]
    assert [job.value for job in report.jobs] == [
        {"sku": "A1", "title": "nauto demo", "key": "***"},
        {"sku": "B2", "title": "nauto demo", "key": "***"},
    ]
    assert ("info", "loading the shop script") in logs, "prints outside a task"
    by_job: dict[str, list[str]] = {}
    for event in events:
        if event.kind == "log":
            by_job.setdefault(event.job, []).append(str(event.data.get("message")))
    assert by_job["buy[1]"] == [
        "buying A1",
        "a message from the logging module",
        "bought A1",
    ]
    assert any(event.kind == "frame" and event.frame for event in events), "live view"
    labels = [str(event.data.get("label")) for event in events if event.kind == "step_started"]
    assert f"{site}/index.html?key=***" in labels
    assert not any("k-777" in label for label in labels)


def test_failures_and_load_errors(site: str, tmp_path: Path) -> None:
    script = tmp_path / "shop.py"
    script.write_text(SCRIPT, encoding="utf-8")
    jobs = [{"id": "c" * 32, "name": "broken", "inputs": {"base": site}}]
    report = _host(tmp_path).run(
        _spec(script, "broken", jobs, tmp_path),
        on_event=lambda event: None,
        on_log=lambda level, message: None,
        timeout=180,
    )
    (job,) = report.jobs
    assert job.status.value == "failed"
    assert job.error is not None
    assert job.error.startswith("RuntimeError: out of stock (shop.py:")
    assert job.traceback is not None
    assert 'raise RuntimeError("out of stock")' in job.traceback

    bad = tmp_path / "bad.py"
    bad.write_text("import nauto\nraise ValueError('broken import')\n", encoding="utf-8")
    with pytest.raises(ScriptHostError, match=r"loading bad\.py failed at bad\.py:2"):
        _host(tmp_path).run(
            _spec(bad, "buy", jobs, tmp_path),
            on_event=lambda event: None,
            on_log=lambda level, message: None,
            timeout=60,
        )
