"""The examples shipped in examples/ (and shown in the README) must keep working."""

from __future__ import annotations

import importlib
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
    if path.suffix in {".nauto", ".json", ".xml", ".csv"} and path.name != "users.csv"
)


def test_every_format_has_an_example() -> None:
    assert {path.suffix for path in WORKFLOW_FILES} == {".nauto", ".json", ".xml", ".csv"}


@async_test
@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda path: path.name)
async def test_example_runs(runner: Runner, site: str, path: Path) -> None:
    workflows = nauto.load(path)
    report = await runner.run([Job.of(*workflows, variables={"base_url": site})])
    assert report.ok, failures(report.jobs[0])


@async_test
async def test_data_driven_example(runner: Runner, site: str) -> None:
    rows = nauto.load_rows(EXAMPLES / "users.csv")
    jobs = Job.matrix(nauto.load(EXAMPLES / "signup.nauto"), rows, variables={"base_url": site})
    report = await runner.run(jobs)
    assert report.ok, [failures(job) for job in report.jobs]
    assert len(report.jobs) == len(rows) == 6
    assert {job.outputs[0] for job in report.jobs} == {
        f"Welcome, {row['name']}! ({row['country']})" for row in rows
    }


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
