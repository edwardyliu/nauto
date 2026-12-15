"""Test doubles and helpers shared by the test-suite."""

from __future__ import annotations

import ast
import functools
import http.server
import json
import textwrap
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from nauto.drivers.fake import FAKE_JPEG, FAKE_PNG, Call, FakeDriver
from nauto.workflows.ir import (
    Step,
    Workflow,
)
from nauto.workflows.parsers.common import (
    Location,
    bind_positional,
    build_step,
    build_workflow,
    resolve_action,
)

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "examples" / "site"
EXAMPLES = REPO / "examples"


# ---------------------------------------------------------------- workflows for tests
def flow(source: str, name: str = "wf") -> Workflow:
    """A workflow from one action call per line, e.g. ``goto("${base}/x")``.

    An optional ``workflow("name", env=..., variables=...)`` call sets workflow fields.
    Arguments must be literals. Steps go through the same alias resolution, positional
    binding and validation as every parser.
    """
    where = Location("<test>")
    header: dict[str, object] = {"name": name}
    steps: list[Step] = []
    for statement in ast.parse(textwrap.dedent(source)).body:
        call = statement.value if isinstance(statement, ast.Expr) else None
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            raise ValueError(f"line {statement.lineno}: expected one action call per line")
        args = [ast.literal_eval(arg) for arg in call.args]
        kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords if kw.arg}
        if call.func.id == "workflow":
            header.update(kwargs)
            if args:
                header["name"] = args[0]
            continue
        step_type, _ = resolve_action(call.func.id, where)
        fields = {**bind_positional(step_type, args, action=call.func.id, where=where), **kwargs}
        steps.append(build_step(call.func.id, fields, where))
    workflow_name = header.pop("name")
    return build_workflow(name=workflow_name, steps=steps, where=where, **header)


# ---------------------------------------------------------------- fake engine
# The in-memory driver lives in the library (nauto.drivers.fake) so users can test with it
# too; these names keep the tests short.
__all__ = ["FAKE_JPEG", "FAKE_PNG", "Call", "FakeDriver", "flow", "serve_site"]


# ---------------------------------------------------------------- local web server
class _Handler(http.server.SimpleHTTPRequestHandler):
    """Serves the demo site plus a few dynamic endpoints used by tests."""

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        if parts.path == "/slow":
            delay = min(float(query.get("ms", ["300"])[0]), 5_000) / 1000
            time.sleep(delay)
            self._send(json.dumps({"slept": delay}).encode(), "application/json")
        elif parts.path == "/observe":
            # Counts DOM mutations (ignoring its own title updates) into the title.
            body = (
                b"<title>mutations: 0</title><body><p id='p'>watch me</p><script>"
                b"let n = 0; new MutationObserver(records => {"
                b" const seen = records.filter(r => r.target.nodeName !== 'TITLE').length;"
                b" if (seen) { n += seen; document.title = 'mutations: ' + n; }"
                b"}).observe(document.documentElement,"
                b" {subtree: true, childList: true, attributes: true, characterData: true});"
                b"</script></body>"
            )
            self._send(body, "text/html")
        elif parts.path == "/set-cookie":
            value = query.get("value", ["x"])[0]
            body = f"<title>cookie set</title><p id='set'>{value}</p>".encode()
            self._send(body, "text/html", cookie=f"token={value}; Path=/")
        elif parts.path == "/show-cookie":
            cookie = self.headers.get("Cookie", "") or "none"
            body = f"<title>cookies</title><p id='cookie'>{cookie}</p>".encode()
            self._send(body, "text/html")
        elif parts.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", query.get("to", ["/"])[0])
            self.end_headers()
        else:
            super().do_GET()

    def _send(self, body: bytes, content_type: str, cookie: str | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)


class _Server(http.server.ThreadingHTTPServer):
    # The stdlib default listen backlog (5) overflows when many browsers connect at once,
    # which Windows reports to the browser as ERR_CONNECTION_REFUSED.
    request_queue_size = 256
    daemon_threads = True


@contextmanager
def serve_site(directory: Path = SITE) -> Iterator[str]:
    """Serve ``directory`` on a free localhost port; yields the base URL."""
    handler = functools.partial(_Handler, directory=str(directory))
    server = _Server(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
