"""The egress proxy enforces the network policy for tunnels and plain HTTP."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from nauto.core.config import NetworkPolicy, RunnerConfig
from nauto.core.egress import EgressProxy
from nauto.core.network import NetworkGuard
from nauto.core.specs import BrowserSpec
from nauto.drivers.playwright import PlaywrightDriver
from nauto.engine.sessions import Browsers
from tests.support import FakeDriver


async def _origin(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Tiny origin server: echoes the request line, or echoes raw bytes in a tunnel."""
    try:
        first = await reader.readline()
        if first.startswith((b"GET", b"POST")):
            await reader.readuntil(b"\r\n\r\n")
            body = b"origin saw: " + first.strip()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        else:
            writer.write(b"echo:" + first)
        await writer.drain()
    finally:
        writer.close()


@pytest.fixture
async def origin() -> AsyncIterator[int]:
    server = await asyncio.start_server(_origin, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()


async def proxy_for(policy: NetworkPolicy) -> EgressProxy:
    proxy = EgressProxy(NetworkGuard(policy))
    await proxy.start()
    return proxy


async def exchange(proxy: EgressProxy, payload: bytes, *, then: bytes = b"") -> bytes:
    port = int(proxy.url.rsplit(":", 1)[1])
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    await writer.drain()
    if then:
        status = await reader.readuntil(b"\r\n\r\n")
        writer.write(then)
        await writer.drain()
        rest = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return status + rest
    data = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return data


async def test_plain_http_is_forwarded_with_one_request_per_connection(origin: int) -> None:
    proxy = await proxy_for(NetworkPolicy(allow_hosts=("127.0.0.1",)))
    try:
        reply = await exchange(
            proxy,
            f"GET http://127.0.0.1:{origin}/page?q=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            "Proxy-Connection: keep-alive\r\n\r\n".encode(),
        )
        assert reply.startswith(b"HTTP/1.1 200 OK")
        assert reply.endswith(b"origin saw: GET /page?q=1 HTTP/1.1")
    finally:
        await proxy.stop()


async def test_connect_tunnels_are_checked(origin: int) -> None:
    proxy = await proxy_for(NetworkPolicy(allow_hosts=("127.0.0.1",)))
    try:
        reply = await exchange(
            proxy, f"CONNECT 127.0.0.1:{origin} HTTP/1.1\r\n\r\n".encode(), then=b"hello\n"
        )
        assert reply.startswith(b"HTTP/1.1 200 Connection Established")
        assert reply.endswith(b"echo:hello\n")
        denied = await exchange(proxy, f"CONNECT localhost:{origin} HTTP/1.1\r\n\r\n".encode())
        assert denied.startswith(b"HTTP/1.1 403")
    finally:
        await proxy.stop()


async def test_denied_plain_http_gets_no_response(origin: int) -> None:
    proxy = await proxy_for(NetworkPolicy(deny_hosts=("localhost",)))
    try:
        reply = await exchange(
            proxy, f"GET http://localhost:{origin}/ HTTP/1.1\r\nHost: localhost\r\n\r\n".encode()
        )
        assert reply == b""
    finally:
        await proxy.stop()


async def test_private_addresses_are_refused_after_resolution(
    origin: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolves_to_loopback(host: str, *_: Any, **__: Any) -> list[tuple[Any, ...]]:
        return [(None, None, None, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolves_to_loopback)
    proxy = await proxy_for(NetworkPolicy(block_private_networks=True))
    try:
        reply = await exchange(proxy, f"CONNECT rebind.test:{origin} HTTP/1.1\r\n\r\n".encode())
        assert reply.startswith(b"HTTP/1.1 403")
    finally:
        await proxy.stop()


def test_launch_arguments_route_everything_through_an_enforcing_proxy() -> None:
    spec = BrowserSpec()
    plain = PlaywrightDriver.launch_arguments(spec, RunnerConfig().launch_options())
    assert "proxy" not in plain
    assert plain["chromium_sandbox"] is True
    egress = RunnerConfig().launch_options(egress_proxy="http://127.0.0.1:9")
    chromium = PlaywrightDriver.launch_arguments(spec, egress)
    assert chromium["proxy"] == {"server": "http://127.0.0.1:9", "bypass": "<-loopback>"}
    assert "--disable-quic" in chromium["args"]
    firefox = PlaywrightDriver.launch_arguments(BrowserSpec(browser="firefox"), egress)
    assert firefox["firefox_user_prefs"]["network.proxy.allow_hijacking_localhost"] is True
    assert "chromium_sandbox" not in firefox


async def test_pods_launch_behind_the_proxy_only_when_filtering() -> None:
    plain = FakeDriver()
    browsers = Browsers(RunnerConfig(), plain)
    await browsers.start()
    try:
        await browsers.launch()
    finally:
        await browsers.stop()
    assert plain.launch_options[0].proxy is None

    filtered = FakeDriver()
    browsers = Browsers(RunnerConfig(network=NetworkPolicy(block_private_networks=True)), filtered)
    await browsers.start()
    try:
        await browsers.launch()
    finally:
        await browsers.stop()
    (options,) = filtered.launch_options
    assert options.proxy is not None
    assert options.proxy.enforce
    assert options.proxy.server.startswith("http://127.0.0.1:")
