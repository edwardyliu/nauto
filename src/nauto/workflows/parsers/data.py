"""Data files for data-driven runs: each row becomes the variables of one job.

* ``.csv`` / ``.tsv``: the header row names the variables; empty rows are skipped.
* ``.json``: a list of flat objects with string, number or boolean values.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from nauto.core.errors import ParseError
from nauto.workflows.parsers.common import DEFAULT_LIMITS, Limits, read_text
from nauto.workflows.parsers.json_format import decode

__all__ = ["load_rows", "parse_rows"]

_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def _check_name(name: str, source: str, line: int | None = None) -> str:
    if not _NAME.fullmatch(name):
        raise ParseError(f"'{name}' is not a valid variable name", source=source, line=line)
    return name


def _csv_rows(text: str, *, source: str, limits: Limits, delimiter: str) -> list[dict[str, str]]:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    header: list[str] | None = None
    rows: list[dict[str, str]] = []
    try:
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            if header is None:
                header = [_check_name(cell.strip(), source, reader.line_num) for cell in row]
                if len(set(header)) != len(header):
                    raise ParseError("duplicate column names", source=source, line=reader.line_num)
                continue
            if len(row) > len(header):
                raise ParseError(
                    "row has more cells than the header", source=source, line=reader.line_num
                )
            rows.append({name: cell.strip() for name, cell in zip(header, row, strict=False)})
            if len(rows) > limits.max_rows:
                raise ParseError(f"more than {limits.max_rows} rows", source=source)
    except csv.Error as exc:
        raise ParseError(f"malformed CSV: {exc}", source=source, line=reader.line_num) from None
    return rows


def _json_rows(text: str, *, source: str, limits: Limits) -> list[dict[str, str]]:
    document = decode(text, source=source, limits=limits)
    if not isinstance(document, list):
        raise ParseError("expected a JSON list of objects", source=source)
    if len(document) > limits.max_rows:
        raise ParseError(f"more than {limits.max_rows} rows", source=source)
    rows: list[dict[str, str]] = []
    for index, item in enumerate(document):
        if not isinstance(item, Mapping):
            raise ParseError("each row must be an object", source=source, location=str(index))
        row: dict[str, str] = {}
        for key, value in item.items():
            _check_name(key, source)
            if isinstance(value, bool):
                row[key] = "true" if value else "false"
            elif isinstance(value, str | int | float):
                row[key] = str(value)
            else:
                raise ParseError(
                    f"'{key}' must be a string, number or boolean",
                    source=source,
                    location=str(index),
                )
        rows.append(row)
    return rows


def parse_rows(
    text: str, *, kind: str, source: str = "<data>", limits: Limits = DEFAULT_LIMITS
) -> list[dict[str, str]]:
    """Parse data rows; ``kind`` is ``csv``, ``tsv`` or ``json``."""
    if kind == "json":
        return _json_rows(text, source=source, limits=limits)
    if kind in {"csv", "tsv"}:
        delimiter = "\t" if kind == "tsv" else ","
        return _csv_rows(text, source=source, limits=limits, delimiter=delimiter)
    raise ParseError(f"unsupported data format '{kind}' (use csv, tsv or json)", source=source)


def load_rows(path: str | Path, *, limits: Limits = DEFAULT_LIMITS) -> list[dict[str, str]]:
    """Load data rows from a ``.csv``, ``.tsv`` or ``.json`` file."""
    file_path = Path(path)
    kind = file_path.suffix.lower().lstrip(".")
    return parse_rows(read_text(file_path, limits), kind=kind, source=str(file_path), limits=limits)
