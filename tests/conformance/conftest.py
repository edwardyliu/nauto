"""The conformance suite runs every test in every browser and driver available here.

``NAUTO_CONFORMANCE_BROWSERS`` (comma-separated) overrides the detected list, e.g.
``chromium,firefox,webkit,firefox@webdriver`` in CI.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import nauto
from nauto.drivers.webdriver.launch import find_firefox
from tests.support import serve_site


def available() -> list[str]:
    override = os.environ.get("NAUTO_CONFORMANCE_BROWSERS")
    if override:
        return [name.strip() for name in override.split(",") if name.strip()]
    channel = os.environ.get("NAUTO_TEST_CHANNEL") or None
    found = [channel or os.environ.get("NAUTO_TEST_BROWSER", "chromium")]
    if find_firefox() is not None:
        found.append("firefox@webdriver")
    if shutil.which("chromedriver"):
        found.append("chrome@webdriver")
    if shutil.which("msedgedriver"):
        found.append("msedge@webdriver")
    if sys.platform == "darwin" and shutil.which("safaridriver"):
        found.append("safari")
    return found


BROWSERS = available()


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    with serve_site() as url:
        yield url + "/"


@pytest.fixture(scope="session")
def nauto_config(
    nauto_config: nauto.RunnerConfig, tmp_path_factory: pytest.TempPathFactory
) -> nauto.RunnerConfig:
    artifacts: Path = tmp_path_factory.mktemp("conformance-artifacts")
    return nauto_config.model_copy(
        update={"artifacts_dir": artifacts, "step_timeout": 5.0, "headless": True}
    )
