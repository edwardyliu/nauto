"""Workflow parsers: every declarative format compiles into :class:`nauto.workflows.ir.Workflow`.

==========  =====================  =====================================================
Format      Extensions             Notes
==========  =====================  =====================================================
``json``    ``.json``              canonical IR shape; v1 journals detected automatically
``xml``     ``.xml``               parsed with defusedxml (no DTDs/entities)
``csv``     ``.csv``, ``.tsv``     one step per row
==========  =====================  =====================================================

Python scripts (``.py``) are not workflows: they are run by the task runner
(:func:`nauto.load_script`, ``nauto run script.py``) and inspected without running by
:mod:`nauto.scripting.analyze`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal

from nauto.core.errors import ParseError
from nauto.workflows.ir import Workflow
from nauto.workflows.parsers.common import (
    DEFAULT_LIMITS,
    Limits,
    check_total_steps,
    decode_text,
    read_bytes,
    read_text,
)
from nauto.workflows.parsers.csv_format import parse_csv
from nauto.workflows.parsers.data import load_rows, parse_rows
from nauto.workflows.parsers.json_format import parse_json
from nauto.workflows.parsers.xml_format import parse_xml

__all__ = [
    "DEFAULT_LIMITS",
    "EXTENSIONS",
    "Format",
    "Limits",
    "detect_format",
    "load",
    "load_rows",
    "loads",
    "parse_rows",
    "read_text",
]

Format = Literal["json", "xml", "csv", "tsv"]

EXTENSIONS: Final[Mapping[str, Format]] = {
    ".json": "json",
    ".xml": "xml",
    ".csv": "csv",
    ".tsv": "tsv",
}


def detect_format(path: str | Path) -> Format:
    """Infer the format from a file extension."""
    suffix = Path(path).suffix.lower()
    if suffix == ".py":
        raise ParseError(
            "this is a Python script, not a workflow: run it with 'nauto run' or load its "
            "tasks with nauto.load_script()",
            source=str(path),
        )
    if suffix == ".nauto":
        raise ParseError(
            "the .nauto scripting language was replaced by Python scripts: rewrite it as a "
            "@nauto.task function in a .py file (see docs/SCRIPTING.md)",
            source=str(path),
        )
    try:
        return EXTENSIONS[suffix]
    except KeyError:
        known = ", ".join(EXTENSIONS)
        raise ParseError(
            f"cannot infer the format from '{suffix or 'no extension'}' (known: {known}); "
            "pass format=...",
            source=str(path),
        ) from None


def loads(
    data: str | bytes,
    *,
    format: Format,
    source: str = "<string>",
    name: str = "workflow",
    limits: Limits = DEFAULT_LIMITS,
) -> list[Workflow]:
    """Parse a document held in memory.

    ``name`` is used for workflows whose document does not name them (CSV files).
    """
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if len(raw) > limits.max_bytes:
        raise ParseError(f"document is larger than {limits.max_bytes} bytes", source=source)
    try:
        if format == "xml":
            workflows = parse_xml(raw, source=source, default_name=name, limits=limits)
        else:
            text = decode_text(raw, source)
            if format == "json":
                workflows = parse_json(text, source=source, default_name=name, limits=limits)
            elif format in {"csv", "tsv"}:
                delimiter = "\t" if format == "tsv" else ","
                workflows = parse_csv(
                    text, source=source, default_name=name, limits=limits, delimiter=delimiter
                )
            else:
                raise ParseError(f"unknown format '{format}'", source=source)
    except ParseError as exc:
        raise exc.with_source(source) from None
    check_total_steps(workflows, limits, source)
    return workflows


def load(
    path: str | Path,
    *,
    format: Format | None = None,
    limits: Limits = DEFAULT_LIMITS,
) -> list[Workflow]:
    """Parse a workflow file; the format is inferred from the extension unless given."""
    file_path = Path(path)
    resolved = format or detect_format(file_path)
    data = read_bytes(file_path, limits)
    return loads(data, format=resolved, source=str(file_path), name=file_path.stem, limits=limits)
