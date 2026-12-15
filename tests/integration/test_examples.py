"""The examples shipped in examples/ (and shown in the README) must keep working."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

import nauto
from nauto import Job, Runner
from nauto.cli import main as cli_main
from tests.integration.conftest import CHANNEL, failures, integration_config
from tests.support import EXAMPLES

pytestmark = [pytest.mark.integration]
async_test = pytest.mark.asyncio(loop_scope="session")

WORKFLOW_FILES = sorted(
    path
    for path in EXAMPLES.iterdir()
    if path.suffix in {".json", ".xml", ".csv"} and path.name != "users.csv"
)
SCRIPTS = sorted(path for path in EXAMPLES.glob("*.py") if path.name != "library_usage.py")


def test_every_format_has_an_example() -> None:
    assert {path.suffix for path in WORKFLOW_FILES} == {".json", ".xml", ".csv"}
    assert {path.name for path in SCRIPTS} >= {"signup.py", "scrape.py"}


@async_test
@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda path: path.name)
async def test_example_runs(runner: Runner, site: str, path: Path) -> None:
    workflows = nauto.load(path)
    report = await runner.run([Job.of(*workflows, variables={"base_url": site})])
    assert report.ok, failures(report.jobs[0])


@async_test
async def test_data_driven_script(runner: Runner, site: str) -> None:
    rows = nauto.load_rows(EXAMPLES / "users.csv")
    signup = nauto.load_script(EXAMPLES / "signup.py").task()
    jobs = Job.task_matrix(signup, rows, inputs={"base_url": site})
    report = await runner.run(jobs)
    assert report.ok, [failures(job) for job in report.jobs]
    assert len(report.jobs) == len(rows) == 6
    assert set(report.values) == {f"Welcome, {row['name']}! ({row['country']})" for row in rows}
    assert {job.outputs[0] for job in report.jobs} == set(report.values)


@async_test
async def test_scrape_example(runner: Runner, site: str, tmp_path: Path) -> None:
    shop = nauto.load_script(EXAMPLES / "scrape.py").task()
    report = await runner.run([Job.of_task(shop, {"base_url": site, "pages": "3"})])
    assert report.ok, failures(report.jobs[0])
    data = report.jobs[0].value
    assert data["title"] == "Demo shop"
    assert [item["name"] for item in data["products"]] == [
        "Teapot",
        "Kettle",
        "Mug",
        "Saucer",
        "Tray",
        "Saucer",
        "Tray",
    ]
    assert data["products"][1] == {
        "name": "Kettle",
        "price": "$40.00",
        "url": "item.html?sku=B2",
        "tags": ["kitchen", "sale"],
    }
    assert data["stock"][0] == {"Item": "Teapot", "Stock": "3", "Price": "$25.00"}
    assert data["report"].endswith("report.csv")


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.name)
def test_scripts_run_with_python_itself(script: Path, site: str, tmp_path: Path) -> None:
    """``python script.py`` (nauto.main) runs the same file as the job service."""
    command = [sys.executable, str(script), "--var", f"base_url={site}", "--headless"]
    command += ["--artifacts", str(tmp_path / "artifacts")]
    if CHANNEL:
        command += ["--channel", CHANNEL]
    completed = subprocess.run(  # noqa: S603 - our own example scripts
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONUTF8": "1"},
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "1 passed, 0 failed" in completed.stdout


@async_test
async def test_library_example(site: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(EXAMPLES))
    monkeypatch.chdir(EXAMPLES.parent)
    library_usage = importlib.import_module("library_usage")

    original = nauto.RunnerConfig
    monkeypatch.setattr(
        library_usage.nauto,
        "RunnerConfig",
        lambda **kwargs: integration_config(**{"concurrency": 3, **kwargs}),
    )
    report = await library_usage.main(site)
    monkeypatch.setattr(library_usage.nauto, "RunnerConfig", original)
    assert report.ok, failures(report.jobs[0])
    sys.modules.pop("library_usage", None)


def test_cli_runs_a_script_per_data_row(
    site: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = [
        "run",
        str(EXAMPLES / "signup.py"),
        "--data",
        str(EXAMPLES / "users.csv"),
        "--var",
        f"base_url={site}",
        "-j",
        "3",
        "--artifacts",
        str(tmp_path / "artifacts"),
    ]
    if CHANNEL:
        args += ["--channel", CHANNEL]
    assert cli_main(args) == 0
    out = capsys.readouterr().out
    assert "6 passed, 0 failed" in out
    assert "[signup[2]] Welcome, Alan Turing! (United Kingdom)" in out
    assert '-> "Welcome, Grace Hopper! (Canada)"' in out


def test_cli_end_to_end(site: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = [
        "run",
        *(str(path) for path in WORKFLOW_FILES),
        "--var",
        f"base_url={site}",
        "--artifacts",
        str(tmp_path / "artifacts"),
        "--report",
        str(tmp_path / "report.json"),
        "--junit",
        str(tmp_path / "junit.xml"),
        "-j",
        "4",
    ]
    if CHANNEL:
        args += ["--channel", CHANNEL]
    assert cli_main(args) == 0
    out = capsys.readouterr().out
    assert f"{len(WORKFLOW_FILES)} passed, 0 failed" in out
    report = nauto.RunReport.model_validate_json((tmp_path / "report.json").read_text("utf-8"))
    assert report.ok
    assert any(
        artifact.path and artifact.path.exists()
        for job in report.jobs
        for artifact in job.artifacts
    )
    assert 'failures="0"' in (tmp_path / "junit.xml").read_text("utf-8")
