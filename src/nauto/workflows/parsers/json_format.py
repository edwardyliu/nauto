"""JSON workflow documents.

Accepted shapes::

    {"name": "...", "steps": [{"action": "goto", "url": "..."}, ...]}   # one workflow
    {"workflows": [{...}, {...}]}                                        # several
    [{...}, {...}]                                                       # several

Hardening: the size limit is enforced before decoding; duplicate keys, ``NaN`` and
``Infinity`` are rejected; nesting deeper than ``Limits.max_depth`` is rejected; numbers
with absurd digit counts fail in the decoder (CPython's int-conversion limit).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

from nauto.core.errors import ParseError
from nauto.workflows.ir import Workflow
from nauto.workflows.parsers.common import Limits, Location, build_step, build_workflow, suggest

__all__ = ["parse_json", "workflow_from_mapping"]

_WORKFLOW_KEYS: Final = frozenset({"name", "env", "description", "variables", "steps"})


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key '{key}'")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"'{name}' is not valid JSON")


def _check_depth(document: object, max_depth: int, source: str) -> None:
    stack: list[tuple[object, int]] = [(document, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > max_depth:
            raise ParseError(f"document is nested deeper than {max_depth} levels", source=source)
        if isinstance(node, Mapping):
            stack.extend((child, depth + 1) for child in node.values())
        elif isinstance(node, list):
            stack.extend((child, depth + 1) for child in node)


def decode(text: str, *, source: str, limits: Limits) -> object:
    """Decode JSON text with the hardening rules described in the module docstring."""
    try:
        document: object = json.loads(
            text, object_pairs_hook=_object_pairs, parse_constant=_reject_constant
        )
    except json.JSONDecodeError as exc:
        raise ParseError(exc.msg, source=source, line=exc.lineno, column=exc.colno) from None
    except RecursionError:
        raise ParseError("document is nested too deeply", source=source) from None
    except ValueError as exc:
        raise ParseError(str(exc), source=source) from None
    _check_depth(document, limits.max_depth, source)
    return document


def workflow_from_mapping(item: object, *, where: Location, default_name: str) -> Workflow:
    """Build a :class:`Workflow` from a decoded JSON-like mapping.

    ``where.path`` is the document path of ``item`` (``None`` for a top-level object).
    """
    if not isinstance(item, Mapping):
        raise where.error("a workflow must be an object")
    unknown = sorted(set(item) - _WORKFLOW_KEYS)
    if unknown:
        raise where.error(
            f"unknown workflow key '{unknown[0]}'{suggest(unknown[0], _WORKFLOW_KEYS)}"
        )
    raw_steps = item.get("steps")
    if not isinstance(raw_steps, list):
        raise where.error("'steps' must be a list of step objects")
    prefix = f"{where.path}." if where.path else ""
    steps = []
    for index, raw in enumerate(raw_steps):
        step_where = Location(where.source, path=f"{prefix}steps.{index}")
        if not isinstance(raw, Mapping):
            raise step_where.error("a step must be an object with an 'action' key")
        action = raw.get("action")
        if not isinstance(action, str):
            raise step_where.error("missing 'action' (a string such as \"click\")")
        fields = {key: value for key, value in raw.items() if key != "action"}
        steps.append(build_step(action, fields, step_where))
    return build_workflow(
        name=item.get("name", default_name),
        env=item.get("env"),
        description=item.get("description"),
        variables=item.get("variables"),
        steps=steps,
        where=where,
    )


def parse_json(text: str, *, source: str, default_name: str, limits: Limits) -> list[Workflow]:
    """Parse a JSON document into workflows."""
    document = decode(text, source=source, limits=limits)
    if isinstance(document, Mapping) and "commands" in document:
        raise ParseError(
            'this is a nauto 1 journal ({"commands": [...]}), which nauto 3 no longer reads: '
            "convert it once with nauto 2 (nauto compile journal.json > workflow.json)",
            source=source,
        )

    items: Sequence[object]
    if isinstance(document, list):
        items = document
    elif isinstance(document, Mapping) and "workflows" in document:
        if set(document) != {"workflows"} or not isinstance(document["workflows"], list):
            raise ParseError('expected {"workflows": [...]} with no other keys', source=source)
        items = document["workflows"]
    elif isinstance(document, Mapping):
        items = [document]
    else:
        raise ParseError("expected a workflow object or a list of workflows", source=source)

    many = isinstance(document, list) or len(items) > 1
    return [
        workflow_from_mapping(
            item,
            where=Location(source, path=f"workflows.{index}" if many else None),
            default_name=default_name if not many else f"{default_name}-{index + 1}",
        )
        for index, item in enumerate(items)
    ]
