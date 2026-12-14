"""An asynchronous WebDriver BiDi connection: commands, results and events over one
WebSocket.

Commands are JSON messages with an ``id``; the browser answers each with a result or an
error of the same id, and sends events (``method`` + ``params``) at any time. Event
handlers are plain callables, run on the event loop; they must not block.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections.abc import Callable, Mapping
from typing import Any, Final

import websockets
from websockets.asyncio.client import ClientConnection

from nauto.core.errors import ActionError, ErrorCode

__all__ = ["BidiConnection", "BidiError"]

logger = logging.getLogger("nauto.webdriver")

EventHandler = Callable[[Mapping[str, Any]], None]
_CLOSED: Final = "the browser connection is closed"


class BidiError(ActionError):
    """A WebDriver BiDi command failed; ``details["error"]`` holds the protocol's code
    (``no such node``, ``invalid argument`` ...)."""


class BidiConnection:
    """Commands and events of one BiDi session."""

    def __init__(self, socket: ClientConnection) -> None:
        self._socket = socket
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._handlers: dict[str, list[EventHandler]] = {}
        self._reader = asyncio.get_running_loop().create_task(self._read(), name="nauto-bidi")
        self.closed = asyncio.Event()

    @classmethod
    async def connect(cls, url: str, *, open_seconds: float = 30.0) -> BidiConnection:
        socket = await websockets.connect(
            url, max_size=None, open_timeout=open_seconds, ping_interval=None, compression=None
        )
        return cls(socket)

    @property
    def is_open(self) -> bool:
        return not self.closed.is_set()

    def on(self, event: str, handler: EventHandler) -> None:
        """Call ``handler`` with the params of every ``event`` (subscribe separately)."""
        self._handlers.setdefault(event, []).append(handler)

    async def send(self, method: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Send a command and wait for its result."""
        if self.closed.is_set():
            raise ActionError(_CLOSED, code=ErrorCode.PAGE_CLOSED)
        command_id = next(self._ids)
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[command_id] = future
        message = {"id": command_id, "method": method, "params": dict(params or {})}
        try:
            await self._socket.send(json.dumps(message))
            return await future
        except websockets.ConnectionClosed:
            raise ActionError(_CLOSED, code=ErrorCode.PAGE_CLOSED) from None
        finally:
            self._pending.pop(command_id, None)

    async def _read(self) -> None:
        try:
            async for raw in self._socket:
                message = json.loads(raw)
                if "id" in message and message["id"] is not None:
                    future = self._pending.get(message["id"])
                    if future is None or future.done():
                        continue
                    if message.get("type") == "error":
                        future.set_exception(_error(message))
                    else:
                        future.set_result(message.get("result") or {})
                elif message.get("type") == "event":
                    for handler in self._handlers.get(message.get("method", ""), ()):
                        try:
                            handler(message.get("params") or {})
                        except Exception:  # an observer must never break the connection
                            logger.exception("BiDi event handler failed")
        except websockets.ConnectionClosed:
            pass
        finally:
            self.closed.set()
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ActionError(_CLOSED, code=ErrorCode.PAGE_CLOSED))

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self._socket.close()
        self._reader.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self._reader
        self.closed.set()


def _error(message: Mapping[str, Any]) -> BidiError:
    code = str(message.get("error", "unknown error"))
    text = str(message.get("message", "")).strip().splitlines()[0] if message.get("message") else ""
    mapped = ErrorCode.ACTION_FAILED
    if code in {"no such frame", "no such window"}:
        mapped = ErrorCode.PAGE_CLOSED
    elif code in {"unknown error"} and "net" in text.lower():
        mapped = ErrorCode.NAVIGATION_FAILED
    return BidiError(f"{code}: {text}" if text else code, code=mapped, details={"error": code})
