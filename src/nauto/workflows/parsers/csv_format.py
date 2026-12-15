"""CSV workflow documents (one step per row).

The header row names the columns. Recognised columns:

``action``
    Required. The action name (or alias), or ``var`` for a default-variable row.
``target`` / ``value``
    Generic columns bound to the action's first / second positional parameter
    (``goto,https://example.com`` → ``url``; ``fill,#name,Ada`` → ``selector``, ``value``).
``options``
    Extra fields as ``key=value`` pairs separated by ``;`` (``state=hidden;timeout=5``).
``workflow``
    Optional. Rows with the same value form one workflow (in order of first appearance).
*any step field*
    A column named after a field (``selector``, ``timeout``, ``optional`` ...) sets it.

Empty cells are ignored; rows whose first cell starts with ``#`` are comments. A ``var``
row declares a default variable: ``var,base_url,http://127.0.0.1:8000``. ``.tsv`` files
use a tab delimiter.
"""

from __future__ import annotations

import csv
import io
from typing import Final

from nauto.core.errors import ParseError
from nauto.workflows.ir import Step, Workflow
from nauto.workflows.parsers.common import (
    STEP_FIELDS,
    Limits,
    Location,
    build_step,
    build_workflow,
    resolve_action,
    suggest,
)

__all__ = ["parse_csv"]

_GENERIC: Final = frozenset({"action", "target", "value", "options", "workflow"})
_VARIABLE_ROW: Final = "var"


def _parse_options(text: str, where: Location) -> dict[str, str]:
    options: dict[str, str] = {}
    for chunk in text.split(";"):
        if not chunk.strip():
            continue
        key, sep, value = chunk.partition("=")
        key = key.strip()
        if not sep or not key:
            raise where.error(f"options must look like key=value;key=value, got {chunk!r}")
        if key in options:
            raise where.error(f"option '{key}' given twice")
        options[key] = value.strip()
    return options


def _row_fields(action: str, cells: dict[str, str], where: Location) -> dict[str, object]:
    step_type, _ = resolve_action(action, where)
    spec = [name.rstrip("?") for name in step_type.positional]
    fields: dict[str, object] = {}

    def put(name: str, value: str, origin: str) -> None:
        if name in fields:
            raise where.error(f"'{name}' is set twice (again by {origin})")
        fields[name] = value

    for column, position in (("target", 0), ("value", 1)):
        if column in cells:
            if position >= len(spec):
                raise where.error(
                    f"'{action}' takes no {column!r} column (it has no such argument)"
                )
            put(spec[position], cells[column], f"the {column!r} column")
    for column, value in cells.items():
        if column not in _GENERIC:
            put(column, value, f"the {column!r} column")
    if "options" in cells:
        for key, value in _parse_options(cells["options"], where).items():
            put(key, value, "options")
    return fields


def parse_csv(
    text: str,
    *,
    source: str,
    default_name: str,
    limits: Limits,
    delimiter: str = ",",
) -> list[Workflow]:
    """Parse a CSV (or TSV) document into workflows."""
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    header: list[str] | None = None
    groups: dict[str, tuple[list[Step], dict[str, str]]] = {}
    rows = 0
    try:
        for row in reader:
            where = Location(source, line=reader.line_num)
            if not any(cell.strip() for cell in row) or row[0].lstrip().startswith("#"):
                continue
            if header is None:
                header = [cell.strip().lower() for cell in row]
                _validate_header(header, where)
                continue
            rows += 1
            if rows > limits.max_rows:
                raise where.error(f"too many rows (limit {limits.max_rows})")
            if len(row) > len(header):
                raise where.error(f"row has {len(row)} cells but the header has {len(header)}")
            cells = {
                column: cell.strip()
                for column, cell in zip(header, row, strict=False)
                if cell.strip() != ""
            }
            action = cells.pop("action", None)
            if action is None:
                raise where.error("missing action")
            group = cells.pop("workflow", default_name)
            steps, variables = groups.setdefault(group, ([], {}))
            if action == _VARIABLE_ROW:
                name, value = cells.get("target"), cells.get("value", "")
                if name is None or set(cells) - {"target", "value"}:
                    raise where.error("a var row needs exactly a name (target) and a value")
                variables[name] = value
                continue
            steps.append(build_step(action, _row_fields(action, cells, where), where))
    except csv.Error as exc:
        raise ParseError(f"malformed CSV: {exc}", source=source, line=reader.line_num) from None

    if header is None:
        raise ParseError(
            "empty document: expected a header row and at least one step", source=source
        )
    return [
        build_workflow(
            name=name,
            steps=steps,
            variables=variables or None,
            where=Location(source, path=f"workflow[{name}]"),
        )
        for name, (steps, variables) in groups.items()
    ]


def _validate_header(header: list[str], where: Location) -> None:
    if "action" not in header:
        raise where.error("the header row must include an 'action' column")
    seen: set[str] = set()
    for column in header:
        if column in seen:
            raise where.error(f"duplicate column '{column}'")
        seen.add(column)
        if column not in _GENERIC and column not in STEP_FIELDS:
            raise where.error(
                f"unknown column '{column}'{suggest(column, [*_GENERIC, *STEP_FIELDS])}"
            )
