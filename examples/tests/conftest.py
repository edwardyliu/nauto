"""Serve the demo site for the example tests, so ``page.goto("/form.html")`` works.

Run the tests in every browser you have::

    pytest examples/tests --browser chromium --browser firefox --browser webkit
    pytest examples/tests --browser chrome --browser msedge      # installed browsers
"""

from __future__ import annotations

import functools
import http.server
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[1] / "site"


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    """Overrides the plugin's ``base_url``: the demo site on a free local port."""
    handler = functools.partial(_Quiet, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
