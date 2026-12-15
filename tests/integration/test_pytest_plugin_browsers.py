"""The pytest plugin with a real browser: the example test suite, end to end.

These run pytest in a plain subprocess rather than with ``pytester``, which points
``HOME``/``USERPROFILE`` at an empty directory (installed Chrome refuses to start there).
"""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tests.integration.conftest import BROWSER, CHANNEL
from tests.support import EXAMPLES, REPO

pytestmark = pytest.mark.integration

NAME = CHANNEL or BROWSER


def pytest_run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "NAUTO_HEADLESS": "1"}
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(  # noqa: S603 - our own interpreter and arguments
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )


def test_the_example_suite_passes(tmp_path: Path) -> None:
    report = tmp_path / "report.xml"
    result = pytest_run(
        str(EXAMPLES / "tests"), "--browser", NAME, "--junitxml", str(report), cwd=REPO
    )
    assert result.returncode == 0, result.stdout + result.stderr
    root = ET.parse(report).getroot()  # noqa: S314 - our own report
    suite = root if root.tag == "testsuite" else root[0]
    assert int(suite.get("tests", "0")) >= 5
    browsers = {p.get("value") for p in root.iter("property") if p.get("name") == "browser"}
    assert browsers == {NAME}


def test_a_failing_test_leaves_a_real_screenshot(tmp_path: Path) -> None:
    (tmp_path / "test_broken.py").write_text(
        "def test_broken(page) -> None:\n"
        '    page.goto("about:blank")\n'
        '    page.click("#missing", timeout=0.2)\n',
        encoding="utf-8",
    )
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nasyncio_default_fixture_loop_scope = function\n", encoding="utf-8"
    )
    artifacts = tmp_path / "shots"
    result = pytest_run("--browser", NAME, "--nauto-artifacts", str(artifacts), cwd=tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "click #missing: timed out after 0.2s" in result.stdout
    assert "screenshot: " in result.stdout
    (shot,) = artifacts.rglob("*.png")
    assert shot.read_bytes().startswith(b"\x89PNG")
