from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from nauto.config import NetworkPolicy
from nauto.engine.artifacts import ArtifactStore, safe_name
from nauto.engine.matching import glob_match
from nauto.engine.network import NetworkGuard, is_public_address
from nauto.engine.playwright_backend import normalize_selector, scrubbed_environment
from nauto.engine.redact import Redactor
from nauto.errors import PolicyViolationError


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("https://a.example/x", "https://a.example/x", True),
        ("https://a.example/x", "https://a.example/y", False),
        ("*", "", True),
        ("*/cart*", "https://shop/cart?id=1", True),
        ("https://*.example/*?q=1", "https://a.b.example/p?q=1", True),
        ("a*b*c", "abc", True),
        ("a*b*c", "acb", False),
        ("ab*ab", "ab", False),
        ("*.example.com", "evil-example.com", False),
        ("*.example.com", "api.example.com", True),
    ],
)
def test_glob_match(pattern: str, text: str, expected: bool) -> None:
    assert glob_match(pattern, text) is expected


def test_glob_match_is_linear_on_adversarial_input() -> None:
    started = time.perf_counter()
    assert not glob_match("*a" * 8 + "*b", "a" * 8_000)
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fd00::1", False),
        ("::ffff:127.0.0.1", False),
    ],
)
def test_is_public_address(address: str, public: bool) -> None:
    assert is_public_address(address) is public


async def check(policy: NetworkPolicy, url: str, *, navigation: bool = True) -> str | None:
    try:
        await NetworkGuard(policy).check(url, navigation=navigation)
    except PolicyViolationError as exc:
        return str(exc)
    return None


async def test_schemes() -> None:
    policy = NetworkPolicy()
    assert await check(policy, "https://example.com") is None
    assert await check(policy, "about:blank") is None
    for url in ("file:///etc/passwd", "chrome://settings", "javascript:alert(1)", "ftp://x/y"):
        assert "is not allowed" in (await check(policy, url) or "")
    assert "is not allowed" in (await check(policy, "data:text/html,hi") or "")
    assert await check(policy, "data:image/png;base64,AA", navigation=False) is None
    assert "no host" in (await check(policy, "http:///path") or "")


async def test_host_lists() -> None:
    policy = NetworkPolicy(
        allow_hosts=("*.example.com", "example.com"), deny_hosts=("bad.example.com",)
    )
    assert await check(policy, "https://api.example.com/x") is None
    assert await check(policy, "https://EXAMPLE.com./") is None
    assert "denied" in (await check(policy, "https://bad.example.com") or "")
    assert "allow list" in (await check(policy, "https://example.org") or "")


async def test_private_networks(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = NetworkPolicy(block_private_networks=True)
    for url in (
        "http://127.0.0.1:8000/",
        "http://localhost/",
        "http://app.localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://10.0.0.5/",
    ):
        assert "is a private or local network address" in (await check(policy, url) or ""), url

    resolved: dict[str, list[str]] = {
        "public.test": ["93.184.216.34"],
        "rebind.test": ["93.184.216.34", "10.0.0.1"],
    }

    async def fake_getaddrinfo(host: str, *_: Any, **__: Any) -> list[tuple[Any, ...]]:
        if host not in resolved:
            raise OSError("no such host")
        return [(None, None, None, "", (address, 0)) for address in resolved[host]]

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    assert await check(policy, "https://public.test/") is None
    assert (await check(policy, "https://rebind.test/")) == (
        "host 'rebind.test' resolves to a private or local network address (10.0.0.1) (blocked)"
    )
    assert (await check(policy, "https://unresolvable.test/")) == (  # fails closed
        "host 'unresolvable.test' could not be resolved "
        "(private-network blocking fails closed) (blocked)"
    )


def test_redactor() -> None:
    redact = Redactor(["hunter2", "", "hunter2-long"])
    assert redact("pw=hunter2-long and hunter2") == "pw=*** and ***"
    assert redact.optional(None) is None
    assert not Redactor([])


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Browser events", "Browser-events"),
        ("../../etc/passwd", "etc-passwd"),
        ("..\\..\\windows\\system32", "windows-system32"),
        ("...", "fallback"),
        ("", "fallback"),
        ("CON", "CON"),
        ("a" * 200, "a" * 80),
    ],
)
def test_safe_name(name: str, expected: str) -> None:
    assert safe_name(name, "fallback") == expected


async def test_artifact_store(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path, "job/../../escape")
    artifact = await store.save(
        name="../../evil",
        kind="snapshot",
        data=b"<html/>",
        media_type="text/html",
        extension="html",
    )
    assert artifact.path is not None
    assert artifact.path.read_bytes() == b"<html/>"
    assert artifact.path.is_relative_to(tmp_path.resolve())
    assert artifact.name == "001-evil.html"
    memory = await ArtifactStore(None, "j").save(
        name="shot", kind="screenshot", data=b"png", media_type="image/png", extension="png"
    )
    assert (memory.data, memory.path, memory.size) == (b"png", None, 3)
    assert "data" not in memory.model_dump(mode="json")


def test_selector_normalisation() -> None:
    assert normalize_selector("//div[@id='a']") == "xpath=//div[@id='a']"
    assert normalize_selector("/html/body") == "xpath=/html/body"
    assert normalize_selector("(//a)[2]") == "xpath=(//a)[2]"
    assert normalize_selector("../p") == "xpath=../p"
    assert normalize_selector("#id > a") == "#id > a"
    assert normalize_selector("text=Hello") == "text=Hello"
    assert normalize_selector("xpath=//a") == "xpath=//a"


def test_browser_environment_is_scrubbed() -> None:
    env = scrubbed_environment(
        {
            "PATH": "/bin",
            "HOME": "/home/u",
            "LC_ALL": "C",
            "SystemRoot": "C:\\Windows",
            "AWS_SECRET_ACCESS_KEY": "nope",
            "NAUTO_SMTP_PASSWORD": "nope",
            "GITHUB_TOKEN": "nope",
        }
    )
    assert env == {"PATH": "/bin", "HOME": "/home/u", "LC_ALL": "C", "SystemRoot": "C:\\Windows"}
