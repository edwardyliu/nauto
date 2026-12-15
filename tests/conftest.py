from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from tests.support import serve_site

pytest_plugins = ["pytester"]

# Local runs show the browser by default; the test-suite never opens windows.
os.environ.setdefault("NAUTO_HEADLESS", "1")


@pytest.fixture(scope="session")
def site() -> Iterator[str]:
    """Base URL of the demo site served from ``examples/site``."""
    with serve_site() as base_url:
        yield base_url
