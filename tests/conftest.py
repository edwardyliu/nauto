from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.support import serve_site


@pytest.fixture(scope="session")
def site() -> Iterator[str]:
    """Base URL of the demo site served from ``examples/site``."""
    with serve_site() as base_url:
        yield base_url
