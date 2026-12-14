"""The catalog: the scripts and workflows offered by the service.

Scripts come from two places:

* the **operator catalog** (``NAUTO_CATALOG_DIR``, default: the bundled catalog). It is
  read-only and loaded strictly: a broken file is an error.
* the **script library** (``NAUTO_SCRIPTS_DIR``, optional): scripts created and edited in
  the web UI or submitted with ``nauto submit``, one file per script. A broken or
  conflicting script is reported and skipped, never fatal.

**Python scripts** (``.py``) offer tasks. The service never runs a script to learn
about it: their tasks and inputs come from static analysis
(:mod:`nauto.scripting.analyze`), and only workers execute them, in a separate process.

**JSON, XML and CSV** documents offer workflows, keyed by (env, name). Library workflows
without an env get :data:`CUSTOM_ENV`; internal envs are reserved for the operator catalog.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import nauto
from nauto.core.errors import ConfigError, NautoError, ParseError
from nauto.scripting.analyze import ScriptInfo, analyze
from nauto.server.requests import ScriptFormat
from nauto.workflows.ir import Workflow
from nauto.workflows.parsers import DEFAULT_LIMITS, EXTENSIONS, Format, detect_format
from nauto.workflows.parsers.common import decode_text, read_bytes

__all__ = [
    "BUNDLED_CATALOG",
    "CUSTOM_ENV",
    "SCRIPT_EXTENSIONS",
    "Catalog",
    "CatalogCache",
    "Script",
    "delete_script",
    "is_script_id",
    "parse_script",
    "save_script",
    "script_format",
]

logger = logging.getLogger("nauto.server.catalog")

BUNDLED_CATALOG: Final = Path(__file__).resolve().parent / "catalog"
CUSTOM_ENV: Final = "CUSTOM"
"""Env given to library workflows that do not name one."""

SCRIPT_EXTENSIONS: Final[Mapping[ScriptFormat, str]] = {
    "python": ".py",
    "json": ".json",
    "xml": ".xml",
    "csv": ".csv",
    "tsv": ".tsv",
}
MAX_SCRIPTS: Final = 1_000

SWAP_USER: Final = ("DELTA", "SWAP USER")
FIND_ORDER: Final = ("DELTA", "FIND ORDER")
GET_ORDER_BY_ID: Final = ("DELTA", "GET ORDER BY ID")

_SCRIPT_ID: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SUFFIXES: Final = frozenset({*EXTENSIONS, ".py"})


def script_format(path: Path) -> ScriptFormat:
    """``python`` for ``.py`` files, else the workflow format of the extension."""
    if path.suffix.lower() == ".py":
        return "python"
    workflow_format: Format = detect_format(path)
    return workflow_format


def is_script_id(value: str) -> bool:
    """Library script ids: lowercase letters, digits, ``-`` and ``_`` (max 64)."""
    return _SCRIPT_ID.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class Script:
    """A workflow file: from the operator catalog (read-only) or the script library."""

    id: str
    format: ScriptFormat
    path: Path
    editable: bool
    workflows: tuple[Workflow, ...] = ()
    error: str | None = None
    """Why a library script is not in the catalog (parse error or conflict)."""
    modified: float = 0.0
    info: ScriptInfo | None = None
    """The tasks of a Python script (from static analysis)."""

    def read(self) -> str:
        return self.path.read_bytes().decode("utf-8", errors="replace")


def parse_script(
    data: str | bytes,
    *,
    format: Format,
    name: str,
    internal_envs: Iterable[str] = (),
    source: str = "<script>",
) -> list[Workflow]:
    """Parse a library script: workflows default to :data:`CUSTOM_ENV`; internal envs are
    reserved for the operator catalog."""
    reserved = frozenset(internal_envs)
    workflows: list[Workflow] = []
    for workflow in nauto.loads(data, format=format, source=source, name=name):
        if workflow.env is None:
            workflow = workflow.model_copy(update={"env": CUSTOM_ENV})
        elif workflow.env in reserved:
            raise ParseError(
                f"env '{workflow.env}' is reserved for the service's own workflows",
                source=source,
            )
        workflows.append(workflow)
    return workflows


def analyze_file(path: Path, source: str) -> ScriptInfo:
    """Static analysis of a Python script file (raises ParseError)."""
    return analyze(decode_text(read_bytes(path, DEFAULT_LIMITS), source), filename=source)


def _scan_catalog(root: Path) -> list[Script]:
    if not root.is_dir():
        raise ConfigError(f"catalog directory not found: {root}")
    scripts = []
    for path in sorted(p for p in root.rglob("*") if p.suffix.lower() in _SUFFIXES):
        script_id = "catalog/" + path.relative_to(root).as_posix()
        kind = script_format(path)
        if kind == "python":
            info = analyze_file(path, script_id)
            scripts.append(
                Script(script_id, kind, path, False, (), None, path.stat().st_mtime, info)
            )
        else:
            workflows = tuple(nauto.load(path))
            scripts.append(
                Script(script_id, kind, path, False, workflows, None, path.stat().st_mtime)
            )
    return scripts


def _library_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files = sorted(
        path
        for path in directory.iterdir()
        if path.suffix.lower() in _SUFFIXES and is_script_id(path.stem) and path.is_file()
    )
    return files[:MAX_SCRIPTS]


def _scan_library(
    directory: Path, internal_envs: Iterable[str], owners: dict[tuple[str, str], str]
) -> list[Script]:
    """Load library scripts; ``owners`` maps taken (env, name) keys to script ids."""
    scripts: list[Script] = []
    seen: set[str] = set()
    for path in _library_files(directory):
        script_id, format = path.stem, script_format(path)
        modified = path.stat().st_mtime
        if format == "python":
            if script_id in seen:
                error = f"another file is already named '{script_id}'"
                scripts.append(
                    Script(script_id, format, path, True, error=error, modified=modified)
                )
                continue
            seen.add(script_id)
            try:
                info = analyze_file(path, path.name)
            except (NautoError, OSError) as exc:
                scripts.append(
                    Script(script_id, format, path, True, error=str(exc), modified=modified)
                )
                continue
            scripts.append(Script(script_id, format, path, True, modified=modified, info=info))
            continue
        try:
            if script_id in seen:
                raise ConfigError(f"another file is already named '{script_id}'")
            seen.add(script_id)
            data = read_bytes(path, DEFAULT_LIMITS)
            workflows = parse_script(
                data,
                format=format,
                name=script_id,
                internal_envs=internal_envs,
                source=path.name,
            )
        except (NautoError, OSError) as exc:
            scripts.append(Script(script_id, format, path, True, error=str(exc), modified=modified))
            continue
        clash = next(
            (wf for wf in workflows if (wf.env or "", wf.name) in owners),
            None,
        )
        if clash is not None:
            owner = owners[(clash.env or "", clash.name)]
            error = f"workflow {clash.env}/{clash.name} is already defined by {owner}"
            scripts.append(Script(script_id, format, path, True, tuple(workflows), error, modified))
            continue
        for workflow in workflows:
            owners[(workflow.env or "", workflow.name)] = script_id
        scripts.append(Script(script_id, format, path, True, tuple(workflows), None, modified))
    return scripts


class Catalog:
    def __init__(
        self,
        workflows: Iterable[Workflow],
        *,
        internal_envs: Iterable[str] = (),
        scripts: Iterable[Script] = (),
    ) -> None:
        self._internal = frozenset(internal_envs)
        self._workflows: dict[tuple[str, str], Workflow] = {}
        for workflow in workflows:
            if workflow.env is None:
                raise ConfigError(f"catalog workflow '{workflow.name}' needs an env")
            key = (workflow.env, workflow.name)
            if key in self._workflows:
                raise ConfigError(f"duplicate catalog entry {key}")
            self._workflows[key] = workflow
        self.scripts: tuple[Script, ...] = tuple(scripts)
        self._owners = {
            (workflow.env or "", workflow.name): script.id
            for script in self.scripts
            if script.error is None
            for workflow in script.workflows
        }

    @classmethod
    def load(
        cls,
        directory: Path | None = None,
        *,
        internal_envs: Iterable[str] = (),
        scripts_dir: Path | None = None,
    ) -> Catalog:
        """Load the operator catalog (default: bundled) and the optional script library."""
        internal = tuple(internal_envs)
        scripts = _scan_catalog(directory or BUNDLED_CATALOG)
        owners: dict[tuple[str, str], str] = {}
        for script in scripts:
            for workflow in script.workflows:
                owners.setdefault((workflow.env or "", workflow.name), script.id)
        if scripts_dir is not None:
            scripts += _scan_library(scripts_dir, internal, owners)
        workflows = [wf for script in scripts if script.error is None for wf in script.workflows]
        return cls(workflows, internal_envs=internal, scripts=scripts)

    def get(self, env: str, name: str) -> Workflow | None:
        return self._workflows.get((env, name))

    def require(self, key: tuple[str, str]) -> Workflow:
        workflow = self._workflows.get(key)
        if workflow is None:
            raise ConfigError(f"the catalog has no workflow {key[0]!r}/{key[1]!r}")
        return workflow

    def owner(self, env: str, name: str) -> str | None:
        """Id of the script defining (env, name), if known."""
        return self._owners.get((env, name))

    def is_public(self, workflow: Workflow) -> bool:
        return workflow.env not in self._internal

    def script(self, script_id: str) -> Script | None:
        return next((script for script in self.scripts if script.id == script_id), None)

    def visible_scripts(self) -> list[Script]:
        """Scripts shown to users: library scripts, catalog Python scripts and catalog
        files with public workflows."""
        return [
            script
            for script in self.scripts
            if script.editable
            or script.format == "python"
            or any(self.is_public(wf) for wf in script.workflows)
        ]

    def public_keys(self) -> list[dict[str, str]]:
        """Workflows users may request, as ``{"env", "name"}`` objects."""
        return [
            {"env": env, "name": name}
            for env, name in sorted(self._workflows)
            if env not in self._internal
        ]

    def __len__(self) -> int:
        return len(self._workflows)


# ---------------------------------------------------------------- library writes
def save_script(directory: Path, script_id: str, format: ScriptFormat, text: str) -> Path:
    """Atomically write a library script, replacing any version in another format."""
    if not is_script_id(script_id):
        raise ConfigError(f"invalid script id {script_id!r}")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{script_id}{SCRIPT_EXTENSIONS[format]}"
    temporary = directory / f".{script_id}.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_bytes(text.encode("utf-8"))
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    for extension in SCRIPT_EXTENSIONS.values():
        other = directory / f"{script_id}{extension}"
        if other != target:
            other.unlink(missing_ok=True)
    return target


def delete_script(directory: Path, script_id: str) -> bool:
    """Delete a library script (any format). Returns whether one existed."""
    if not is_script_id(script_id):
        return False
    found = False
    for extension in SCRIPT_EXTENSIONS.values():
        path = directory / f"{script_id}{extension}"
        if path.is_file():
            path.unlink()
            found = True
    return found


# ---------------------------------------------------------------- API cache
def _signature(*roots: Path | None) -> tuple[tuple[str, int, int], ...]:
    """A cheap fingerprint of the catalog files: names, sizes and modification times."""
    entries = []
    for root in roots:
        if root is None or not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() in _SUFFIXES:
                stat = path.stat()
                entries.append((str(path), stat.st_size, stat.st_mtime_ns))
    return tuple(entries)


class CatalogCache:
    """The API's view of the catalog, reloaded when its files change.

    Workers load the catalog per task; without this the API would keep validating
    requests against whatever existed at startup. The directories are re-fingerprinted at
    most every ``interval`` seconds (immediately after :meth:`invalidate`). A catalog that
    fails to load is reported and the last good one is kept, so a typo in one file cannot
    take the API down.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        internal_envs: Iterable[str] = (),
        scripts_dir: Path | None = None,
        interval: float = 5.0,
    ) -> None:
        self._root = directory or BUNDLED_CATALOG
        self._scripts_dir = scripts_dir
        self._internal = tuple(internal_envs)
        self._interval = interval
        self._signature = _signature(self._root, scripts_dir)
        self._catalog = self._load()
        self._checked = time.monotonic()
        self._lock = threading.Lock()

    def _load(self) -> Catalog:
        return Catalog.load(self._root, internal_envs=self._internal, scripts_dir=self._scripts_dir)

    def get(self) -> Catalog:
        now = time.monotonic()
        if now - self._checked < self._interval:
            return self._catalog
        with self._lock:
            if now - self._checked >= self._interval:
                self._checked = now
                self._refresh()
        return self._catalog

    def invalidate(self) -> None:
        """Re-check the files on the next :meth:`get` (after the API changed a script)."""
        self._checked = float("-inf")

    def _refresh(self) -> None:
        try:
            signature = _signature(self._root, self._scripts_dir)
            if signature == self._signature:
                return
            self._catalog = self._load()
            self._signature = signature
            logger.info("catalog reloaded: %d workflows", len(self._catalog))
        except (NautoError, OSError) as exc:
            logger.error("catalog reload failed, keeping the previous catalog: %s", exc)
