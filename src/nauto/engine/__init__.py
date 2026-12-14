"""Execution engine: runner, browser pool, sessions, workflow and task executors.

Names are re-exported lazily so that importing one engine module (``nauto.engine.pool``)
does not import the whole runner.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nauto.engine.pool import BrowserPool, Lease, PoolStats
    from nauto.engine.runner import Runner
    from nauto.engine.sessions import Browsers, Session

__all__ = ["BrowserPool", "Browsers", "Lease", "PoolStats", "Runner", "Session"]

_HOMES = {
    "BrowserPool": "pool",
    "Lease": "pool",
    "PoolStats": "pool",
    "Runner": "runner",
    "Browsers": "sessions",
    "Session": "sessions",
}


def __getattr__(name: str) -> Any:
    home = _HOMES.get(name)
    if home is None:
        raise AttributeError(f"module 'nauto.engine' has no attribute {name!r}")
    return getattr(importlib.import_module(f"nauto.engine.{home}"), name)
