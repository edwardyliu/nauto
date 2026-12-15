"""The WebDriver driver: browsers through the W3C WebDriver BiDi protocol.

Firefox is driven directly; Chrome, Edge and Safari through their WebDriver servers
(:mod:`nauto.drivers.webdriver.launch`). Isolation comes from BiDi *user contexts* (one
per nauto context: cookies, storage and cache of its own).

WebDriver has no built-in auto-waiting, so this driver brings its own, the same for every
browser: a small engine (``injected.js``) runs in an isolated sandbox in each frame,
resolves nauto locators and checks that an element is attached, visible, stable, enabled
and not covered; Python polls it until the element is ready or the timeout runs out, then
acts with real input events (``input.performActions``). Failures carry the same codes as
the Playwright driver's (``ELEMENT_NOT_FOUND``, ``ELEMENT_NOT_ACTIONABLE``,
``AMBIGUOUS_LOCATOR``).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import sys
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from nauto.core.capabilities import Capabilities, Capability
from nauto.core.errors import (
    ActionError,
    BrowserLaunchError,
    CheckError,
    ConfigError,
    ErrorCode,
    UnsupportedError,
)
from nauto.core.errors import TimeoutError as NautoTimeoutError
from nauto.core.locators import (
    Css,
    Engine,
    Frame,
    HasText,
    Label,
    Locator,
    Nth,
    Part,
    Placeholder,
    Ref,
    Role,
    TestId,
    Text,
    XPath,
)
from nauto.core.options import ContextOptions, LaunchOptions
from nauto.core.specs import BrowserSpec
from nauto.drivers.base import (
    Checked,
    Condition,
    Count,
    DialogEvent,
    ElementState,
    FetchResult,
    Hidden,
    LoadState,
    Modifier,
    MouseButton,
    ResponseEvent,
    RouteHandler,
    TextMatches,
    UrlMatcher,
    ValueMatches,
    Visible,
    WaitUntil,
    is_ui_event,
)
from nauto.drivers.webdriver.connection import BidiConnection, BidiError
from nauto.drivers.webdriver.launch import Launched, launch
from nauto.drivers.webdriver.protocol import (
    deserialize,
    key_actions,
    key_value,
    resource_type,
    serialize,
)

__all__ = ["BidiTarget", "WebDriverBrowser", "WebDriverContext", "WebDriverDriver", "WebDriverPage"]

logger = logging.getLogger("nauto.webdriver")

SANDBOX: Final = "nauto"
_ENGINE: Final = (
    resources.files("nauto.drivers.webdriver").joinpath("injected.js").read_text(encoding="utf-8")
)
_CALL_ENGINE: Final = (
    "function(op, ...args) { if (!globalThis.__nauto) return '__nauto_missing__';"
    " return globalThis.__nauto[op](...args); }"
)
_WAIT: Final = {"load": "complete", "domcontentloaded": "interactive", "commit": "none"}
_BUTTONS: Final = {"left": 0, "middle": 1, "right": 2}
_IDLE_SECONDS: Final = 0.5
_NOT_FOUND_HINT: Final = (
    "no element matched before the timeout: check the selector, wait for the content to "
    "load first, or use page.frame(...) for content inside an <iframe>"
)
_BASE: Final = frozenset(
    {
        Capability.CONTEXTS,
        Capability.NETWORK_INTERCEPT,
        Capability.NETWORK_EVENTS,
        Capability.EXTRA_HEADERS,
        Capability.DIALOGS,
        Capability.INIT_SCRIPTS,
        Capability.PDF,
    }
)
_MAC: Final = sys.platform == "darwin"


def _seconds(ms: float | None, default_ms: float) -> float:
    return (default_ms if ms is None else ms) / 1000


def _function(expression: str, params: str) -> str:
    """A function running a user expression that may itself be a function."""
    return (
        f"async function({params}) {{ const __nauto_value = ({expression});"
        f" return typeof __nauto_value === 'function' ? await __nauto_value({params}) :"
        " __nauto_value; }"
    )


_HISTORY_NOT_READY: Final = frozenset({"timeout", "no such history entry"})


@dataclass(frozen=True, slots=True)
class BidiTarget:
    """The ``native`` object of WebDriver pages and contexts: the BiDi connection and the
    browsing context (or user context) id, for raw commands."""

    connection: BidiConnection
    id: str


# ---------------------------------------------------------------- locators
def _quoted(body: str) -> tuple[str, bool] | None:
    match = re.fullmatch(r"""\s*(["'])(.*)\1([is]?)\s*""", body, re.S)
    if match is None:
        return None
    return match[2], match[3] != "i"


def _engine_part(part: Engine) -> dict[str, Any]:
    name, body = part.name, part.body
    if name == "text":
        regex = re.fullmatch(r"/(.*)/([a-z]*)", body, re.S)
        if regex:
            return {"kind": "text", "value": {"regex": regex[1], "flags": regex[2]}, "exact": False}
        quoted = _quoted(body)
        if quoted:
            return {"kind": "text", "value": quoted[0], "exact": quoted[1]}
        return {"kind": "text", "value": body, "exact": False}
    if name == "role":
        match = re.fullmatch(r"\s*([\w-]+)\s*(?:\[\s*name\s*=\s*(.+?)\s*\])?\s*", body, re.S)
        if match is None:
            raise UnsupportedError(f"role={body}: only role=<role>[name=...] is supported")
        quoted = _quoted(match[2]) if match[2] else None
        name_value = quoted[0] if quoted else match[2]
        exact = bool(quoted and quoted[1] and match[2].rstrip().endswith("s"))
        return {"kind": "role", "role": match[1], "name": name_value, "exact": exact}
    if name in {"id", "data-testid", "data-test-id", "data-test"}:
        return {"kind": "attr", "name": name, "value": body}
    raise UnsupportedError(
        f"the {name}= selector engine is Playwright's; the webdriver driver does not have it",
        hint="use CSS, XPath, text=, role=, or get_by_text/get_by_role/get_by_label",
        details={"engine": name},
    )


def _js_part(part: Part) -> dict[str, Any]:
    match part:
        case Css(selector=selector):
            return {"kind": "css", "value": selector}
        case XPath(expression=expression):
            return {"kind": "xpath", "value": expression}
        case Text(text=text, exact=exact):
            return {"kind": "text", "value": text, "exact": exact}
        case Role(role=role, name=name, exact=exact):
            return {"kind": "role", "role": role, "name": name, "exact": exact}
        case Label(text=text, exact=exact):
            return {"kind": "label", "value": text, "exact": exact}
        case Placeholder(text=text, exact=exact):
            return {"kind": "placeholder", "value": text, "exact": exact}
        case TestId(value=value):
            return {"kind": "attr", "name": "data-testid", "value": value}
        case Ref(ref=ref):
            return {"kind": "attr", "name": "data-nauto-ref", "value": ref}
        case HasText(text=text):
            return {"kind": "hastext", "value": text}
        case Nth(index=index):
            return {"kind": "nth", "index": index}
        case Engine():
            return _engine_part(part)
    raise TypeError(f"unexpected locator part {part!r}")


def _segments(locator: Locator) -> list[list[dict[str, Any]]]:
    segments: list[list[dict[str, Any]]] = [[]]
    for part in locator.parts:
        if isinstance(part, Frame):
            segments.append([])
        else:
            segments[-1].append(_js_part(part))
    if not segments[-1]:
        raise ConfigError("a locator ending with frame() matches no element")
    return segments


def _node_ids(remote: Mapping[str, Any]) -> list[str]:
    items = remote.get("value") or [] if remote.get("type") == "array" else []
    return [str(item["sharedId"]) for item in items if item.get("type") == "node"]


def _ref(shared_id: str) -> dict[str, str]:
    return {"sharedId": shared_id}


# ---------------------------------------------------------------- events
class _Request:
    """A request paused by nauto's network intercept."""

    def __init__(self, page: WebDriverPage, params: Mapping[str, Any]) -> None:
        self._page = page
        self._request = params["request"]
        self.settled = False

    @property
    def url(self) -> str:
        return str(self._request.get("url", ""))

    @property
    def method(self) -> str:
        return str(self._request.get("method", "GET"))

    @property
    def resource_type(self) -> str:
        return resource_type(self._request)

    async def abort(self) -> None:
        self.settled = True
        await self._page._browser._send(
            "network.failRequest", {"request": self._request["request"]}
        )

    async def fulfill(
        self, *, status: int, headers: Mapping[str, str], body: bytes, content_type: str
    ) -> None:
        self.settled = True
        merged = {"content-type": content_type, **dict(headers)}
        await self._page._browser._send(
            "network.provideResponse",
            {
                "request": self._request["request"],
                "statusCode": status,
                "headers": [
                    {"name": k, "value": {"type": "string", "value": v}} for k, v in merged.items()
                ],
                "body": {"type": "base64", "value": base64.b64encode(body).decode()},
            },
        )

    async def fallback(self) -> None:
        return  # the next handler (or the network) decides


class _Response:
    def __init__(self, browser: WebDriverBrowser, params: Mapping[str, Any]) -> None:
        self._browser = browser
        self._request = params.get("request", {})
        self._response = params.get("response", {})

    @property
    def url(self) -> str:
        return str(self._response.get("url") or self._request.get("url", ""))

    @property
    def status(self) -> int:
        return int(self._response.get("status", 0))

    @property
    def method(self) -> str:
        return str(self._request.get("method", "GET"))

    @property
    def headers(self) -> Mapping[str, str]:
        return {
            str(h.get("name", "")).lower(): str((h.get("value") or {}).get("value", ""))
            for h in self._response.get("headers", [])
        }

    async def body(self) -> bytes:
        collector = self._browser._collector
        if collector is None:
            return b""
        try:
            result = await self._browser._send(
                "network.getData",
                {
                    "dataType": "response",
                    "request": self._request.get("request"),
                    "collector": collector,
                },
            )
        except ActionError:
            return b""
        data = result.get("bytes", {})
        if data.get("type") == "base64":
            return base64.b64decode(data.get("value", ""))
        return str(data.get("value", "")).encode("utf-8")


class _Dialog:
    def __init__(self, page: WebDriverPage, params: Mapping[str, Any]) -> None:
        self._page = page
        self.type = str(params.get("type", "alert"))
        self.message = str(params.get("message", ""))

    async def accept(self, text: str = "") -> None:
        params: dict[str, Any] = {"context": self._page.id, "accept": True}
        if self.type == "prompt":
            params["userText"] = text
        await self._page._browser._send("browsingContext.handleUserPrompt", params)

    async def dismiss(self) -> None:
        await self._page._browser._send(
            "browsingContext.handleUserPrompt", {"context": self._page.id, "accept": False}
        )


# ---------------------------------------------------------------- pages
class WebDriverPage:
    """A top-level browsing context behind the :class:`~nauto.drivers.base.PageHandle`
    port."""

    def __init__(
        self, context: WebDriverContext, context_id: str, url: str = "about:blank"
    ) -> None:
        self._context = context
        self._browser = context._browser
        self.id = context_id
        self._url = url
        self.closed = False
        self.routes: list[tuple[UrlMatcher, RouteHandler]] = []
        self.headers: dict[str, str] = {}
        self._responses: list[Callable[[ResponseEvent], None]] = []
        self._dialogs: Callable[[DialogEvent], Awaitable[None]] | None = None
        self._mouse = (0.0, 0.0)
        self.inflight: set[str] = set()
        self.last_network = time.monotonic()

    def __repr__(self) -> str:
        return f"<WebDriverPage {self._url}>"

    # --- plumbing
    @property
    def _timeout_ms(self) -> float:
        return self._context.options.timeout_ms

    @property
    def _navigation_ms(self) -> float:
        return self._context.options.navigation_timeout_ms

    async def _send(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if self.closed:
            raise ActionError("the page has been closed", code=ErrorCode.PAGE_CLOSED)
        return await self._browser._send(method, params)

    async def _call(
        self,
        function: str,
        arguments: Sequence[Any] = (),
        *,
        context: str | None = None,
        sandbox: bool = True,
        raw: bool = False,
    ) -> Any:
        target: dict[str, Any] = {"context": context or self.id}
        if sandbox:
            target["sandbox"] = SANDBOX
        result = await self._send(
            "script.callFunction",
            {
                "functionDeclaration": function,
                "target": target,
                "arguments": [serialize(argument) for argument in arguments],
                "awaitPromise": True,
                "resultOwnership": "none",
                "serializationOptions": {"maxDomDepth": 0, "maxObjectDepth": 32},
            },
        )
        if result.get("type") == "exception":
            details = result.get("exceptionDetails", {})
            text = str(details.get("text", "JavaScript error")).splitlines()[0]
            raise ActionError(text.removeprefix("Error: "), details={"javascript": True})
        remote = result.get("result", {})
        return remote if raw else deserialize(remote)

    async def _engine(
        self, op: str, *args: Any, context: str | None = None, raw: bool = False
    ) -> Any:
        for _ in range(2):
            value = await self._call(_CALL_ENGINE, [op, *args], context=context, raw=True)
            if value.get("type") == "string" and value.get("value") == "__nauto_missing__":
                await self._send(
                    "script.evaluate",
                    {
                        "expression": _ENGINE,
                        "target": {"context": context or self.id, "sandbox": SANDBOX},
                        "awaitPromise": False,
                    },
                )
                continue
            return value if raw else deserialize(value)
        raise ActionError("could not install nauto's page engine")

    async def _query(self, context: str, parts: list[dict[str, Any]]) -> list[str]:
        remote = await self._engine("query", parts, None, context=context, raw=True)
        return _node_ids(remote)

    async def _resolve(self, locator: Locator) -> tuple[str, list[str]]:
        """The browsing context and the elements ``locator`` matches now."""
        segments = _segments(locator)
        context = self.id
        for segment in segments[:-1]:
            frames = await self._query(context, segment)
            if not frames:
                return context, []
            if len(frames) > 1:
                await self._ambiguous(context, frames)
            window = await self._call("el => el.contentWindow", [_ref(frames[0])], context=context)
            if not isinstance(window, str):
                raise ActionError("the element is not a frame", code=ErrorCode.ACTION_FAILED)
            context = window
        return context, await self._query(context, segments[-1])

    async def _ambiguous(self, context: str, ids: list[str]) -> None:
        described = []
        for shared_id in ids[:5]:
            with contextlib.suppress(ActionError):
                described.append(
                    str(await self._engine("describe", _ref(shared_id), context=context))
                )
        raise ActionError(
            f"matches {len(ids)} elements, but this needs exactly one",
            code=ErrorCode.AMBIGUOUS_LOCATOR,
            hint="use .first or .nth(i), or a more specific selector"
            + ("; it matched: " + "; ".join(described) if described else ""),
            details={"count": len(ids), "candidates": described},
        )

    async def _element(
        self,
        locator: Locator,
        timeout_ms: float | None,
        *,
        visible: bool = False,
        enabled: bool = False,
        editable: bool = False,
        pointer: bool = False,
        position: tuple[float, float] | None = None,
        strict: bool = True,
    ) -> tuple[str, str, dict[str, Any]]:
        """Wait until ``locator`` resolves to one element that passes the checks; return
        its browsing context, shared id and the engine's report (its centre)."""
        seconds = _seconds(timeout_ms, self._timeout_ms)
        deadline = time.monotonic() + seconds
        checks: dict[str, Any] = {
            "visible": visible or pointer,
            "enabled": enabled,
            "editable": editable,
            "pointer": pointer,
        }
        if position is not None:
            checks["dx"], checks["dy"] = position
        pause = 0.02
        while True:
            reason: str | None = None
            try:
                context, ids = await self._resolve(locator)
            except BidiError:
                context, ids = self.id, []
            if len(ids) > 1 and strict and not locator.is_single:
                await self._ambiguous(context, ids)
            if ids:
                try:
                    report = await self._engine("actionable", _ref(ids[0]), checks, context=context)
                except BidiError:
                    report = {"ok": False, "reason": "element is not attached"}
                if report.get("ok"):
                    return context, ids[0], report
                reason = str(report.get("reason"))
            if time.monotonic() >= deadline:
                message = f"timed out after {seconds:g}s"
                if reason is None:
                    raise NautoTimeoutError(
                        message,
                        code=ErrorCode.ELEMENT_NOT_FOUND,
                        hint=_NOT_FOUND_HINT,
                        details={"waiting_for": locator.describe()},
                    )
                raise NautoTimeoutError(
                    f"{message}: {reason}",
                    code=ErrorCode.ELEMENT_NOT_ACTIONABLE,
                    hint=f"the element is there but {reason}",
                    details={"reason": reason},
                )
            await asyncio.sleep(pause)
            pause = min(pause * 2, 0.2)

    async def _attached(self, locator: Locator, timeout_ms: float | None) -> tuple[str, str]:
        context, shared_id, _ = await self._element(locator, timeout_ms)
        return context, shared_id

    async def _on_element(
        self, locator: Locator, function: str, *args: Any, timeout_ms: float | None
    ) -> Any:
        context, shared_id = await self._attached(locator, timeout_ms)
        return await self._call(function, [_ref(shared_id), *args], context=context)

    # --- identity
    @property
    def capabilities(self) -> Capabilities:
        return self._context.capabilities

    @property
    def url(self) -> str:
        return self._url

    @property
    def native(self) -> BidiTarget:
        return BidiTarget(self._browser._connection, self.id)

    def is_closed(self) -> bool:
        return self.closed

    async def _refresh_url(self) -> str:
        with contextlib.suppress(ActionError):
            tree = await self._send("browsingContext.getTree", {"root": self.id, "maxDepth": 0})
            contexts = tree.get("contexts") or []
            if contexts:
                self._url = str(contexts[0].get("url", self._url))
        return self._url

    async def title(self) -> str:
        return str(await self._call("() => document.title", sandbox=False) or "")

    async def content(self) -> str:
        return str(
            await self._call(
                "() => (document.doctype ? new XMLSerializer().serializeToString(document.doctype)"
                " : '') + document.documentElement.outerHTML",
                sandbox=False,
            )
        )

    async def close(self) -> None:
        if not self.closed:
            await self._send("browsingContext.close", {"context": self.id})
            self.closed = True

    async def bring_to_front(self) -> None:
        await self._send("browsingContext.activate", {"context": self.id})

    # --- navigation
    async def _navigate(
        self, method: str, params: dict[str, Any], wait_until: WaitUntil, timeout_ms: float | None
    ) -> None:
        seconds = _seconds(timeout_ms, self._navigation_ms)
        params["wait"] = _WAIT.get(wait_until, "complete")
        try:
            async with asyncio.timeout(seconds):
                result = await self._send(method, params)
                if "url" in result:
                    self._url = str(result["url"])
                if wait_until == "networkidle":
                    await self._network_idle()
        except TimeoutError:
            raise NautoTimeoutError(
                f"timed out after {seconds:g}s", code=ErrorCode.TIMEOUT
            ) from None
        except BidiError as exc:
            text = str(exc)
            if "NS_ERROR" in text or "net::" in text or "error page" in text.lower():
                reason = re.sub(r"^unknown error: (?:Error: )?", "", text)
                raise ActionError(
                    reason,
                    code=ErrorCode.NAVIGATION_FAILED,
                    hint="the connection failed or was refused (by the server, or by nauto's "
                    "network policy when host filtering is on)",
                ) from None
            raise
        await self._refresh_url()

    async def goto(self, url: str, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._navigate(
            "browsingContext.navigate", {"context": self.id, "url": url}, wait_until, timeout_ms
        )

    async def reload(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._navigate("browsingContext.reload", {"context": self.id}, wait_until, timeout_ms)

    async def _traverse(self, delta: int, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        before = await self._refresh_url()
        deadline = time.monotonic() + _seconds(timeout_ms, self._navigation_ms)
        while True:
            try:
                await self._send(
                    "browsingContext.traverseHistory", {"context": self.id, "delta": delta}
                )
                break
            except BidiError as exc:
                # Right after a navigation, Firefox may not have recorded the new history
                # entry yet ("History was not updated ...", "no such history entry"). Retry
                # within the timeout; if the page moved after all, it is done (never
                # traverse twice).
                if exc.details.get("error") not in _HISTORY_NOT_READY:
                    raise
                await asyncio.sleep(0.1)
                if await self._refresh_url() != before:
                    break
                if time.monotonic() >= deadline:
                    raise
        while await self._refresh_url() == before and time.monotonic() < deadline:  # noqa: ASYNC110 - polls the browser
            await asyncio.sleep(0.05)
        if wait_until != "commit":
            await self.wait_for_load_state(
                "load" if wait_until == "load" else wait_until,
                timeout_ms=timeout_ms,
            )

    async def back(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._traverse(-1, wait_until, timeout_ms)

    async def forward(self, *, wait_until: WaitUntil, timeout_ms: float | None) -> None:
        await self._traverse(1, wait_until, timeout_ms)

    async def wait_for_url(
        self, matcher: UrlMatcher, *, wait_until: WaitUntil, timeout_ms: float | None
    ) -> None:
        seconds = _seconds(timeout_ms, self._navigation_ms)
        deadline = time.monotonic() + seconds
        while not matcher(await self._refresh_url()):
            if time.monotonic() >= deadline:
                raise NautoTimeoutError(f"timed out after {seconds:g}s", code=ErrorCode.TIMEOUT)
            await asyncio.sleep(0.05)
        if wait_until != "commit":
            remaining = max(deadline - time.monotonic(), 0.1) * 1000
            await self.wait_for_load_state(wait_until, timeout_ms=remaining)

    async def wait_for_load_state(self, state: LoadState, *, timeout_ms: float | None) -> None:
        seconds = _seconds(timeout_ms, self._navigation_ms)
        wanted = ("complete",) if state in ("load", "networkidle") else ("interactive", "complete")
        deadline = time.monotonic() + seconds
        while True:
            with contextlib.suppress(ActionError):
                if await self._call("() => document.readyState", sandbox=False) in wanted:
                    break
            if time.monotonic() >= deadline:
                raise NautoTimeoutError(f"timed out after {seconds:g}s", code=ErrorCode.TIMEOUT)
            await asyncio.sleep(0.05)
        if state == "networkidle":
            async with asyncio.timeout(max(deadline - time.monotonic(), 0.1)):
                await self._network_idle()

    async def _network_idle(self) -> None:
        while self.inflight or time.monotonic() - self.last_network < _IDLE_SECONDS:  # noqa: ASYNC110
            await asyncio.sleep(0.05)

    async def expect_title(self, title: str | re.Pattern[str], *, timeout_ms: float | None) -> None:
        seconds = _seconds(timeout_ms, self._timeout_ms)
        deadline = time.monotonic() + seconds
        while True:
            actual = await self.title()
            if (
                (title.search(actual) is not None)
                if isinstance(title, re.Pattern)
                else actual == title
            ):
                return
            if time.monotonic() >= deadline:
                shown = title.pattern if isinstance(title, re.Pattern) else title
                raise CheckError(f"expected title {shown!r}, got {actual!r}")
            await asyncio.sleep(0.1)

    # --- JavaScript
    async def evaluate(self, expression: str, arg: Any = None) -> Any:
        return await self._call(_function(expression, "arg"), [arg], sandbox=False)

    # --- elements: queries
    async def count(self, locator: Locator) -> int:
        return len((await self._resolve(locator))[1])

    async def is_visible(self, locator: Locator) -> bool:
        context, ids = await self._resolve(locator)
        if not ids:
            return False
        return bool(await self._engine("isVisible", _ref(ids[0]), context=context))

    async def evaluate_all(self, locator: Locator, expression: str, arg: Any = None) -> Any:
        context, ids = await self._resolve(locator)
        return await self._call(
            _function(expression, "els, arg"),
            [[_ref(shared_id) for shared_id in ids], arg],
            context=context,
            sandbox=False,
        )

    # --- elements: reads
    async def wait_for(
        self, locator: Locator, *, state: ElementState, timeout_ms: float | None
    ) -> None:
        seconds = _seconds(timeout_ms, self._timeout_ms)
        deadline = time.monotonic() + seconds
        while True:
            context, ids = await self._resolve(locator)
            visible = bool(ids) and bool(
                await self._engine("isVisible", _ref(ids[0]), context=context)
            )
            done = {
                "attached": bool(ids),
                "detached": not ids,
                "visible": visible,
                "hidden": not visible,
            }[state]
            if done:
                return
            if time.monotonic() >= deadline:
                missing = state in ("attached", "visible") and not ids
                raise NautoTimeoutError(
                    f"timed out after {seconds:g}s",
                    code=ErrorCode.ELEMENT_NOT_FOUND if missing else ErrorCode.TIMEOUT,
                    hint=_NOT_FOUND_HINT if missing else None,
                    details={"waiting_for": f"{locator.describe()} to be {state}"},
                )
            await asyncio.sleep(0.05)

    async def inner_text(self, locator: Locator, *, timeout_ms: float | None) -> str:
        return str(await self._on_element(locator, "el => el.innerText", timeout_ms=timeout_ms))

    async def inner_html(self, locator: Locator, *, timeout_ms: float | None) -> str:
        return str(await self._on_element(locator, "el => el.innerHTML", timeout_ms=timeout_ms))

    async def attribute(
        self, locator: Locator, name: str, *, timeout_ms: float | None
    ) -> str | None:
        value = await self._on_element(
            locator, "(el, name) => el.getAttribute(name)", name, timeout_ms=timeout_ms
        )
        return None if value is None else str(value)

    async def input_value(self, locator: Locator, *, timeout_ms: float | None) -> str:
        return str(
            await self._on_element(
                locator,
                "el => { if (!('value' in el) || el.tagName === 'BUTTON') throw new Error("
                "'Not an <input>, <textarea> or <select> element'); return el.value; }",
                timeout_ms=timeout_ms,
            )
        )

    async def is_enabled(self, locator: Locator, *, timeout_ms: float | None) -> bool:
        context, shared_id = await self._attached(locator, timeout_ms)
        return bool(await self._engine("isEnabled", _ref(shared_id), context=context))

    async def is_checked(self, locator: Locator, *, timeout_ms: float | None) -> bool:
        return bool(
            await self._on_element(
                locator,
                "el => el.checked ?? el.getAttribute('aria-checked') === 'true'",
                timeout_ms=timeout_ms,
            )
        )

    async def bounding_box(
        self, locator: Locator, *, timeout_ms: float | None
    ) -> dict[str, float] | None:
        box = await self._on_element(
            locator,
            "el => { const r = el.getBoundingClientRect(); return r.width && r.height ?"
            " {x: r.x, y: r.y, width: r.width, height: r.height} : null; }",
            timeout_ms=timeout_ms,
        )
        return None if box is None else {key: float(value) for key, value in box.items()}

    async def evaluate_element(
        self, locator: Locator, expression: str, arg: Any = None, *, timeout_ms: float | None
    ) -> Any:
        context, shared_id = await self._attached(locator, timeout_ms)
        return await self._call(
            _function(expression, "el, arg"), [_ref(shared_id), arg], context=context, sandbox=False
        )

    async def screenshot_element(self, locator: Locator, *, timeout_ms: float | None) -> bytes:
        context, shared_id, _ = await self._element(locator, timeout_ms, visible=True)
        await self._engine(
            "actionable", _ref(shared_id), {"visible": True, "pointer": False}, context=context
        )
        await self._call(
            "el => el.scrollIntoView({block: 'center'})", [_ref(shared_id)], context=context
        )
        result = await self._send(
            "browsingContext.captureScreenshot",
            {"context": context, "clip": {"type": "element", "element": _ref(shared_id)}},
        )
        return base64.b64decode(result["data"])

    # --- elements: actions
    async def _pointer(
        self, context: str, actions: list[dict[str, Any]], modifiers: Sequence[Modifier] = ()
    ) -> None:
        keys = [key_value(name, mac=_MAC) for name in modifiers]
        pointer = [{"type": "pause", "duration": 0}] * len(keys) + actions
        pointer += [{"type": "pause", "duration": 0}] * len(keys)
        sources: list[dict[str, Any]] = [
            {
                "type": "pointer",
                "id": "mouse",
                "parameters": {"pointerType": "mouse"},
                "actions": pointer,
            }
        ]
        if keys:
            key_list: list[dict[str, Any]] = [{"type": "keyDown", "value": key} for key in keys]
            key_list += [{"type": "pause", "duration": 0}] * len(actions)
            key_list += [{"type": "keyUp", "value": key} for key in reversed(keys)]
            sources.append({"type": "key", "id": "keyboard", "actions": key_list})
        await self._send("input.performActions", {"context": context, "actions": sources})

    def _track(
        self, context: str, report: Mapping[str, Any], position: tuple[float, float] | None
    ) -> None:
        """Remember where an element action left the pointer (top-level pages only)."""
        if context != self.id:
            return
        width, height = float(report.get("width", 0)), float(report.get("height", 0))
        x, y = position if position is not None else (width / 2, height / 2)
        self._mouse = (float(report.get("left", 0)) + x, float(report.get("top", 0)) + y)

    @staticmethod
    def _move_to(
        shared_id: str, report: Mapping[str, Any], position: tuple[float, float] | None
    ) -> dict[str, Any]:
        dx = dy = 0.0
        if position is not None:
            dx = position[0] - float(report.get("width", 0)) / 2
            dy = position[1] - float(report.get("height", 0)) / 2
        return {
            "type": "pointerMove",
            "x": round(dx),
            "y": round(dy),
            "origin": {"type": "element", "element": _ref(shared_id)},
        }

    async def click(
        self,
        locator: Locator,
        *,
        button: MouseButton,
        click_count: int,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        force: bool,
        timeout_ms: float | None,
    ) -> None:
        context, shared_id, report = await self._element(
            locator, timeout_ms, pointer=not force, enabled=not force, position=position
        )
        number = _BUTTONS[button]
        actions = [self._move_to(shared_id, report, position)]
        for _ in range(click_count):
            actions += [
                {"type": "pointerDown", "button": number},
                {"type": "pointerUp", "button": number},
            ]
        await self._pointer(context, actions, modifiers)
        self._track(context, report, position)

    async def dblclick(
        self,
        locator: Locator,
        *,
        button: MouseButton,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None:
        await self.click(
            locator,
            button=button,
            click_count=2,
            modifiers=modifiers,
            position=position,
            force=False,
            timeout_ms=timeout_ms,
        )

    async def hover(
        self,
        locator: Locator,
        *,
        modifiers: Sequence[Modifier],
        position: tuple[float, float] | None,
        timeout_ms: float | None,
    ) -> None:
        context, shared_id, report = await self._element(
            locator, timeout_ms, pointer=True, position=position
        )
        await self._pointer(context, [self._move_to(shared_id, report, position)], modifiers)
        self._track(context, report, position)

    async def fill(self, locator: Locator, value: str, *, timeout_ms: float | None) -> None:
        context, shared_id, _ = await self._element(
            locator, timeout_ms, visible=True, enabled=True, editable=True
        )
        await self._engine("setValue", _ref(shared_id), value, context=context)

    async def _focus(self, locator: Locator, timeout_ms: float | None) -> str:
        context, shared_id, _ = await self._element(locator, timeout_ms, visible=True)
        await self._call("el => el.focus()", [_ref(shared_id)], context=context)
        return context

    async def type(
        self, locator: Locator, text: str, *, delay_ms: float, timeout_ms: float | None
    ) -> None:
        context = await self._focus(locator, timeout_ms)
        await self._keys(context, _typing(text, delay_ms))

    async def press(self, locator: Locator, key: str, *, timeout_ms: float | None) -> None:
        context = await self._focus(locator, timeout_ms)
        await self._keys(context, key_actions(key, mac=_MAC))

    async def clear(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self.fill(locator, "", timeout_ms=timeout_ms)

    async def set_checked(
        self, locator: Locator, checked: bool, *, timeout_ms: float | None
    ) -> None:
        if await self.is_checked(locator, timeout_ms=timeout_ms) == checked:
            return
        await self.click(
            locator,
            button="left",
            click_count=1,
            modifiers=(),
            position=None,
            force=False,
            timeout_ms=timeout_ms,
        )
        if await self.is_checked(locator, timeout_ms=timeout_ms) != checked:
            raise ActionError("clicking did not change the checked state")

    async def select_option(
        self,
        locator: Locator,
        *,
        value: str | Sequence[str] | None,
        label: str | Sequence[str] | None,
        index: int | Sequence[int] | None,
        timeout_ms: float | None,
    ) -> list[str]:
        def listed(item: Any) -> list[Any] | None:
            if item is None:
                return None
            return [item] if isinstance(item, str | int) else list(item)

        context, shared_id, _ = await self._element(locator, timeout_ms, visible=True, enabled=True)
        chosen = await self._engine(
            "selectOptions",
            _ref(shared_id),
            listed(value),
            listed(label),
            listed(index),
            context=context,
        )
        return [str(item) for item in chosen or []]

    async def set_input_files(
        self, locator: Locator, files: Sequence[Path], *, timeout_ms: float | None
    ) -> None:
        context, shared_id = await self._attached(locator, timeout_ms)
        await self._send(
            "input.setFiles",
            {
                "context": context,
                "element": _ref(shared_id),
                "files": await asyncio.to_thread(lambda: [str(Path(f).resolve()) for f in files]),
            },
        )

    async def focus(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._on_element(locator, "el => el.focus()", timeout_ms=timeout_ms)

    async def blur(self, locator: Locator, *, timeout_ms: float | None) -> None:
        await self._on_element(locator, "el => el.blur()", timeout_ms=timeout_ms)

    async def scroll_into_view(self, locator: Locator, *, timeout_ms: float | None) -> None:
        context, shared_id, _ = await self._element(locator, timeout_ms, visible=True)
        await self._call(
            "el => el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'})",
            [_ref(shared_id)],
            context=context,
        )

    async def drag_to(
        self, source: Locator, target: Locator, *, steps: int, timeout_ms: float | None
    ) -> None:
        context, source_id, report = await self._element(source, timeout_ms, pointer=True)
        target_context, target_id, target_report = await self._element(
            target, timeout_ms, visible=True
        )
        draggable = await self._call(
            "el => el.draggable === true", [_ref(source_id)], context=context
        )
        if draggable and target_context == context:
            await self._engine("html5Drag", _ref(source_id), _ref(target_id), context=context)
            return
        actions = [self._move_to(source_id, report, None), {"type": "pointerDown", "button": 0}]
        for _ in range(max(steps, 1)):
            move = self._move_to(target_id, target_report, None)
            move["duration"] = 20
            actions.append(move)
        actions.append({"type": "pointerUp", "button": 0})
        await self._pointer(context, actions)

    async def dispatch_event(
        self, locator: Locator, event: str, init: Mapping[str, Any], *, timeout_ms: float | None
    ) -> None:
        context, shared_id = await self._attached(locator, timeout_ms)
        await self._engine(
            "dispatch", _ref(shared_id), event, dict(init), not is_ui_event(event), context=context
        )

    # --- expectations
    async def expect(
        self, locator: Locator, condition: Condition, *, timeout_ms: float | None
    ) -> None:
        seconds = _seconds(timeout_ms, self._timeout_ms)
        deadline = time.monotonic() + seconds
        while True:
            held, actual = await self._holds(locator, condition)
            if held:
                return
            if time.monotonic() >= deadline:
                raise CheckError(f"{_describe(condition)} | Actual value: {actual}")
            await asyncio.sleep(0.1)

    async def _holds(self, locator: Locator, condition: Condition) -> tuple[bool, Any]:
        context, ids = await self._resolve(locator)
        if isinstance(condition, Count):
            return len(ids) == condition.count, len(ids)
        if len(ids) > 1 and not locator.is_single and not isinstance(condition, Visible | Hidden):
            await self._ambiguous(context, ids)
        first = _ref(ids[0]) if ids else None
        visible = first is not None and bool(
            await self._engine("isVisible", first, context=context)
        )
        match condition:
            case Visible():
                return visible, "visible" if visible else "hidden"
            case Hidden():
                return not visible, "visible" if visible else "hidden"
            case _ if first is None:
                return False, "<element not found>"
            case TextMatches(text=text, exact=exact):
                actual = str(
                    await self._call(
                        "el => (el.textContent || '').replace(/\\s+/g, ' ').trim()",
                        [first],
                        context=context,
                    )
                )
                if isinstance(text, re.Pattern):
                    return text.search(actual) is not None, actual
                wanted = " ".join(text.split())
                return (actual == wanted) if exact else (wanted in actual), actual
            case ValueMatches(value=value):
                actual = str(await self._call("el => el.value", [first], context=context))
                if isinstance(value, re.Pattern):
                    return value.search(actual) is not None, actual
                return actual == value, actual
            case Checked(checked=checked):
                actual_checked = bool(
                    await self._call("el => !!el.checked", [first], context=context)
                )
                return actual_checked == checked, actual_checked

    # --- keyboard and mouse
    async def _keys(self, context: str, actions: list[dict[str, Any]]) -> None:
        await self._send(
            "input.performActions",
            {
                "context": context,
                "actions": [{"type": "key", "id": "keyboard", "actions": actions}],
            },
        )

    async def key_press(self, key: str) -> None:
        await self._keys(self.id, key_actions(key, mac=_MAC))

    async def key_type(self, text: str, *, delay_ms: float) -> None:
        await self._keys(self.id, _typing(text, delay_ms))

    async def key_down(self, key: str) -> None:
        await self._keys(self.id, [{"type": "keyDown", "value": key_value(key, mac=_MAC)}])

    async def key_up(self, key: str) -> None:
        await self._keys(self.id, [{"type": "keyUp", "value": key_value(key, mac=_MAC)}])

    async def _mouse_actions(self, actions: list[dict[str, Any]]) -> None:
        await self._pointer(self.id, actions)

    async def mouse_move(self, x: float, y: float, *, steps: int) -> None:
        start_x, start_y = self._mouse
        moves = []
        for step in range(1, max(steps, 1) + 1):
            fraction = step / max(steps, 1)
            moves.append(
                {
                    "type": "pointerMove",
                    "x": round(start_x + (x - start_x) * fraction),
                    "y": round(start_y + (y - start_y) * fraction),
                    "origin": "viewport",
                }
            )
        await self._mouse_actions(moves)
        self._mouse = (x, y)

    async def mouse_down(self, *, button: MouseButton) -> None:
        await self._mouse_actions([{"type": "pointerDown", "button": _BUTTONS[button]}])

    async def mouse_up(self, *, button: MouseButton) -> None:
        await self._mouse_actions([{"type": "pointerUp", "button": _BUTTONS[button]}])

    async def mouse_click(
        self, x: float, y: float, *, button: MouseButton, click_count: int
    ) -> None:
        number = _BUTTONS[button]
        actions: list[dict[str, Any]] = [
            {"type": "pointerMove", "x": round(x), "y": round(y), "origin": "viewport"}
        ]
        for _ in range(click_count):
            actions += [
                {"type": "pointerDown", "button": number},
                {"type": "pointerUp", "button": number},
            ]
        await self._mouse_actions(actions)
        self._mouse = (x, y)

    async def mouse_wheel(self, dx: float, dy: float) -> None:
        x, y = self._mouse
        await self._send(
            "input.performActions",
            {
                "context": self.id,
                "actions": [
                    {
                        "type": "wheel",
                        "id": "wheel",
                        "actions": [
                            {
                                "type": "scroll",
                                "x": round(x),
                                "y": round(y),
                                "deltaX": round(dx),
                                "deltaY": round(dy),
                                "origin": "viewport",
                            }
                        ],
                    }
                ],
            },
        )

    # --- viewport and capture
    async def set_viewport(self, width: int, height: int) -> None:
        await self._send(
            "browsingContext.setViewport",
            {"context": self.id, "viewport": {"width": width, "height": height}},
        )

    async def screenshot(self, *, full_page: bool, timeout_ms: float | None) -> bytes:
        result = await self._send(
            "browsingContext.captureScreenshot",
            {"context": self.id, "origin": "document" if full_page else "viewport"},
        )
        return base64.b64decode(result["data"])

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes:
        async with asyncio.timeout(timeout_ms / 1000):
            result = await self._send(
                "browsingContext.captureScreenshot",
                {"context": self.id, "format": {"type": "image/jpeg", "quality": quality / 100}},
            )
        return base64.b64decode(result["data"])

    async def pdf(self) -> bytes:
        result = await self._send("browsingContext.print", {"context": self.id, "background": True})
        return base64.b64decode(result["data"])

    async def expect_download(
        self, trigger: Callable[[], Awaitable[None]], *, timeout_ms: float
    ) -> Any:
        raise UnsupportedError(
            "the webdriver driver cannot save downloads yet", details={"capability": "downloads"}
        )

    # --- network and events
    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None:
        await self._browser._intercept()
        self.routes.append((matcher, handler))

    async def set_extra_headers(self, headers: Mapping[str, str]) -> None:
        await self._browser._intercept()
        self.headers = dict(headers)

    def on_response(self, callback: Callable[[ResponseEvent], None]) -> None:
        self._responses.append(callback)
        self._browser._collect_soon()

    def on_dialog(self, callback: Callable[[DialogEvent], Awaitable[None]]) -> None:
        self._dialogs = callback

    # --- events from the browser
    def _prompt(self, params: Mapping[str, Any]) -> None:
        dialog = _Dialog(self, params)
        handler = self._dialogs
        task = handler(dialog) if handler is not None else dialog.dismiss()
        self._browser._spawn(task)

    def _response(self, params: Mapping[str, Any]) -> None:
        for callback in self._responses:
            callback(_Response(self._browser, params))


def _typing(text: str, delay_ms: float) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for char in text:
        value = "" if char == "\n" else char
        actions += [{"type": "keyDown", "value": value}, {"type": "keyUp", "value": value}]
        if delay_ms:
            actions.append({"type": "pause", "duration": round(delay_ms)})
    return actions


def _describe(condition: Condition) -> str:
    match condition:
        case Visible():
            return "expected to be visible"
        case Hidden():
            return "expected to be hidden"
        case TextMatches(text=text, exact=exact):
            shown = text.pattern if isinstance(text, re.Pattern) else text
            return f"expected to {'have' if exact else 'contain'} text {shown!r}"
        case ValueMatches(value=value):
            shown = value.pattern if isinstance(value, re.Pattern) else value
            return f"expected to have value {shown!r}"
        case Checked(checked=checked):
            return f"expected to be {'checked' if checked else 'unchecked'}"
        case Count(count=count):
            return f"expected to have count {count}"


# ---------------------------------------------------------------- contexts
class WebDriverContext:
    """A BiDi user context behind the :class:`~nauto.drivers.base.ContextHandle` port."""

    def __init__(
        self, browser: WebDriverBrowser, user_context: str, options: ContextOptions
    ) -> None:
        self._browser = browser
        self.id = user_context
        self.options = options
        self.capabilities = browser.capabilities
        self._pages: dict[str, WebDriverPage] = {}
        self._listeners: list[Callable[[WebDriverPage], None]] = []
        self.routes: list[tuple[UrlMatcher, RouteHandler]] = []
        self.headers: dict[str, str] = {}

    @property
    def native(self) -> BidiTarget:
        return BidiTarget(self._browser._connection, self.id)

    @property
    def pages(self) -> Sequence[WebDriverPage]:
        return [page for page in self._pages.values() if not page.closed]

    def _adopt(self, context_id: str, url: str) -> WebDriverPage:
        page = self._pages.get(context_id)
        if page is None:
            page = WebDriverPage(self, context_id, url)
            self._pages[context_id] = page
            self._browser._pages[context_id] = page
            for listener in self._listeners:
                listener(page)
            self._browser._spawn(self._prepare(page))
        return page

    async def _prepare(self, page: WebDriverPage) -> None:
        width, height = self.options.viewport
        with contextlib.suppress(ActionError):
            await page.set_viewport(width, height)

    async def new_page(self) -> WebDriverPage:
        result = await self._browser._send(
            "browsingContext.create", {"type": "tab", "userContext": self.id}
        )
        page = self._adopt(str(result["context"]), "about:blank")
        await self._prepare(page)
        return page

    def on_page(self, callback: Callable[[WebDriverPage], None]) -> None:
        self._listeners.append(callback)

    @property
    def _partition(self) -> dict[str, Any]:
        return {"type": "storageKey", "userContext": self.id}

    async def cookies(self, urls: Sequence[str] | None) -> list[dict[str, Any]]:
        result = await self._browser._send("storage.getCookies", {"partition": self._partition})
        cookies = [
            {
                "name": cookie["name"],
                "value": (cookie.get("value") or {}).get("value", ""),
                "domain": cookie.get("domain", ""),
                "path": cookie.get("path", "/"),
                "expires": cookie.get("expiry", -1),
                "httpOnly": cookie.get("httpOnly", False),
                "secure": cookie.get("secure", False),
                "sameSite": str(cookie.get("sameSite", "none")).capitalize(),
            }
            for cookie in result.get("cookies", [])
        ]
        if not urls:
            return cookies
        hosts = [urlsplit(url).hostname or "" for url in urls]
        return [
            cookie
            for cookie in cookies
            if any(
                host == cookie["domain"].lstrip(".")
                or host.endswith("." + cookie["domain"].lstrip("."))
                for host in hosts
            )
        ]

    async def add_cookies(self, cookies: Sequence[Mapping[str, Any]]) -> None:
        for cookie in cookies:
            domain = cookie.get("domain") or urlsplit(str(cookie.get("url", ""))).hostname
            if not domain:
                raise ValueError("a cookie needs a url or a domain")
            data: dict[str, Any] = {
                "name": cookie["name"],
                "value": {"type": "string", "value": str(cookie["value"])},
                "domain": domain,
                "path": cookie.get("path", "/"),
            }
            for key, name in (
                ("httpOnly", "httpOnly"),
                ("secure", "secure"),
                ("expires", "expiry"),
            ):
                if key in cookie and cookie[key] not in (None, -1):
                    data[name] = cookie[key]
            if "sameSite" in cookie:
                data["sameSite"] = str(cookie["sameSite"]).lower()
            await self._browser._send(
                "storage.setCookie", {"cookie": data, "partition": self._partition}
            )

    async def clear_cookies(self) -> None:
        await self._browser._send("storage.deleteCookies", {"partition": self._partition})

    async def storage_state(self) -> dict[str, Any]:
        raise UnsupportedError(
            "the webdriver driver cannot save storage state yet",
            details={"capability": "storage_state"},
        )

    async def set_extra_headers(self, headers: Mapping[str, str]) -> None:
        await self._browser._intercept()
        self.headers = dict(headers)

    async def set_offline(self, offline: bool) -> None:
        raise UnsupportedError("the webdriver driver cannot emulate being offline yet")

    async def grant_permissions(self, permissions: Sequence[str], *, origin: str | None) -> None:
        raise UnsupportedError("the webdriver driver cannot grant permissions yet")

    async def set_geolocation(self, latitude: float, longitude: float, accuracy: float) -> None:
        raise UnsupportedError("the webdriver driver cannot emulate a location yet")

    async def add_init_script(self, script: str) -> None:
        await self._browser._send(
            "script.addPreloadScript",
            {"functionDeclaration": f"() => {{\n{script}\n}}", "userContexts": [self.id]},
        )

    async def route(self, matcher: UrlMatcher, handler: RouteHandler) -> None:
        await self._browser._intercept()
        self.routes.append((matcher, handler))

    async def fetch(
        self,
        url: str,
        *,
        method: str,
        headers: Mapping[str, str],
        body: bytes | None,
        form: Mapping[str, str] | None,
        timeout_ms: float | None,
    ) -> FetchResult:
        raise UnsupportedError("the webdriver driver cannot make HTTP requests yet")

    async def start_tracing(self) -> None:
        raise UnsupportedError("traces are a Playwright feature", details={"capability": "tracing"})

    async def stop_tracing(self, *, keep: bool) -> bytes | None:
        return None

    async def close(self) -> None:
        for page in self._pages.values():
            page.closed = True
            self._browser._pages.pop(page.id, None)
        self._browser._contexts.pop(self.id, None)
        if self._browser.is_connected():
            await self._browser._send("browser.removeUserContext", {"userContext": self.id})


# ---------------------------------------------------------------- browsers
class WebDriverBrowser:
    """A browser over one BiDi connection, behind the
    :class:`~nauto.drivers.base.BrowserHandle` port."""

    def __init__(
        self, launched: Launched, connection: BidiConnection, capabilities: Capabilities
    ) -> None:
        self._launched = launched
        self._connection = connection
        self.capabilities = capabilities
        self._contexts: dict[str, WebDriverContext] = {}
        self._pages: dict[str, WebDriverPage] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._intercepting: asyncio.Task[None] | None = None
        self._collector: str | None = None
        self._collecting = False

    async def _send(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        return await self._connection.send(method, params)

    def _spawn(self, coro: Awaitable[Any]) -> None:
        async def run() -> None:
            try:
                await coro
            except Exception as exc:  # noqa: BLE001 - background work must not crash the loop
                logger.debug("background BiDi work failed: %s", exc)

        task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _start(self) -> None:
        connection = self._connection
        connection.on("browsingContext.contextCreated", self._created)
        connection.on("browsingContext.contextDestroyed", self._destroyed)
        connection.on("browsingContext.userPromptOpened", self._prompt)
        for event in (
            "browsingContext.load",
            "browsingContext.domContentLoaded",
            "browsingContext.fragmentNavigated",
            "browsingContext.historyUpdated",
            "browsingContext.navigationStarted",
        ):
            connection.on(event, self._navigated)
        connection.on("network.beforeRequestSent", self._request)
        connection.on("network.responseCompleted", self._finished)
        connection.on("network.fetchError", self._finished)
        await self._send(
            "session.subscribe",
            {
                "events": [
                    "browsingContext",
                    "network.beforeRequestSent",
                    "network.responseCompleted",
                    "network.fetchError",
                ]
            },
        )

    # --- events
    def _created(self, params: Mapping[str, Any]) -> None:
        if params.get("parent"):
            return
        context = self._contexts.get(str(params.get("userContext")))
        if context is not None:
            context._adopt(str(params["context"]), str(params.get("url", "about:blank")))

    def _destroyed(self, params: Mapping[str, Any]) -> None:
        page = self._pages.pop(str(params.get("context")), None)
        if page is not None:
            page.closed = True

    def _prompt(self, params: Mapping[str, Any]) -> None:
        page = self._pages.get(str(params.get("context")))
        if page is not None:
            page._prompt(params)

    def _navigated(self, params: Mapping[str, Any]) -> None:
        page = self._pages.get(str(params.get("context")))
        if page is not None and params.get("url"):
            page._url = str(params["url"])

    def _request(self, params: Mapping[str, Any]) -> None:
        page = self._pages.get(str(params.get("context")))
        request_id = str(params.get("request", {}).get("request"))
        if page is not None:
            page.inflight.add(request_id)
            page.last_network = time.monotonic()
        if params.get("isBlocked"):
            self._spawn(self._intercepted(page, params))

    def _finished(self, params: Mapping[str, Any]) -> None:
        page = self._pages.get(str(params.get("context")))
        if page is None:
            return
        page.inflight.discard(str(params.get("request", {}).get("request")))
        page.last_network = time.monotonic()
        if "response" in params:
            page._response(params)

    async def _intercepted(self, page: WebDriverPage | None, params: Mapping[str, Any]) -> None:
        request_id = params["request"]["request"]
        if page is not None:
            request = _Request(page, params)
            handlers = list(reversed(page.routes)) + list(reversed(page._context.routes))
            for matcher, handler in handlers:
                if not matcher(request.url):
                    continue
                try:
                    await handler(request)
                except Exception as exc:  # noqa: BLE001 - a broken handler must not hang the page
                    logger.warning("route handler failed: %s", exc)
                if request.settled:
                    return
            extra = {**page._context.headers, **page.headers}
        else:
            extra = {}
        continued: dict[str, Any] = {"request": request_id}
        if extra:
            original = {
                str(h.get("name", "")).lower(): str((h.get("value") or {}).get("value", ""))
                for h in params["request"].get("headers", [])
            }
            merged = {**original, **{k.lower(): v for k, v in extra.items()}}
            continued["headers"] = [
                {"name": k, "value": {"type": "string", "value": v}} for k, v in merged.items()
            ]
        with contextlib.suppress(ActionError):
            await self._send("network.continueRequest", continued)

    async def _intercept(self) -> None:
        """Pause every request once something routes or adds headers (idempotent)."""
        if self._intercepting is None:

            async def add() -> None:
                await self._send("network.addIntercept", {"phases": ["beforeRequestSent"]})

            self._intercepting = asyncio.get_running_loop().create_task(add())
        await self._intercepting

    def _collect_soon(self) -> None:
        if self._collecting:
            return
        self._collecting = True

        async def add() -> None:
            with contextlib.suppress(ActionError):
                result = await self._send(
                    "network.addDataCollector",
                    {"dataTypes": ["response"], "maxEncodedDataSize": 10 * 1024 * 1024},
                )
                self._collector = result.get("collector")

        self._spawn(add())

    # --- the port
    def is_connected(self) -> bool:
        process = self._launched.process
        return self._connection.is_open and (process is None or process.returncode is None)

    async def new_context(self, options: ContextOptions) -> WebDriverContext:
        unsupported = [
            name
            for name, value in (
                ("locale", options.locale),
                ("timezone_id", options.timezone_id),
                ("user_agent", options.user_agent),
                ("storage_state", options.storage_state),
            )
            if value is not None
        ]
        if unsupported:
            raise UnsupportedError(
                f"the webdriver driver cannot set {', '.join(unsupported)} yet",
                hint="leave these settings unset, or use the playwright driver",
                details={"settings": unsupported},
            )
        params: dict[str, Any] = {}
        if options.ignore_https_errors:
            params["acceptInsecureCerts"] = True
        result = await self._send("browser.createUserContext", params)
        context = WebDriverContext(self, str(result["userContext"]), options)
        self._contexts[context.id] = context
        return context

    async def close(self) -> None:
        try:
            started = self._launched.process is not None and self._launched.server is None
            if self._connection.is_open and started:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._send("browser.close", {}), 5)
        finally:
            await self._connection.close()
            await self._launched.stop()


class WebDriverDriver:
    """Drives browsers over WebDriver BiDi (Firefox directly; Chrome, Edge and Safari
    through their WebDriver servers)."""

    name: Final = "webdriver"

    def capabilities(self, spec: BrowserSpec) -> Capabilities:
        supported = set(_BASE)
        if spec.browser == "safari":
            supported = {Capability.DIALOGS, Capability.CONTEXTS}
        else:
            supported.add(Capability.EGRESS_PROXY)
        return Capabilities(self.name, spec.name, frozenset(supported))

    async def start(self) -> None:
        return

    async def stop(self) -> None:
        return

    async def launch(self, spec: BrowserSpec, options: LaunchOptions) -> WebDriverBrowser:
        launched = await launch(spec, options)
        try:
            connection = await BidiConnection.connect(launched.url)
            if launched.server is None:
                await connection.send(
                    "session.new",
                    {
                        "capabilities": {
                            "alwaysMatch": {"unhandledPromptBehavior": {"default": "ignore"}}
                        }
                    },
                )
            browser = WebDriverBrowser(launched, connection, self.capabilities(spec))
            await browser._start()
        except BaseException:
            await launched.stop()
            raise
        logger.info("launched %s pod (headless=%s)", spec.name, options.headless)
        return browser

    async def connect(self, spec: BrowserSpec, endpoint: str) -> WebDriverBrowser:
        """Attach to a browser's WebDriver BiDi WebSocket (``ws://host:port/session``,
        e.g. Firefox started with ``--remote-debugging-port``)."""
        url = (
            endpoint
            if endpoint.rstrip("/").endswith("/session")
            else endpoint.rstrip("/") + "/session"
        )
        try:
            connection = await BidiConnection.connect(url)
        except Exception as exc:  # noqa: BLE001 - any failure is a failed connection
            raise BrowserLaunchError(f"could not connect to {endpoint}: {exc}") from None
        await connection.send(
            "session.new",
            {"capabilities": {"alwaysMatch": {"unhandledPromptBehavior": {"default": "ignore"}}}},
        )
        browser = WebDriverBrowser(
            Launched(url=url, process=None), connection, self.capabilities(spec)
        )
        await browser._start()
        return browser
