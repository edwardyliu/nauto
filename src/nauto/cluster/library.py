"""The cluster's script library: a folder of Python scripts and workflow documents that the
web UI edits and runs reference by id (``checkout.py`` is script ``checkout``)."""

from __future__ import annotations

import os
import re
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, get_args

from nauto.core.errors import ConfigError, NautoError, ParseError
from nauto.scripting.analyze import ScriptInfo, analyze
from nauto.workflows.ir import Workflow
from nauto.workflows.parsers import DEFAULT_LIMITS, loads
from nauto.workflows.parsers.common import decode_text, read_bytes

__all__ = [
    "EXTENSIONS",
    "MAX_SCRIPTS",
    "Library",
    "Script",
    "ScriptFormat",
    "is_script_id",
    "parse_source",
]

ScriptFormat = Literal["python", "json", "xml", "csv", "tsv"]
EXTENSIONS: Final[Mapping[ScriptFormat, str]] = {
    "python": ".py",
    "json": ".json",
    "xml": ".xml",
    "csv": ".csv",
    "tsv": ".tsv",
}
FORMATS: Final = get_args(ScriptFormat)
MAX_SCRIPTS: Final = 1_000
_ID: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_FORMAT_OF: Final = {extension: format for format, extension in EXTENSIONS.items()}


def is_script_id(value: str) -> bool:
    """Script ids: lowercase letters, digits, ``-`` and ``_`` (max 64)."""
    return _ID.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class Script:
    """A library script, parsed (or with the ``error`` that stopped it)."""

    id: str
    format: ScriptFormat
    path: Path
    modified: float
    workflows: tuple[Workflow, ...] = ()
    info: ScriptInfo | None = None
    error: str | None = None

    def read(self) -> str:
        return self.path.read_bytes().decode("utf-8", errors="replace")

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "format": self.format,
            "modified": self.modified,
            "error": self.error,
            "description": self.info.description if self.info else None,
            "tasks": [task.to_dict() for task in self.info.tasks] if self.info else [],
            "workflows": [describe_workflow(workflow) for workflow in self.workflows],
        }


def describe_workflow(workflow: Workflow) -> dict[str, Any]:
    return {
        "env": workflow.env,
        "name": workflow.name,
        "description": workflow.description,
        "steps": len(workflow.steps),
    }


def parse_source(
    source: str | bytes, format: ScriptFormat, name: str
) -> tuple[tuple[Workflow, ...], ScriptInfo | None]:
    """Parse a script (raises :class:`ParseError`): workflows, or a Python script's tasks."""
    filename = f"{name}{EXTENSIONS[format]}"
    if format == "python":
        text = source if isinstance(source, str) else decode_text(source, filename)
        return (), analyze(text, filename=filename)
    workflows = tuple(loads(source, format=format, source=filename, name=name))
    keys = [(workflow.env or "", workflow.name) for workflow in workflows]
    duplicate = next((key for key in keys if keys.count(key) > 1), None)
    if duplicate is not None:
        raise ParseError(f"the document defines workflow {duplicate[1]!r} twice", source=filename)
    return workflows, None


class Library:
    """Scripts in ``directory`` (read-only when ``writable`` is false)."""

    def __init__(self, directory: Path | None, *, writable: bool = True) -> None:
        self.directory = directory
        self.writable = writable and directory is not None
        self._lock = threading.Lock()
        self._cache: tuple[tuple[tuple[str, int, int], ...], list[Script]] | None = None

    def _files(self) -> list[Path]:
        if self.directory is None or not self.directory.is_dir():
            return []
        found = sorted(
            path
            for path in self.directory.iterdir()
            if path.suffix.lower() in _FORMAT_OF and is_script_id(path.stem) and path.is_file()
        )
        return found[:MAX_SCRIPTS]

    def scripts(self) -> list[Script]:
        """Every script, parsed; re-read only when a file changed."""
        files = self._files()
        signature = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files)
        with self._lock:
            if self._cache is not None and self._cache[0] == signature:
                return list(self._cache[1])
        scripts: list[Script] = []
        seen: set[str] = set()
        for path in files:
            script_id, format = path.stem, _FORMAT_OF[path.suffix.lower()]
            modified = path.stat().st_mtime
            if script_id in seen:
                scripts.append(
                    Script(
                        script_id,
                        format,
                        path,
                        modified,
                        error=f"another file is already named '{script_id}'",
                    )
                )
                continue
            seen.add(script_id)
            try:
                workflows, info = parse_source(read_bytes(path, DEFAULT_LIMITS), format, script_id)
            except (NautoError, OSError) as exc:
                scripts.append(Script(script_id, format, path, modified, error=str(exc)))
                continue
            scripts.append(Script(script_id, format, path, modified, workflows, info))
        with self._lock:
            self._cache = (signature, scripts)
        return list(scripts)

    def get(self, script_id: str) -> Script | None:
        if not is_script_id(script_id):
            return None
        return next((script for script in self.scripts() if script.id == script_id), None)

    def _require_writable(self) -> Path:
        if not self.writable or self.directory is None:
            raise ConfigError("script editing is disabled on this cluster (set NAUTO_SCRIPTS_DIR)")
        return self.directory

    def save(self, script_id: str, format: ScriptFormat, source: str) -> tuple[Script, bool]:
        """Validate and atomically write a script, replacing any version in another
        format. Returns the script and whether it is new."""
        directory = self._require_writable()
        if not is_script_id(script_id):
            raise ConfigError("script names use lowercase letters, digits, '-' and '_' (max 64)")
        parse_source(source, format, script_id)
        existing = self.get(script_id)
        if existing is None and len(self._files()) >= MAX_SCRIPTS:
            raise ConfigError(f"the script library is full ({MAX_SCRIPTS} scripts)")
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{script_id}{EXTENSIONS[format]}"
        temporary = directory / f".{script_id}.{uuid.uuid4().hex}.tmp"
        try:
            temporary.write_bytes(source.encode("utf-8"))
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        for extension in EXTENSIONS.values():
            other = directory / f"{script_id}{extension}"
            if other != target:
                other.unlink(missing_ok=True)
        saved = self.get(script_id)
        if saved is None:  # pragma: no cover - just written
            raise ConfigError("the script could not be saved")
        return saved, existing is None

    def delete(self, script_id: str) -> bool:
        directory = self._require_writable()
        if not is_script_id(script_id):
            return False
        found = False
        for extension in EXTENSIONS.values():
            path = directory / f"{script_id}{extension}"
            if path.is_file():
                path.unlink()
                found = True
        return found
