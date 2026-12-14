"""``nauto.secret``: passwords, tokens and API keys without leaking them.

``nauto.secret("SHOP_PASSWORD")`` returns the value from the job's secrets (``--secret``
locally, secrets configured on the job service's workers) or the environment variable
``SHOP_PASSWORD`` (or ``NAUTO_SECRET_SHOP_PASSWORD``). From then on the value is masked
as ``***`` in logs, step labels, error messages and results.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Final

from nauto.api.context import current
from nauto.core.errors import ConfigError

__all__ = ["registered", "secret"]

PREFIX: Final = "NAUTO_SECRET_"
_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_registry: set[str] = set()
_lock = threading.Lock()


def registered() -> frozenset[str]:
    """Every secret value read so far in this process (masked in new runs too)."""
    with _lock:
        return frozenset(_registry)


def _register(value: str) -> None:
    if not value:
        return
    with _lock:
        _registry.add(value)
    context = current()
    if context is not None:
        context.add_secret(value)


def secret(name: str, default: str | None = None) -> str:
    """Return secret ``name`` and mask its value in everything nauto reports.

    Looks in the job's secrets, then the environment (``NAME``, then
    ``NAUTO_SECRET_NAME``). Raises :class:`~nauto.core.errors.ConfigError` when it is not set
    and there is no ``default``.
    """
    if not _NAME.fullmatch(name):
        raise ConfigError(f"invalid secret name {name!r}")
    context = current()
    value = context.secrets.get(name) if context is not None else None
    if value is None:
        value = os.environ.get(name)
    if value is None:
        value = os.environ.get(PREFIX + name)
    if value is None:
        if default is None:
            raise ConfigError(
                f"secret {name!r} is not set: set the environment variable {name} "
                f"(or {PREFIX}{name}), or pass --secret {name}"
            )
        value = default
    _register(value)
    return value
