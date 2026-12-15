from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

import pytest

import nauto
from nauto.cli import _config, _parser, main, write_junit
from nauto.core.results import JobResult, RunReport, Status, StepResult, WorkflowResult
from nauto.workflows.ir import dump_workflow
from tests.support import EXAMPLES, flow


def test_validate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = EXAMPLES / "waits.xml"
    bad = tmp_path / "bad.json"
    bad.write_text('{"name": "x", "steps": []}', encoding="utf-8")
    assert main(["validate", str(good)]) == 0
    assert "OK      " in capsys.readouterr().out
    assert main(["validate", str(good), str(bad)]) == 2
    assert "needs at least one step" in capsys.readouterr().err


def test_validate_python_scripts_without_running_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = tmp_path / "ran.txt"
    script = tmp_path / "shop.py"
    script.write_text(
        "import nauto\n"
        f"open({str(marker)!r}, 'w').write('ran')\n"
        "@nauto.task\n"
        "def buy(page, sku: str, qty: int = 1):\n"
        "    pass\n",
        encoding="utf-8",
    )
    assert main(["validate", str(script)]) == 0
    assert "1 task(s): buy(sku, qty=1)" in capsys.readouterr().out
    assert not marker.exists(), "validate must never execute the script"
    broken = tmp_path / "broken.py"
    broken.write_text("@nauto.task\ndef nope(:\n", encoding="utf-8")
    assert main(["validate", str(broken)]) == 2
    assert "broken.py:2" in capsys.readouterr().err


def test_new_creates_a_runnable_template(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "my-scraper.py"
    assert main(["new", str(target)]) == 0
    assert "def my_scraper(page: nauto.Page" in target.read_text(encoding="utf-8")
    assert main(["validate", str(target)]) == 0
    assert main(["new", str(target)]) == 2, "never overwrite without --force"
    assert "exists" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["mouse.json", "waits.xml", "events.csv"])
def test_compile_round_trips(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["compile", str(EXAMPLES / name)]) == 0
    document = capsys.readouterr().out
    assert nauto.loads(document, format="json") == nauto.load(EXAMPLES / name)
    first_step = json.loads(document)["workflows"][0]["steps"][0]
    assert first_step["action"] == "goto"


def test_actions(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["actions"]) == 0
    listing = capsys.readouterr().out
    assert all(name in listing for name in nauto.ACTIONS)
    assert main(["actions", "right_click"]) == 0
    assert "button" in capsys.readouterr().out
    assert main(["actions", "nope"]) == 2


def test_run_reports_parse_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    flow = tmp_path / "flow.json"
    flow.write_text('{"name": "x", "steps": [{"action": "clik"}]}', encoding="utf-8")
    assert main(["run", str(flow)]) == 2
    assert "did you mean 'click'" in capsys.readouterr().err


def test_missing_secret(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("NAUTO_TEST_SECRET", raising=False)
    assert main(["run", str(EXAMPLES / "waits.xml"), "--secret", "NAUTO_TEST_SECRET"]) == 2
    assert "NAUTO_TEST_SECRET is not set" in capsys.readouterr().err


def test_flags_override_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NAUTO_CONCURRENCY", "2")
    monkeypatch.setenv("NAUTO_NETWORK__DENY_HOSTS", "a.example")
    args = _parser().parse_args(
        ["run", "x.json", "-j", "8", "--deny-host", "b.example", "--headed", "--no-sandbox"]
    )
    config = _config(args)
    assert config.concurrency == 8
    assert config.network.deny_hosts == ("a.example", "b.example")
    assert config.headless is False
    assert config.chromium_sandbox is False
    assert config.artifacts_dir == Path("nauto-artifacts")
    assert _config(_parser().parse_args(["run", "x.json"])).concurrency == 2


def test_junit(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    failed_step = StepResult(index=2, action="click", status=Status.FAILED, error="<boom> & co")
    report = RunReport(
        started_at=now,
        finished_at=now,
        duration_ms=1500,
        jobs=(
            JobResult(
                job_id="a",
                name="ok",
                status=Status.PASSED,
                started_at=now,
                finished_at=now,
                outputs=("hello",),
            ),
            JobResult(
                job_id="b",
                name="bad",
                browser="firefox",
                status=Status.FAILED,
                started_at=now,
                finished_at=now,
                workflows=(
                    WorkflowResult(
                        name="bad", env="QA", status=Status.FAILED, steps=(failed_step,)
                    ),
                ),
            ),
            JobResult(
                job_id="c", name="later", status=Status.SKIPPED, started_at=now, finished_at=now
            ),
        ),
    )
    path = tmp_path / "out" / "junit.xml"
    write_junit(report, path)
    suite = ET.parse(path).getroot()  # noqa: S314 - parsing our own trusted output
    assert suite.attrib["tests"] == "3"
    assert suite.attrib["failures"] == "1"
    cases = suite.findall("testcase")
    assert cases[1].attrib["classname"] == "nauto.firefox.QA"
    assert [(p.get("name"), p.get("value")) for p in cases[1].iter("property")] == [
        ("browser", "firefox")
    ]
    failure = cases[1].find("failure")
    assert failure is not None
    assert failure.text == "bad step 2 click: <boom> & co"
    assert cases[2].find("skipped") is not None


def test_dump_workflow_is_minimal() -> None:
    workflow = flow('workflow("w")\nclick("#a", button="right")')
    assert dump_workflow(workflow) == {
        "name": "w",
        "steps": [{"action": "click", "selector": "#a", "button": "right"}],
    }


def test_browser_option() -> None:
    one = _parser().parse_args(["run", "x.json", "--browser", "msedge"])
    config = _config(one)
    assert (config.browser, config.channel) == ("chromium", "msedge")
    many = _parser().parse_args(["run", "x.json", "--browser", "chrome", "--browser", "webkit"])
    assert [spec.name for spec in many.browser] == ["chrome", "webkit"]
    with pytest.raises(SystemExit):
        _parser().parse_args(["run", "x.json", "--browser", "netscape"])
