"""Loading scripts, local defaults, nauto.run() and report values."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

import nauto
from nauto.core.config import LOCAL_ARTIFACTS, local_config, wants_headless
from nauto.core.errors import ScriptError, TaskFailedError
from nauto.core.results import JobResult, RunReport, Status
from nauto.scripting.loader import choose_task, find_tasks, load_script


def _script(tmp_path: Path, body: str, name: str = "shop.py") -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_load_script_runs_top_level_code_and_finds_tasks(tmp_path: Path) -> None:
    (tmp_path / "helpers.py").write_text("PRICE = 3\n", encoding="utf-8")
    path = _script(
        tmp_path,
        "import nauto\n"
        "from helpers import PRICE\n"
        "@nauto.task\n"
        "def buy(page, qty: int = 1):\n"
        "    return qty * PRICE\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit('main never runs when loaded')\n",
    )
    script = load_script(path)
    assert list(script.tasks) == ["buy"]
    assert script.task()(None, qty=2) == 6
    assert str(tmp_path) not in __import__("sys").path, "the search path is restored"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("def broken(:\n", "shop.py:1"),
        (
            "import nauto\nraise ValueError('bad config')\n",
            "failed at shop.py:2: ValueError: bad config",
        ),
    ],
)
def test_load_script_errors(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(ScriptError, match=message):
        load_script(_script(tmp_path, body))
    with pytest.raises(ScriptError, match="no such script"):
        load_script(tmp_path / "missing.py")


def test_choose_task() -> None:
    @nauto.task
    def one(page: object) -> None: ...

    @nauto.task
    def two(page: object) -> None: ...

    tasks = find_tasks({"one": one, "alias": one, "two": two, "other": 3})
    assert set(tasks) == {"one", "two"}
    assert choose_task(tasks, "two", "x.py") is two
    with pytest.raises(ScriptError, match="several tasks"):
        choose_task(tasks, None, "x.py")
    with pytest.raises(ScriptError, match="no task named"):
        choose_task(tasks, "three", "x.py")
    with pytest.raises(ScriptError, match="defines no task"):
        choose_task({}, None, "x.py")
    with pytest.raises(ScriptError, match="two tasks are named"):
        find_tasks({"a": one, "b": nauto.task(name="one")(lambda page: None)})


@pytest.mark.parametrize(
    ("environ", "headless"),
    [
        ({"NAUTO_HEADLESS": "1"}, True),
        ({"NAUTO_HEADLESS": "false", "CI": "true"}, False),
        ({"CI": "true"}, True),
    ],
)
def test_wants_headless(environ: dict[str, str], headless: bool) -> None:
    assert wants_headless(environ) is headless


def test_wants_headless_follows_the_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    assert wants_headless({}) is True
    assert wants_headless({"DISPLAY": ":0"}) is False
    monkeypatch.setattr("sys.platform", "win32")
    assert wants_headless({}) is False


def test_local_config_defaults_and_overrides() -> None:
    config = local_config({})
    assert config.artifacts_dir == LOCAL_ARTIFACTS
    assert config.headless is wants_headless({})
    assert local_config({"NAUTO_ARTIFACTS_DIR": "none"}).artifacts_dir is None
    assert local_config({}, headless=True, concurrency=None, slow_mo=50).slow_mo == 50
    base = nauto.RunnerConfig(concurrency=2)
    assert local_config(base=base, concurrency=7).concurrency == 7
    assert local_config(base=base).headless is True, "a given config keeps its own values"


def _report(*jobs: JobResult) -> RunReport:
    now = datetime.now(UTC)
    return RunReport(started_at=now, finished_at=now, duration_ms=1, jobs=jobs)


def _job(status: Status, value: object = None, error: str | None = None) -> JobResult:
    now = datetime.now(UTC)
    return JobResult(
        job_id="j",
        name="buy",
        status=status,
        started_at=now,
        finished_at=now,
        value=value,
        error=error,
    )


def test_report_values() -> None:
    assert _report(_job(Status.PASSED, {"total": 3})).value == {"total": 3}
    report = _report(_job(Status.PASSED, 1), _job(Status.FAILED, 2, "boom"))
    assert report.values == [1, None]
    with pytest.raises(ValueError, match=r"use \.values"):
        _ = report.value
    with pytest.raises(TaskFailedError, match="buy failed: boom"):
        _ = _report(_job(Status.FAILED, error="boom")).value


def test_run_checks_inputs_before_starting_a_browser() -> None:
    @nauto.task
    def buy(page: object, sku: str) -> None: ...

    with pytest.raises(nauto.InputError, match="needs a value for sku"):
        nauto.run(buy)
    with pytest.raises(nauto.InputError, match="no input named 'colour'"):
        nauto.run(buy, [{"sku": "A"}, {"sku": "B", "colour": "red"}])
    with pytest.raises(TypeError, match="apply to tasks"):
        nauto.run([], {"sku": "A"})  # type: ignore[call-overload]
