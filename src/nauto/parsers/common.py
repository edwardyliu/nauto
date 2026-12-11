"""Building blocks shared by every input format.

All parsers funnel through :func:`build_step` and :func:`build_workflow`, so alias
resolution, positional binding, validation and error reporting behave identically
whatever the source format.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from nauto.errors import ParseError
from nauto.ir import ACTIONS, ALIASES, STEP_ADAPTER, BaseStep, Step, Workflow

__all__ = [
    "DEFAULT_LIMITS",
    "STEP_FIELDS",
    "Limits",
    "Location",
    "bind_positional",
    "build_step",
    "build_workflow",
    "check_total_steps",
    "decode_text",
    "read_bytes",
    "read_text",
    "resolve_action",
    "suggest",
]


@dataclass(frozen=True, slots=True)
class Limits:
    """Resource limits applied while parsing untrusted documents."""

    max_bytes: int = 2 * 1024 * 1024
    """Largest accepted document, in bytes."""
    max_steps: int = 10_000
    """Most steps a document may produce (after DSL loop unrolling)."""
    max_workflows: int = 1_000
    """Most workflows per document."""
    max_rows: int = 100_000
    """Most CSV rows (step files and data files)."""
    max_depth: int = 32
    """Deepest JSON nesting accepted."""
    max_loop_iterations: int = 100_000
    """Total DSL loop iterations allowed while unrolling."""
    max_string_length: int = 100_000
    """Longest string the DSL may build at compile time."""
    max_operations: int = 1_000_000
    """Statements and expressions the DSL compiler may evaluate in total."""
    max_call_depth: int = 32
    """Deepest nesting of DSL function calls."""


DEFAULT_LIMITS: Final = Limits()

STEP_FIELDS: Final[frozenset[str]] = frozenset(
    name for step_type in ACTIONS.values() for name in step_type.model_fields
)
"""Every field name used by any step (``action`` included)."""


@dataclass(frozen=True, slots=True)
class Location:
    """Where an item came from, for error messages."""

    source: str
    line: int | None = None
    column: int | None = None
    path: str | None = None

    def error(self, message: str) -> ParseError:
        return ParseError(
            message, source=self.source, line=self.line, column=self.column, location=self.path
        )


def suggest(word: str, candidates: Iterable[str]) -> str:
    """Return ``" (did you mean 'x'?)"`` for the closest candidate, or an empty string."""
    matches = difflib.get_close_matches(word, list(candidates), n=1, cutoff=0.6)
    return f" (did you mean '{matches[0]}'?)" if matches else ""


def resolve_action(name: str, where: Location) -> tuple[type[BaseStep], Mapping[str, object]]:
    """Map an action name or alias to its step class and alias-fixed fields."""
    if name in ACTIONS:
        return ACTIONS[name], {}
    if name in ALIASES:
        canonical, fixed = ALIASES[name]
        return ACTIONS[canonical], fixed
    raise where.error(f"unknown action '{name}'{suggest(name, [*ACTIONS, *ALIASES])}")


def bind_positional(
    step_type: type[BaseStep], args: Sequence[object], *, action: str, where: Location
) -> dict[str, object]:
    """Bind positional arguments using the step's ``positional`` specification."""
    spec = step_type.positional
    if len(args) > len(spec):
        listing = ", ".join(p.rstrip("?") for p in spec) or "none"
        raise where.error(
            f"{action}() takes at most {len(spec)} positional argument(s) ({listing}), "
            f"got {len(args)}"
        )
    optional = [p[:-1] for p in spec if p.endswith("?")]
    required = [p for p in spec if not p.endswith("?")]
    extra = len(args) - len(required)
    names = optional[:extra] + required if extra > 0 else required[: len(args)]
    return dict(zip(names, args, strict=True))


def _describe(exc: ValidationError, action: str) -> str:
    parts: list[str] = []
    for error in exc.errors(include_url=False):
        loc = [str(item) for item in error["loc"]]
        if loc and loc[0] == action:  # discriminated-union tag
            loc = loc[1:]
        field = ".".join(loc)
        if error["type"] == "extra_forbidden" and field:
            step_type = ACTIONS.get(action)
            known = step_type.model_fields if step_type else ()
            parts.append(f"unknown parameter '{field}'{suggest(field, known)}")
            continue
        message = error["msg"]
        if message.startswith("Value error, "):
            message = message[len("Value error, ") :]
        parts.append(f"{field}: {message}" if field else message)
    return "; ".join(parts)


def build_step(action: str, fields: Mapping[str, object], where: Location) -> Step:
    """Validate one step given its action name (or alias) and field values."""
    step_type, fixed = resolve_action(action, where)
    canonical = step_type.model_fields["action"].default
    for name, value in fixed.items():
        if name in fields and fields[name] != value:
            raise where.error(f"'{action}' always sets {name}={value!r}; use '{canonical}'")
    if "action" in fields:
        raise where.error("'action' cannot be passed as a parameter")
    data = {**fixed, **fields, "action": canonical}
    try:
        return STEP_ADAPTER.validate_python(data)
    except ValidationError as exc:
        raise where.error(f"invalid '{action}' step: {_describe(exc, str(canonical))}") from None


def build_workflow(
    *,
    name: object,
    steps: Sequence[Step],
    where: Location,
    env: object = None,
    description: object = None,
    variables: object = None,
) -> Workflow:
    """Validate workflow-level fields around already-validated steps."""
    data: dict[str, object] = {"name": name, "steps": tuple(steps)}
    if env is not None:
        data["env"] = env
    if description is not None:
        data["description"] = description
    if variables is not None:
        data["variables"] = variables
    try:
        return Workflow.model_validate(data)
    except ValidationError as exc:
        details = []
        for error in exc.errors(include_url=False):
            field = ".".join(str(item) for item in error["loc"])
            message = error["msg"]
            if error["type"] == "too_short" and field == "steps":
                message = "a workflow needs at least one step"
            details.append(f"{field}: {message}" if field else message)
        label = name if isinstance(name, str) else "?"
        raise where.error(f"invalid workflow '{label}': {'; '.join(details)}") from None


def check_total_steps(workflows: Sequence[Workflow], limits: Limits, source: str) -> None:
    """Enforce the per-document workflow and step limits."""
    if len(workflows) > limits.max_workflows:
        raise ParseError(
            f"too many workflows ({len(workflows)} > {limits.max_workflows})", source=source
        )
    total = sum(len(workflow.steps) for workflow in workflows)
    if total > limits.max_steps:
        raise ParseError(f"too many steps ({total} > {limits.max_steps})", source=source)


def read_bytes(path: Path, limits: Limits = DEFAULT_LIMITS) -> bytes:
    """Read a file, refusing anything larger than ``limits.max_bytes``."""
    try:
        with path.open("rb") as handle:
            data = handle.read(limits.max_bytes + 1)
    except OSError as exc:
        raise ParseError(f"cannot read file: {exc.strerror or exc}", source=str(path)) from None
    if len(data) > limits.max_bytes:
        raise ParseError(f"file is larger than {limits.max_bytes} bytes", source=str(path))
    return data


def decode_text(data: bytes, source: str) -> str:
    """Decode UTF-8 (a leading BOM, as written by Excel, is ignored)."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError(f"not valid UTF-8 (byte {exc.start})", source=source) from None


def read_text(path: Path, limits: Limits = DEFAULT_LIMITS) -> str:
    """Read a UTF-8 text file, enforcing ``limits.max_bytes``."""
    return decode_text(read_bytes(path, limits), str(path))
