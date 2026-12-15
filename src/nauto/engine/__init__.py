"""Execution engine: runner, browser pool, executors and the Playwright adapter.

Names are re-exported lazily so that importing one engine module (``nauto.engine.artifacts``)
does not import the whole runner.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nauto.engine.backend import Backend, BrowserHandle, DriverOutput, PageDriver, Session
    from nauto.engine.pool import BrowserPool, Lease, PoolStats
    from nauto.engine.runner import Runner

__all__ = [
    "Backend",
    "BrowserHandle",
    "BrowserPool",
    "DriverOutput",
    "Lease",
    "PageDriver",
    "PoolStats",
    "Runner",
    "Session",
]

_HOMES = {
    "Backend": "backend",
    "BrowserHandle": "backend",
    "DriverOutput": "backend",
    "PageDriver": "backend",
    "Session": "backend",
    "BrowserPool": "pool",
    "Lease": "pool",
    "PoolStats": "pool",
    "Runner": "runner",
}


def __getattr__(name: str) -> Any:
    home = _HOMES.get(name)
    if home is None:
        raise AttributeError(f"module 'nauto.engine' has no attribute {name!r}")
    return getattr(importlib.import_module(f"nauto.engine.{home}"), name)
