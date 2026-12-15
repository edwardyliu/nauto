"""Enforcement of :class:`~nauto.core.config.NetworkPolicy`.

:meth:`NetworkGuard.check` is applied by the executor before every ``goto`` and by the
Playwright backend to every request a page makes (navigations, redirects, sub-resources
and WebSockets) whenever the policy filters hosts.

Private-network blocking resolves the host and refuses it if *any* address is not
globally routable (loopback, RFC 1918, link-local such as the cloud metadata service
169.254.169.254, CGNAT, multicast, reserved). Resolution failures are treated as blocked
(fail closed). Results are cached briefly per host. Because the browser resolves names
itself, a hostile DNS server could still rebind between the two lookups; deployments that
browse untrusted URLs should also restrict egress at the network layer (see DESIGN.md).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from typing import Final
from urllib.parse import urlsplit

from nauto.core.config import NetworkPolicy
from nauto.core.errors import PolicyViolationError
from nauto.core.matching import glob_match

__all__ = ["NetworkGuard", "is_public_address"]

_CACHE_TTL: Final = 60.0
_CACHE_SIZE: Final = 1_024
_PAGE_INTERNAL: Final = frozenset({"data", "blob", "about"})
_LOCAL_NAMES: Final = ("localhost", ".localhost")


def is_public_address(address: str) -> bool:
    """True if ``address`` is a globally routable unicast IP."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class NetworkGuard:
    """Checks URLs against a policy; safe to share between concurrent jobs."""

    def __init__(self, policy: NetworkPolicy) -> None:
        self.policy = policy
        self._cache: dict[str, tuple[str | None, float]] = {}

    async def check(self, url: str, *, navigation: bool = True) -> None:
        """Raise :class:`PolicyViolationError` if ``url`` may not be loaded.

        ``navigation=False`` is used for sub-resource requests, where page-internal
        schemes (``data:``, ``blob:``) are always permitted.
        """
        if url == "about:blank":
            return
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower().rstrip(".")
        except ValueError:
            raise PolicyViolationError(f"malformed URL: {url[:200]!r}") from None
        scheme = parts.scheme.lower()
        if scheme not in self.policy.allowed_schemes:
            if not navigation and scheme in _PAGE_INTERNAL:
                return
            raise PolicyViolationError(
                f"URL scheme '{scheme or '(none)'}' is not allowed: {url[:200]}"
            )
        if not host:
            raise PolicyViolationError(f"URL has no host: {url[:200]}")
        if any(glob_match(pattern, host) for pattern in self.policy.deny_hosts):
            raise PolicyViolationError(f"host '{host}' is denied by the network policy")
        if self.policy.allow_hosts and not any(
            glob_match(pattern, host) for pattern in self.policy.allow_hosts
        ):
            raise PolicyViolationError(f"host '{host}' is not in the network policy's allow list")
        if self.policy.block_private_networks:
            problem = await self._private_network_problem(host)
            if problem is not None:
                raise PolicyViolationError(f"host '{host}' {problem} (blocked)")

    async def _private_network_problem(self, host: str) -> str | None:
        """Why ``host`` may not be reached under private-network blocking, or ``None``."""
        if host == "localhost" or host.endswith(_LOCAL_NAMES):
            return "is a private or local network address"
        literal = host[1:-1] if host.startswith("[") else host
        try:
            return None if is_public_address(literal) else "is a private or local network address"
        except ValueError:
            pass  # not an IP literal: resolve it
        now = time.monotonic()
        cached = self._cache.get(host)
        if cached is not None and cached[1] > now:
            return cached[0]
        problem: str | None
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
            addresses = sorted({str(info[4][0]) for info in infos})
            private = [address for address in addresses if not is_public_address(address)]
            if not addresses:
                problem = "could not be resolved (private-network blocking fails closed)"
            elif private:
                problem = f"resolves to a private or local network address ({private[0]})"
            else:
                problem = None
        except (OSError, ValueError, UnicodeError):
            problem = "could not be resolved (private-network blocking fails closed)"
        if len(self._cache) >= _CACHE_SIZE:
            self._cache.clear()
        self._cache[host] = (problem, now + _CACHE_TTL)
        return problem
