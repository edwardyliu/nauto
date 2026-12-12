"""Test doubles and helpers shared by the test-suite."""

from __future__ import annotations

import ast
import asyncio
import functools
import http.server
import json
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from nauto.automation.context import RunContext, action
from nauto.engine.backend import DriverOutput
from nauto.errors import ActionError
from nauto.ir import Click, Extract, Goto, Screenshot, Snapshot, Step, Workflow, action_name
from nauto.parsers.common import (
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
@dataclass
class FakeDriver:
    """Records rendered steps; can be told to fail or block per action."""

    fail: dict[str, int] = field(default_factory=dict)
    """action -> number of times to fail before succeeding (-1 = always)."""
    values: dict[str, str] = field(default_factory=dict)
    """selector -> value returned by extract."""
    delay: float = 0.0
    calls: list[Step] = field(default_factory=list)
    on_run: Callable[[Step], None] | None = None

    async def run(self, step: Step, *, timeout_ms: float) -> DriverOutput | None:
        self.calls.append(step)
        if self.on_run is not None:
            self.on_run(step)
        if self.delay:
            await asyncio.sleep(self.delay)
        action = action_name(type(step))
        remaining = self.fail.get(action, 0)
        if remaining:
            if remaining > 0:
                self.fail[action] = remaining - 1
            raise RuntimeError(f"{action} failed on purpose")
        if isinstance(step, Extract):
            return DriverOutput(value=self.values.get(step.selector, "value"))
        if isinstance(step, Snapshot):
            return DriverOutput(data=b"<html></html>", name_hint="Page Title")
        if isinstance(step, Screenshot):
            return DriverOutput(data=b"\x89PNG")
        return None

    @property
    def actions(self) -> list[str]:
        return [action_name(type(step)) for step in self.calls]


FAKE_JPEG = b"\xff\xd8\xff\xe0fake-frame\xff\xd9"
FAKE_PNG = b"\x89PNG fake"


class _FakeScreenshots:
    async def screenshot(self, **_: object) -> bytes:
        return FAKE_PNG


class FakeAsyncPage:
    """Just enough of ``AsyncPage`` for runner tests: recorded steps, logs and failures."""

    def __init__(self, ctx: RunContext, driver: FakeDriver) -> None:
        self._ctx = ctx
        self._driver = driver
        self.playwright_page = _FakeScreenshots()

    def _step_label(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
        first = args[0] if args else None
        return first if isinstance(first, str) else None

    async def _act(self, action: str, target: str) -> None:
        self._driver.calls.append(Click(selector=target) if action != "goto" else Goto(url=target))
        if self._driver.delay:
            await asyncio.sleep(self._driver.delay)
        remaining = self._driver.fail.get(action, 0)
        if remaining:
            if remaining > 0:
                self._driver.fail[action] = remaining - 1
            raise ActionError(f"{action} {target}: failed on purpose")

    @action()
    async def goto(self, /, url: str, **options: Any) -> None:
        await self._ctx.guard.check(url, navigation=True)
        await self._act("goto", url)

    @action()
    async def click(self, /, selector: str, **options: Any) -> None:
        await self._act("click", selector)

    async def text(self, selector: str, **_: object) -> str:
        return self._driver.values.get(selector, "text")

    async def title(self) -> str:
        return "Fake page"

    @action()
    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class FakeAutomation:
    def __init__(self, page: FakeAsyncPage) -> None:
        self.page = page


@dataclass
class FakeSession:
    driver: FakeDriver
    closed: bool = False
    frames: int = 0
    downloads: bool = False

    def automation(self, ctx: RunContext) -> Any:
        return FakeAutomation(FakeAsyncPage(ctx, self.driver))

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes | None:
        if self.closed:
            return None
        self.frames += 1
        return FAKE_JPEG

    async def stop_trace(self, keep: bool) -> bytes | None:
        return None

    async def close(self) -> None:
        self.closed = True


@dataclass(eq=False)
class FakeBrowser:
    number: int
    connected: bool = True
    closed: bool = False

    def is_connected(self) -> bool:
        return self.connected and not self.closed

    async def close(self) -> None:
        self.closed = True


@dataclass
class FakeBackend:
    """In-memory backend: counts launches, sessions and peak concurrency."""

    driver_factory: Callable[[], FakeDriver] = FakeDriver
    launch_delay: float = 0.0
    launch_failures: int = 0
    browsers: list[FakeBrowser] = field(default_factory=list)
    sessions: list[FakeSession] = field(default_factory=list)
    open_sessions: int = 0
    peak_sessions: int = 0
    started: bool = False
    stopped: bool = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def launch(self) -> FakeBrowser:
        if self.launch_delay:
            await asyncio.sleep(self.launch_delay)
        if self.launch_failures:
            self.launch_failures -= 1
            raise RuntimeError("cannot launch")
        browser = FakeBrowser(len(self.browsers))
        self.browsers.append(browser)
        return browser

    async def open_session(self, browser: FakeBrowser, *, downloads: bool = False) -> FakeSession:
        if not browser.is_connected():
            raise RuntimeError("browser has been closed")
        session = _TrackedSession(self.driver_factory(), downloads=downloads, backend=self)
        self.sessions.append(session)
        self.open_sessions += 1
        self.peak_sessions = max(self.peak_sessions, self.open_sessions)
        return session


@dataclass
class _TrackedSession(FakeSession):
    backend: FakeBackend | None = None

    async def close(self) -> None:
        if not self.closed and self.backend is not None:
            self.backend.open_sessions -= 1
        self.closed = True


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
