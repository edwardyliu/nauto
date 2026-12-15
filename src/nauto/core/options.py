"""Option groups handed to browser drivers.

:class:`~nauto.core.config.RunnerConfig` is the one settings object users write; it
derives these narrower groups (:meth:`~nauto.core.config.RunnerConfig.launch_options`,
:meth:`~nauto.core.config.RunnerConfig.context_options`), so a driver only sees what it
needs to launch a browser or open a context.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["ContextOptions", "LaunchOptions", "ProxySettings"]


@dataclass(frozen=True, slots=True)
class ProxySettings:
    """Where a browser sends its traffic."""

    server: str
    """``http://host:port`` or ``socks5://host:port``."""
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    bypass: str | None = None
    """Comma-separated hosts that skip the proxy."""
    enforce: bool = False
    """Route *every* connection through the proxy, loopback included, and keep WebRTC and
    QUIC from going around it (nauto's egress proxy needs this)."""


@dataclass(frozen=True, slots=True)
class LaunchOptions:
    """How to start a browser process."""

    headless: bool = True
    slow_mo_ms: float = 0
    """Milliseconds to pause before each browser operation."""
    sandbox: bool = True
    """Keep the browser's OS-level sandbox on (Chromium)."""
    env: Mapping[str, str] | None = None
    """The browser's environment; ``None`` inherits this process's."""
    proxy: ProxySettings | None = None
    args: tuple[str, ...] = ()
    """Extra command-line arguments for the browser."""


@dataclass(frozen=True, slots=True)
class ContextOptions:
    """How to open an isolated browser context (cookies, storage and cache of its own)."""

    viewport: tuple[int, int] = (1280, 720)
    locale: str | None = None
    timezone_id: str | None = None
    user_agent: str | None = None
    ignore_https_errors: bool = False
    storage_state: Path | None = None
    """Start from the cookies and local storage saved in this file."""
    accept_downloads: bool = False
    block_service_workers: bool = False
    """Keep service workers from fetching around request interception."""
    timeout_ms: float = 10_000
    """Default timeout of element actions, waits and checks."""
    navigation_timeout_ms: float = 30_000
    """Default timeout of navigations and load-state waits."""
