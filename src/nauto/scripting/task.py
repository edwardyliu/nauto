"""Tasks: the unit of work of a Python script.

::

    import nauto

    @nauto.task
    def sign_up(page: nauto.Page, name: str, country: str = "Japan") -> str:
        \"\"\"Sign one person up.\"\"\"
        page.goto("https://example.com/signup")
        page.fill("#name", name)
        ...
        return page.text("#result")

A task is a function whose **first parameter receives the page** (each run gets a fresh,
isolated browser session) and whose **other parameters are its inputs**. Inputs come
from Python (``nauto.run(sign_up, {"name": "Ada"})``), the command line
(``--var name=Ada``), data files (one run per row) or the job service. Values that
arrive as text are converted to the parameter's annotated type: ``int``, ``float``,
``bool`` (``true/false``, ``yes/no``, ``1/0``), ``Path``, ``date``/``datetime`` (ISO),
``list[...]``/``tuple[...]`` (comma-separated or a JSON array), ``dict`` (a JSON object),
``Literal[...]``, enums and ``X | None`` (empty or ``none`` gives ``None``).

The return value becomes the run's result (converted to JSON-compatible data).
``async def`` tasks receive an :class:`~nauto.api.aio.AsyncPage` instead.
"""

from __future__ import annotations

import collections.abc
import datetime as dt
import enum
import functools
import inspect
import json
import re
import types
import typing
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Generic, Literal, ParamSpec, TypeVar, get_args, get_origin, overload

from nauto.core.errors import ConfigError, InputError

__all__ = ["TASK_NAME", "Param", "Task", "coerce", "task"]

P = ParamSpec("P")
R = TypeVar("R")

TASK_NAME: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_TRUE: Final = frozenset({"true", "yes", "y", "on", "1"})
_FALSE: Final = frozenset({"false", "no", "n", "off", "0"})
_NONE: Final = frozenset({"", "none", "null"})
_EMPTY: Final = inspect.Parameter.empty
_SEQUENCES: Final = (list, tuple, set, frozenset, collections.abc.Sequence, collections.abc.Set)
_MAPPINGS: Final = (dict, collections.abc.Mapping)
_BUILTIN_NAMES: Final = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "Path": Path,
    "dict": dict,
    "list": list,
}


@dataclass(frozen=True, slots=True)
class Param:
    """One input of a task."""

    name: str
    annotation: Any = _EMPTY
    """The resolved type annotation (``inspect.Parameter.empty`` when there is none)."""
    default: Any = _EMPTY
    """The default value (``inspect.Parameter.empty`` when the input is required)."""

    @property
    def required(self) -> bool:
        return self.default is _EMPTY

    @property
    def type_name(self) -> str | None:
        """The annotation as people write it (``int``, ``list[str]``), if any."""
        if self.annotation is _EMPTY:
            return None
        if isinstance(self.annotation, type) and get_origin(self.annotation) is None:
            return self.annotation.__name__
        return str(self.annotation).replace("typing.", "")


class Task(Generic[P, R]):
    """A function marked with :func:`task`. Calling it calls the function unchanged."""

    __name__: str
    __qualname__: str
    __wrapped__: Callable[P, R]

    def __init__(
        self,
        function: Callable[P, R],
        *,
        name: str | None = None,
        retries: int = 0,
        timeout: float | None = None,
    ) -> None:
        if not callable(function) or not inspect.isfunction(inspect.unwrap(function)):
            raise ConfigError("@nauto.task decorates a function")
        task_name = name or function.__name__
        self.params, self.accepts_any = _inputs(function, task_name)
        if task_name == "<lambda>":
            raise ConfigError(
                "a lambda task needs a name: nauto.task(name='...')(lambda page: ...)"
            )
        if not TASK_NAME.fullmatch(task_name):
            raise ConfigError(f"invalid task name {task_name!r}")
        if not isinstance(retries, int) or not 0 <= retries <= 10:
            raise ConfigError("task retries must be an integer from 0 to 10")
        if timeout is not None and not (isinstance(timeout, int | float) and timeout > 0):
            raise ConfigError("task timeout must be a positive number of seconds")
        self.function = function
        self.name = task_name
        self.retries = retries
        """Times a failed run is started again (in a fresh browser session)."""
        self.timeout = float(timeout) if timeout is not None else None
        """Seconds one run may take (overrides the runner's ``job_timeout``)."""
        self.is_async = inspect.iscoroutinefunction(function)
        doc = inspect.getdoc(function) or ""
        self.description: str | None = doc.split("\n\n", 1)[0].strip() or None
        functools.update_wrapper(self, function)

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R:
        return self.function(*args, **kwargs)

    def __repr__(self) -> str:
        inputs = ", ".join(param.name for param in self.params)
        return f"<nauto task {self.name}({inputs})>"

    def param(self, name: str) -> Param | None:
        return next((param for param in self.params if param.name == name), None)

    def bind(self, inputs: Mapping[str, object]) -> dict[str, object]:
        """Check ``inputs`` against the task's parameters and convert text values to the
        annotated types. Raises :class:`~nauto.core.errors.InputError`."""
        known = {param.name: param for param in self.params}
        bound: dict[str, object] = {}
        for key, value in inputs.items():
            param = known.get(key)
            if param is None:
                if not self.accepts_any:
                    raise InputError(
                        f"{self.name}() has no input named {key!r}; "
                        f"its inputs are: {self.describe_inputs()}"
                    )
                bound[key] = value
                continue
            bound[key] = coerce(value, param.annotation, name=key)
        missing = [
            param.name for param in self.params if param.required and param.name not in bound
        ]
        if missing:
            raise InputError(f"{self.name}() needs a value for {', '.join(missing)}")
        return bound

    def describe_inputs(self) -> str:
        if not self.params:
            return "none" + (" (but it accepts any keyword input)" if self.accepts_any else "")
        return ", ".join(
            param.name if param.required else f"{param.name}={param.default!r}"
            for param in self.params
        )


def _inputs(function: Callable[..., Any], name: str) -> tuple[tuple[Param, ...], bool]:
    signature = inspect.signature(function)
    parameters = list(signature.parameters.values())
    if not parameters or parameters[0].kind not in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    ):
        raise ConfigError(
            f"task {name}: the first parameter receives the page, e.g. def {name}(page, ...)"
        )
    hints = _type_hints(function)
    params: list[Param] = []
    accepts_any = False
    for parameter in parameters[1:]:
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            raise ConfigError(f"task {name}: inputs are passed by name, so *args is not allowed")
        if parameter.kind is inspect.Parameter.POSITIONAL_ONLY:
            raise ConfigError(f"task {name}: input {parameter.name!r} cannot be positional-only")
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            accepts_any = True
            continue
        params.append(Param(parameter.name, hints.get(parameter.name, _EMPTY), parameter.default))
    return tuple(params), accepts_any


def _type_hints(function: Callable[..., Any]) -> dict[str, Any]:
    """Resolved annotations; unresolvable ones fall back to builtin names or ``Any``."""
    try:
        return typing.get_type_hints(function)
    except Exception:  # noqa: BLE001 - e.g. names imported only under TYPE_CHECKING
        resolved: dict[str, Any] = {}
        for key, annotation in getattr(function, "__annotations__", {}).items():
            if isinstance(annotation, str):
                resolved[key] = _BUILTIN_NAMES.get(annotation.strip(), Any)
            else:
                resolved[key] = annotation
        return resolved


@overload
def task(function: Callable[P, R], /) -> Task[P, R]: ...


@overload
def task(
    *, name: str | None = None, retries: int = 0, timeout: float | None = None
) -> Callable[[Callable[P, R]], Task[P, R]]: ...


def task(
    function: Callable[P, R] | None = None,
    /,
    *,
    name: str | None = None,
    retries: int = 0,
    timeout: float | None = None,
) -> Task[P, R] | Callable[[Callable[P, R]], Task[P, R]]:
    """Mark a function as a task: ``@nauto.task`` or ``@nauto.task(retries=2, timeout=120)``.

    ``name`` overrides the function's name, ``retries`` re-runs a failed run in a fresh
    browser session, ``timeout`` (seconds) limits each run.
    """
    if function is not None:
        return Task(function, name=name, retries=retries, timeout=timeout)

    def decorate(inner: Callable[P, R]) -> Task[P, R]:
        return Task(inner, name=name, retries=retries, timeout=timeout)

    return decorate


# ---------------------------------------------------------------- conversion
def coerce(value: object, annotation: Any, *, name: str) -> object:
    """Convert a text input to ``annotation``; other values are returned unchanged."""
    if not isinstance(value, str) or annotation in (_EMPTY, Any, object, str):
        return value
    origin = get_origin(annotation)
    if origin is typing.Union or origin is types.UnionType:
        return _coerce_union(value, get_args(annotation), name)
    if origin is Literal:
        return _coerce_literal(value, get_args(annotation), name)
    if origin is typing.Annotated:
        return coerce(value, get_args(annotation)[0], name=name)
    if origin in _SEQUENCES or annotation in (list, tuple, set, frozenset):
        return _coerce_sequence(value, origin or annotation, get_args(annotation), name)
    if origin in _MAPPINGS or annotation is dict:
        return _json(value, dict, name, "a JSON object")
    if annotation is bool:
        lowered = value.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        raise InputError(f"input {name!r} must be true or false, got {value!r}")
    if annotation is int:
        return _convert(value, int, name, "an integer")
    if annotation is float:
        return _convert(value, float, name, "a number")
    if isinstance(annotation, type) and issubclass(annotation, Path):
        return annotation(value)
    if annotation is dt.datetime:
        return _convert(value, dt.datetime.fromisoformat, name, "an ISO date-time")
    if annotation is dt.date:
        return _convert(value, dt.date.fromisoformat, name, "an ISO date (YYYY-MM-DD)")
    if annotation is dt.time:
        return _convert(value, dt.time.fromisoformat, name, "an ISO time (HH:MM)")
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return _coerce_enum(value, annotation, name)
    return value


def _convert(value: str, converter: Callable[[str], Any], name: str, expected: str) -> Any:
    try:
        return converter(value.strip())
    except (ValueError, TypeError):
        raise InputError(f"input {name!r} must be {expected}, got {value!r}") from None


def _json(value: str, kind: type, name: str, expected: str) -> Any:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        raise InputError(f"input {name!r} must be {expected}, got {value!r}") from None
    if not isinstance(parsed, kind):
        raise InputError(f"input {name!r} must be {expected}, got {value!r}")
    return parsed


def _coerce_union(value: str, members: tuple[Any, ...], name: str) -> object:
    others = [member for member in members if member is not type(None)]
    if len(others) < len(members) and value.strip().lower() in _NONE:
        return None
    if str in others:
        return value
    problem: InputError | None = None
    for member in others:
        try:
            return coerce(value, member, name=name)
        except InputError as exc:
            problem = problem or exc
    if problem is not None:
        raise problem
    return value


def _coerce_literal(value: str, choices: tuple[Any, ...], name: str) -> object:
    for choice in choices:
        if isinstance(choice, str):
            if value == choice:
                return choice
            continue
        try:
            if coerce(value, type(choice), name=name) == choice:
                return choice
        except InputError:
            continue
    listing = ", ".join(repr(choice) for choice in choices)
    raise InputError(f"input {name!r} must be one of {listing}, got {value!r}")


def _coerce_sequence(value: str, origin: Any, args: tuple[Any, ...], name: str) -> object:
    text = value.strip()
    if text.startswith("["):
        items: list[Any] = _json(text, list, name, "a JSON array")
    else:
        items = [part.strip() for part in text.split(",")] if text else []
    if origin is tuple and len(args) > 1 and args[-1] is not Ellipsis:
        if len(items) != len(args):
            raise InputError(f"input {name!r} needs {len(args)} values, got {len(items)}")
        return tuple(coerce(item, kind, name=name) for item, kind in zip(items, args, strict=True))
    kind = args[0] if args else Any
    converted = [coerce(item, kind, name=name) for item in items]
    if origin is tuple:
        return tuple(converted)
    if origin in (set, collections.abc.Set):
        return set(converted)
    if origin is frozenset:
        return frozenset(converted)
    return converted


def _coerce_enum(value: str, annotation: type[enum.Enum], name: str) -> enum.Enum:
    for member in annotation:
        if value == member.name or value == str(member.value):
            return member
    listing = ", ".join(str(member.value) for member in annotation)
    raise InputError(f"input {name!r} must be one of {listing}, got {value!r}")
