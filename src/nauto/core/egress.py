"""A filtering forward proxy that enforces the network policy below the browser.

Browser-level request interception cannot see every hop: Playwright's ``route()`` handler
is only called for the first URL of a redirect chain, so a page on an allowed host could
``302`` the browser to a forbidden one. When the policy filters hosts, every pod is
therefore launched with this proxy, and *all* of the browser's traffic (navigations,
each redirect hop, sub-resources, WebSockets, service workers) goes through it:

* ``CONNECT host:port`` tunnels (HTTPS, WSS) and absolute-form HTTP requests are checked
  with :class:`~nauto.core.network.NetworkGuard` before any upstream connection exists;
* the proxy resolves the host itself and connects to an address it has just validated,
  so DNS rebinding between the check and the connection is not possible;
* plain-HTTP connections carry exactly one request (``Connection: close``), so a
  keep-alive connection can never be reused to reach a different host;
* a refused tunnel gets ``403`` (the browser reports ``ERR_TUNNEL_CONNECTION_FAILED``); a
  refused plain-HTTP request is closed without a response (``ERR_EMPTY_RESPONSE``).

The proxy listens on 127.0.0.1 only, on an ephemeral port, inside the runner's process.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from typing import Final
from urllib.parse import urlsplit

from nauto.core.errors import PolicyViolationError
from nauto.core.network import NetworkGuard, is_public_address

__all__ = ["EgressProxy"]

logger = logging.getLogger("nauto.egress")

_HEADER_LIMIT: Final = 64 * 1024
_HEADER_TIMEOUT: Final = 30.0
_CONNECT_TIMEOUT: Final = 15.0
_BUFFER: Final = 64 * 1024
_DRAIN_GRACE: Final = 5.0
_HOP_BY_HOP: Final = frozenset(
    {"connection", "proxy-connection", "proxy-authorization", "keep-alive", "upgrade-insecure"}
)


class EgressProxy:
    """Policy-enforcing HTTP/HTTPS forward proxy bound to 127.0.0.1."""

    def __init__(self, guard: NetworkGuard) -> None:
        self._guard = guard
        self._server: asyncio.Server | None = None
        self._connections: set[asyncio.Task[None]] = set()

    @property
    def url(self) -> str:
        if self._server is None:
            raise RuntimeError("the egress proxy is not running")
        host, port = self._server.sockets[0].getsockname()[:2]
        return f"http://{host}:{port}"

    async def start(self) -> None:
        if self._server is None:
            self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        server.close()
        for task in list(self._connections):
            task.cancel()
        await asyncio.gather(*self._connections, return_exceptions=True)
        with contextlib.suppress(Exception):
            await server.wait_closed()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._connections.add(task)
        try:
            await self._handle(reader, writer)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
            pass  # client or upstream went away
        except Exception:
            logger.exception("egress proxy connection failed")
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            if task is not None:
                self._connections.discard(task)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _HEADER_TIMEOUT)
        if len(head) > _HEADER_LIMIT:
            return
        lines = head.decode("latin-1").split("\r\n")
        method, _, rest = lines[0].partition(" ")
        target, _, version = rest.partition(" ")
        headers = [line for line in lines[1:] if line]

        if method.upper() == "CONNECT":
            host, port = _split_host_port(target, default=443)
            address = await self._authorize(f"https://{_bracket(host)}:{port}/", host)
            if address is None:
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            upstream_reader, upstream_writer = await self._open(address, port)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await _pipe(reader, writer, upstream_reader, upstream_writer)
            return

        parts = urlsplit(target)
        if parts.scheme.lower() != "http" or not parts.hostname:
            return  # only absolute-form plain-HTTP requests are proxied this way
        host = parts.hostname
        port = parts.port or 80
        address = await self._authorize(target, host)
        if address is None:
            return
        upstream_reader, upstream_writer = await self._open(address, port)
        path = parts.path or "/"
        if parts.query:
            path += f"?{parts.query}"
        forwarded = [f"{method} {path} {version}"]
        forwarded += [h for h in headers if h.split(":", 1)[0].strip().lower() not in _HOP_BY_HOP]
        forwarded.append("Connection: close")
        upstream_writer.write(("\r\n".join(forwarded) + "\r\n\r\n").encode("latin-1"))
        await upstream_writer.drain()
        await _pipe(reader, writer, upstream_reader, upstream_writer)

    async def _authorize(self, url: str, host: str) -> str | None:
        """Check ``url`` and return the address to connect to, or ``None`` if refused."""
        try:
            await self._guard.check(url, navigation=False)
            return await self._resolve(host)
        except PolicyViolationError as exc:
            logger.info("egress blocked: %s", exc)
            return None

    async def _resolve(self, host: str) -> str:
        literal = host.strip("[]")
        try:
            socket.inet_pton(socket.AF_INET6 if ":" in literal else socket.AF_INET, literal)
        except OSError:
            pass
        else:
            return literal
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
        except OSError as exc:
            raise PolicyViolationError(f"cannot resolve '{host}'") from exc
        addresses = [str(info[4][0]) for info in infos]
        if self._guard.policy.block_private_networks:
            # Connect only to an address that was checked: no DNS rebinding window.
            public = [address for address in addresses if is_public_address(address)]
            if len(public) != len(addresses) or not public:
                raise PolicyViolationError(f"host '{host}' resolves to a private address")
            return public[0]
        return addresses[0]

    @staticmethod
    async def _open(address: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.wait_for(asyncio.open_connection(address, port), _CONNECT_TIMEOUT)


def _bracket(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def _split_host_port(target: str, *, default: int) -> tuple[str, int]:
    host, sep, port = target.rpartition(":")
    if not sep or "]" in port:
        return target.strip("[]"), default
    try:
        return host.strip("[]"), int(port)
    except ValueError:
        return target.strip("[]"), default


async def _pipe(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        try:
            while chunk := await source.read(_BUFFER):
                sink.write(chunk)
                await sink.drain()
        finally:
            with contextlib.suppress(Exception):
                if sink.can_write_eof():
                    sink.write_eof()

    directions = {
        asyncio.ensure_future(copy(client_reader, upstream_writer)),
        asyncio.ensure_future(copy(upstream_reader, client_writer)),
    }
    try:
        # When one side finishes, give the other a moment to drain, then tear down.
        _, pending = await asyncio.wait(directions, return_when=asyncio.FIRST_COMPLETED)
        if pending:
            await asyncio.wait(pending, timeout=_DRAIN_GRACE)
    finally:
        for task in directions:
            task.cancel()
        await asyncio.gather(*directions, return_exceptions=True)
        upstream_writer.close()
        with contextlib.suppress(Exception):
            await upstream_writer.wait_closed()
