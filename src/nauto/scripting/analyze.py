"""Static analysis of Python scripts: tasks, inputs and syntax errors without running them.

The job service never runs a script to find out what it contains: listing, checking and
validating requests all use this module, which only builds a syntax tree
(:func:`ast.parse`) and reads it. A task is found when a **top-level** function is
decorated with ``@nauto.task`` (or ``@task`` imported from ``nauto``), with or without
options; options must be literal values. Tasks created any other way (assigned,
generated in a loop) still run locally but are invisible here.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Final

from nauto.core.errors import ParseError, ScriptError
from nauto.scripting.task import TASK_NAME

__all__ = ["MAX_SOURCE_BYTES", "ParamInfo", "ScriptInfo", "TaskInfo", "analyze"]

MAX_SOURCE_BYTES: Final = 1_000_000
_OPTIONS: Final[dict[str, type | tuple[type, ...]]] = {
    "name": str,
    "retries": int,
    "timeout": (int, float),
}


@dataclass(frozen=True, slots=True)
class ParamInfo:
    """One input of a task, as written in the source."""

    name: str
    annotation: str | None = None
    """The annotation's source text (``int``, ``list[str]``)."""
    default: str | None = None
    """The default value's source text; ``None`` when the input is required."""

    @property
    def required(self) -> bool:
        return self.default is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "annotation": self.annotation,
            "default": self.default,
            "required": self.required,
        }


@dataclass(frozen=True, slots=True)
class TaskInfo:
    """A task found in a script."""

    name: str
    function: str
    line: int
    description: str | None = None
    params: tuple[ParamInfo, ...] = ()
    accepts_any: bool = False
    """Whether it takes ``**kwargs`` (any input name is accepted)."""
    is_async: bool = False
    retries: int = 0
    timeout: float | None = None

    def param(self, name: str) -> ParamInfo | None:
        return next((param for param in self.params if param.name == name), None)

    def check_inputs(self, names: set[str], rows: list[set[str]] | None = None) -> None:
        """Raise :class:`~nauto.core.errors.ScriptError` for unknown inputs or required inputs
        missing from ``names`` and from any row."""
        known = {param.name for param in self.params}
        every = [names | row for row in rows] if rows else [names]
        for provided in every:
            unknown = sorted(provided - known)
            if unknown and not self.accepts_any:
                listing = ", ".join(sorted(known)) or "none"
                raise ScriptError(
                    f"task {self.name} has no input named {unknown[0]!r} (inputs: {listing})"
                )
            missing = [p.name for p in self.params if p.required and p.name not in provided]
            if missing:
                raise ScriptError(f"task {self.name} needs a value for {', '.join(missing)}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "function": self.function,
            "line": self.line,
            "description": self.description,
            "params": [param.to_dict() for param in self.params],
            "accepts_any": self.accepts_any,
            "is_async": self.is_async,
            "retries": self.retries,
            "timeout": self.timeout,
        }


@dataclass(frozen=True, slots=True)
class ScriptInfo:
    """What a script contains."""

    description: str | None
    tasks: tuple[TaskInfo, ...]

    def task(self, name: str | None = None, *, source: str = "the script") -> TaskInfo:
        """The task called ``name``, or the only one (see :func:`choose`)."""
        if name is not None:
            found = next((task for task in self.tasks if task.name == name), None)
            if found is None:
                known = ", ".join(task.name for task in self.tasks) or "none"
                raise ScriptError(f"{source} has no task named {name!r} (tasks: {known})")
            return found
        if not self.tasks:
            raise ScriptError(f"{source} defines no task: decorate a function with @nauto.task")
        if len(self.tasks) > 1:
            names = ", ".join(task.name for task in self.tasks)
            raise ScriptError(f"{source} defines several tasks ({names}); choose one")
        return self.tasks[0]

    def to_dict(self) -> dict[str, Any]:
        return {"description": self.description, "tasks": [t.to_dict() for t in self.tasks]}


def analyze(source: str, *, filename: str = "<script>") -> ScriptInfo:
    """Find the tasks of a script. Raises :class:`~nauto.core.errors.ParseError` (with line and
    column) for syntax errors and invalid task definitions."""
    if len(source.encode("utf-8", errors="replace")) > MAX_SOURCE_BYTES:
        raise ParseError(f"the script is larger than {MAX_SOURCE_BYTES} bytes", source=filename)
    try:
        tree = ast.parse(source, filename=filename, mode="exec")
    except SyntaxError as exc:
        raise ParseError(
            exc.msg or "invalid syntax", source=filename, line=exc.lineno, column=exc.offset
        ) from None
    except (RecursionError, MemoryError, ValueError) as exc:
        raise ParseError(
            f"the script cannot be parsed: {type(exc).__name__}", source=filename
        ) from None
    modules, functions = _aliases(tree)
    tasks: list[TaskInfo] = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        decorator = next((d for d in node.decorator_list if _is_task(d, modules, functions)), None)
        if decorator is not None:
            tasks.append(_task(node, decorator, source, filename))
    seen: set[str] = set()
    for task in tasks:
        if task.name in seen:
            raise ParseError(f"two tasks are named {task.name!r}", source=filename, line=task.line)
        seen.add(task.name)
    return ScriptInfo(description=ast.get_docstring(tree), tasks=tuple(tasks))


def _aliases(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Names bound to the ``nauto`` module, and names bound to ``nauto.task``."""
    modules: set[str] = set()
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "nauto":
                    modules.add(alias.asname or "nauto")
        elif (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module
            and (node.module == "nauto" or node.module.startswith("nauto."))
        ):
            functions.update(alias.asname or "task" for alias in node.names if alias.name == "task")
    return modules, functions


def _is_task(decorator: ast.expr, modules: set[str], functions: set[str]) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Name):
        return target.id in functions
    return (
        isinstance(target, ast.Attribute)
        and target.attr == "task"
        and isinstance(target.value, ast.Name)
        and target.value.id in modules
    )


def _error(message: str, node: ast.AST, filename: str) -> ParseError:
    return ParseError(
        message,
        source=filename,
        line=getattr(node, "lineno", None),
        column=(getattr(node, "col_offset", -1) + 1) or None,
    )


def _options(decorator: ast.expr, filename: str) -> dict[str, Any]:
    if not isinstance(decorator, ast.Call):
        return {}
    if decorator.args:
        raise _error("task options are passed by name: @nauto.task(retries=2)", decorator, filename)
    options: dict[str, Any] = {}
    for keyword in decorator.keywords:
        if keyword.arg not in _OPTIONS:
            listing = ", ".join(_OPTIONS)
            raise _error(
                f"unknown task option {keyword.arg!r} (options: {listing})", keyword, filename
            )
        try:
            value = ast.literal_eval(keyword.value)
        except ValueError:
            raise _error(
                f"task option {keyword.arg!r} must be a literal value", keyword, filename
            ) from None
        expected = _OPTIONS[keyword.arg]
        if not isinstance(value, expected) or isinstance(value, bool):
            raise _error(f"task option {keyword.arg!r} has the wrong type", keyword, filename)
        options[keyword.arg] = value
    return options


def _segment(source: str, node: ast.AST | None) -> str | None:
    if node is None:
        return None
    return ast.get_source_segment(source, node) or ast.unparse(node)


def _task(
    node: ast.FunctionDef | ast.AsyncFunctionDef, decorator: ast.expr, source: str, filename: str
) -> TaskInfo:
    options = _options(decorator, filename)
    name = options.get("name", node.name)
    if not TASK_NAME.fullmatch(name):
        raise _error(f"invalid task name {name!r}", decorator, filename)
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    if not positional:
        raise _error(
            f"task {name}: the first parameter receives the page, e.g. def {node.name}(page, ...)",
            node,
            filename,
        )
    if args.vararg is not None:
        raise _error(
            f"task {name}: inputs are passed by name, so *args is not allowed", node, filename
        )
    if len(args.posonlyargs) > 1:
        raise _error(f"task {name}: inputs cannot be positional-only", node, filename)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    defaults += list(args.defaults)
    params = [
        ParamInfo(arg.arg, _segment(source, arg.annotation), _segment(source, default))
        for arg, default in zip(positional[1:], defaults[1:], strict=True)
    ]
    params += [
        ParamInfo(arg.arg, _segment(source, arg.annotation), _segment(source, default))
        for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
    ]
    doc = ast.get_docstring(node) or ""
    timeout = options.get("timeout")
    return TaskInfo(
        name=name,
        function=node.name,
        line=node.lineno,
        description=doc.split("\n\n", 1)[0].strip() or None,
        params=tuple(params),
        accepts_any=args.kwarg is not None,
        is_async=isinstance(node, ast.AsyncFunctionDef),
        retries=options.get("retries", 0),
        timeout=float(timeout) if timeout is not None else None,
    )
