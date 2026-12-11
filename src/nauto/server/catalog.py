"""The workflow catalog: named workflows offered by the service, keyed by (env, name)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Final

import nauto
from nauto.errors import ConfigError, NautoError
from nauto.ir import Workflow
from nauto.parsers import EXTENSIONS

__all__ = ["BUNDLED_CATALOG", "Catalog", "CatalogCache"]

logger = logging.getLogger("nauto.server.catalog")

BUNDLED_CATALOG: Final = Path(__file__).resolve().parent / "catalog"

SWAP_USER: Final = ("DELTA", "SWAP USER")
FIND_ORDER: Final = ("DELTA", "FIND ORDER")
GET_ORDER_BY_ID: Final = ("DELTA", "GET ORDER BY ID")


class Catalog:
    def __init__(self, workflows: Iterable[Workflow], *, internal_envs: Iterable[str] = ()) -> None:
        self._internal = frozenset(internal_envs)
        self._workflows: dict[tuple[str, str], Workflow] = {}
        for workflow in workflows:
            if workflow.env is None:
                raise ConfigError(f"catalog workflow '{workflow.name}' needs an env")
            key = (workflow.env, workflow.name)
            if key in self._workflows:
                raise ConfigError(f"duplicate catalog entry {key}")
            self._workflows[key] = workflow

    @classmethod
    def load(cls, directory: Path | None = None, *, internal_envs: Iterable[str] = ()) -> Catalog:
        """Load every workflow file under ``directory`` (default: the bundled catalog)."""
        root = directory or BUNDLED_CATALOG
        if not root.is_dir():
            raise ConfigError(f"catalog directory not found: {root}")
        files = sorted(p for p in root.rglob("*") if p.suffix.lower() in EXTENSIONS)
        workflows = [workflow for path in files for workflow in nauto.load(path)]
        return cls(workflows, internal_envs=internal_envs)

    def get(self, env: str, name: str) -> Workflow | None:
        return self._workflows.get((env, name))

    def require(self, key: tuple[str, str]) -> Workflow:
        workflow = self._workflows.get(key)
        if workflow is None:
            raise ConfigError(f"the catalog has no workflow {key[0]!r}/{key[1]!r}")
        return workflow

    def public_keys(self) -> list[dict[str, str]]:
        """Workflows users may request, as ``{"env", "name"}`` objects."""
        return [
            {"env": env, "name": name}
            for env, name in sorted(self._workflows)
            if env not in self._internal
        ]

    def __len__(self) -> int:
        return len(self._workflows)


def _signature(root: Path) -> tuple[tuple[str, int, int], ...]:
    """A cheap fingerprint of the catalog files: names, sizes and modification times."""
    entries = []
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() in EXTENSIONS:
            stat = path.stat()
            entries.append((str(path), stat.st_size, stat.st_mtime_ns))
    return tuple(entries)


class CatalogCache:
    """The API's view of the catalog, reloaded when its files change.

    Workers load the catalog per task; without this the API would keep validating
    requests against whatever existed at startup. The directory is re-fingerprinted at
    most every ``interval`` seconds. A catalog that fails to load is reported and the
    last good one is kept, so a typo in one file cannot take the API down.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        internal_envs: Iterable[str] = (),
        interval: float = 5.0,
    ) -> None:
        self._root = directory or BUNDLED_CATALOG
        self._internal = tuple(internal_envs)
        self._interval = interval
        self._signature = _signature(self._root)
        self._catalog = Catalog.load(self._root, internal_envs=self._internal)
        self._checked = time.monotonic()
        self._lock = threading.Lock()

    def get(self) -> Catalog:
        now = time.monotonic()
        if now - self._checked < self._interval:
            return self._catalog
        with self._lock:
            if now - self._checked >= self._interval:
                self._checked = now
                self._refresh()
        return self._catalog

    def _refresh(self) -> None:
        try:
            signature = _signature(self._root)
            if signature == self._signature:
                return
            self._catalog = Catalog.load(self._root, internal_envs=self._internal)
            self._signature = signature
            logger.info("catalog reloaded: %d workflows", len(self._catalog))
        except (NautoError, OSError) as exc:
            logger.error("catalog reload failed, keeping the previous catalog: %s", exc)
