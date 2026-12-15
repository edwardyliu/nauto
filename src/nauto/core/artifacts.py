"""Artifact storage with path-traversal-safe names.

Artifact names come from workflow authors and from page titles (untrusted), so every name
is reduced to ``[A-Za-z0-9._-]``, prefixed with a sequence number (which also defuses
Windows reserved device names such as ``CON``) and written inside
``<artifacts_dir>/<job id>/``; the resolved path is verified to stay inside that directory.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Final

from nauto.core.results import Artifact, ArtifactKind

__all__ = ["ArtifactStore", "safe_name"]

_UNSAFE: Final = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(name: str, fallback: str, *, limit: int = 80) -> str:
    """Reduce ``name`` to a safe file-name component."""
    cleaned = _UNSAFE.sub("-", name).strip(".-")[:limit].strip(".-")
    return cleaned or fallback


class ArtifactStore:
    """Saves artifacts for one job, on disk (``root`` given) or in memory."""

    def __init__(self, root: Path | None, job_id: str) -> None:
        self._directory = root / safe_name(job_id, "job") if root is not None else None
        self._count = 0

    @property
    def directory(self) -> Path | None:
        """Where this job's files go, or ``None`` when artifacts stay in memory."""
        return self._directory

    def reserve(self, name: str, kind: ArtifactKind, extension: str) -> str:
        """Allocate the next safe file name (for files written by the browser itself)."""
        self._count += 1
        return f"{self._count:03d}-{safe_name(name, kind)}.{extension}"

    async def save(
        self,
        *,
        name: str,
        kind: ArtifactKind,
        data: bytes,
        media_type: str,
        extension: str,
    ) -> Artifact:
        filename = self.reserve(name, kind, extension)
        if self._directory is None:
            return Artifact(
                name=filename, kind=kind, media_type=media_type, size=len(data), data=data
            )
        directory = self._directory
        path = await asyncio.to_thread(_write, directory, filename, data)
        return Artifact(name=filename, kind=kind, media_type=media_type, size=len(data), path=path)


def _write(directory: Path, filename: str, data: bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    root = directory.resolve()
    path = (root / filename).resolve()
    if path.parent != root:  # defence in depth; safe_name() already prevents this
        raise ValueError(f"refusing to write outside {root}")
    path.write_bytes(data)
    return path
