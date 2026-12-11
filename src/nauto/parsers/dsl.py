"""The nauto scripting language: Python syntax, compiled to the IR without executing it.

A script is Python. It is evaluated *at compile time* by this module, and every action
call (``goto``, ``click``, ``fill`` ...) appends a step to the workflow being built. See
``docs/SCRIPTING.md`` for the full language guide. Example::

    \"\"\"Sign up every user of a list.\"\"\"
    BASE = "http://127.0.0.1:8000"
    USERS = ["ada", "alan", "grace"]

    def sign_up(user, country="Japan"):
        goto(f"{BASE}/form.html")
        fill("#name", user.title())
        select("#country", text=country)
        check("#agree")
        click("#submit")
        assert_text("#result", f"Welcome, {user.title()}!")

    for user in USERS:
        if user != "alan":
            sign_up(user)
        else:
            sign_up(user, country="United Kingdom")

Security model
--------------
The source is parsed with :func:`ast.parse`, which only builds a syntax tree. This module
*interprets* that tree; nothing is ever handed to ``eval``, ``exec`` or ``compile``, no
Python object from the script is ever called, and names resolve only against symbol
tables this compiler owns. Built-in functions and the string/list/dict methods are
implemented explicitly here (there is no dynamic attribute lookup), so constructs such as
``().__class__.__subclasses__()`` have no meaning. Imports, classes, ``try``, ``global``,
lambdas, the walrus operator and similar are rejected with a hint.

Every statement and expression costs one unit of a global budget, loops share an
iteration budget, function calls have a depth limit, and strings, collections and numbers
have size limits, so hostile input cannot make compilation run away.

Runtime values
--------------
Everything here happens before the browser starts: ``if``, loops and functions shape the
*list of steps*. Decisions about the live page use step options instead (``optional``,
``retries``, the ``wait_*`` actions). ``${name}`` placeholders inside strings are runtime
templates left for the executor; ``var("name")`` produces one.
"""

from __future__ import annotations

import ast
import math
import re
import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, NoReturn, TypeGuard

from nauto.errors import ParseError
from nauto.ir import ACTIONS, ALIASES, Step, Workflow
from nauto.parsers.common import (
    Limits,
    Location,
    bind_positional,
    build_step,
    build_workflow,
    resolve_action,
    suggest,
)

__all__ = ["BUILTIN_NAMES", "METHOD_NAMES", "parse_dsl"]


# ---------------------------------------------------------------- values
class _Function:
    """A function defined with ``def`` (expanded inline when called)."""

    __slots__ = ("defaults", "kw_defaults", "local_names", "name", "node", "scope")

    def __init__(
        self,
        node: ast.FunctionDef,
        scope: _Scope,
        defaults: dict[str, Value],
        kw_defaults: dict[str, Value],
    ) -> None:
        self.name = node.name
        self.node = node
        self.scope = scope
        self.defaults = defaults
        self.kw_defaults = kw_defaults
        self.local_names = _assigned_names(node.body)

    def __repr__(self) -> str:
        return f"<function {self.name}>"


class _Builtin:
    __slots__ = ("impl", "name")

    def __init__(self, name: str, impl: _BuiltinImpl) -> None:
        self.name = name
        self.impl = impl

    def __repr__(self) -> str:
        return f"<built-in function {self.name}>"


Value = (
    str
    | int
    | float
    | bool
    | None
    | list["Value"]
    | tuple["Value", ...]
    | dict[str, "Value"]
    | _Function
    | _Builtin
)
_BuiltinImpl = Callable[["_Compiler", ast.AST, list[Value], dict[str, Value]], Value]

_RESERVED: Final = frozenset({"workflow", *ACTIONS, *ALIASES})
_MAX_NESTING: Final = 60
_MAX_NUMBER: Final = 10**15
_MAX_COLLECTION: Final = 10_000
_SAFE_FORMAT_SPEC: Final = re.compile(
    r"(?:.?[<>=^])?[+\- ]?z?#?0?(?:\d{1,4})?[,_]?(?:\.\d{1,3})?[bcdeEfFgGnosxX%]?"
)

_HINTS: Final[Mapping[type[ast.AST], str]] = {
    ast.Import: "imports are not allowed",
    ast.ImportFrom: "imports are not allowed",
    ast.ClassDef: "class definitions are not allowed; use functions and dicts",
    ast.AsyncFunctionDef: "async functions are not allowed",
    ast.AsyncFor: "async loops are not allowed",
    ast.AsyncWith: "async with is not allowed",
    ast.Try: (
        "try/except is not supported: the script runs before the browser does. "
        "Mark steps that may fail with optional=True or retries=N"
    ),
    ast.Raise: "'raise' is not allowed; use assert for compile-time checks",
    ast.Global: "'global' is not allowed",
    ast.Nonlocal: "'nonlocal' is not allowed",
    ast.Delete: "'del' is not allowed",
    ast.Lambda: "lambdas are not allowed; define a function with def",
    ast.NamedExpr: "the walrus operator is not allowed",
    ast.SetComp: "sets are not supported; use a list",
    ast.Set: "sets are not supported; use a list",
    ast.Await: "'await' is not allowed",
    ast.Yield: "'yield' is not allowed",
    ast.YieldFrom: "'yield' is not allowed",
    ast.Match: "match statements are not supported; use if/elif/else",
    ast.Starred: "starred expressions are only allowed in calls and assignments",
}


class _Break(Exception):  # noqa: N818 - control-flow signal, not an error
    pass


class _Continue(Exception):  # noqa: N818 - control-flow signal, not an error
    pass


class _Return(Exception):  # noqa: N818 - control-flow signal, not an error
    def __init__(self, value: Value) -> None:
        self.value = value


@dataclass
class _Scope:
    """A Python-style scope: module or function locals, chained to the enclosing scope."""

    values: dict[str, Value] = field(default_factory=dict)
    parent: _Scope | None = None
    local_names: frozenset[str] = frozenset()
    """Names a function assigns anywhere in its body: local throughout, as in Python."""

    def lookup(self, name: str) -> tuple[bool, Value]:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.values:
                return True, scope.values[name]
            if name in scope.local_names:
                raise _UnboundLocalError(name)
            scope = scope.parent
        return False, None


class _UnboundLocalError(Exception):
    def __init__(self, name: str) -> None:
        self.name = name


def _assigned_names(body: Sequence[ast.stmt]) -> frozenset[str]:
    """Names bound by a function body (not by nested functions or comprehensions)."""
    names: set[str] = set()

    def targets(node: ast.AST) -> None:
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Tuple | ast.List):
            for element in node.elts:
                targets(element)
        elif isinstance(node, ast.Starred):
            targets(node.value)

    def visit(statements: Sequence[ast.stmt]) -> None:
        for stmt in statements:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    targets(target)
            elif isinstance(stmt, ast.AugAssign | ast.AnnAssign | ast.For):
                targets(stmt.target)
            elif isinstance(stmt, ast.FunctionDef):
                names.add(stmt.name)
                continue  # its body is its own scope
            for field_name in ("body", "orelse"):
                visit(getattr(stmt, field_name, None) or [])

    visit(body)
    return frozenset(names)


@dataclass
class _Builder:
    """The workflow currently receiving steps."""

    name: str
    env: str | None = None
    description: str | None = None
    variables: dict[str, Value] | None = None
    steps: list[Step] = field(default_factory=list)
    explicit: bool = False
    node: ast.AST | None = None


# ---------------------------------------------------------------- compiler
class _Compiler:
    def __init__(self, *, source: str, default_name: str, limits: Limits) -> None:
        self.source = source
        self.default_name = default_name
        self.limits = limits
        self.operations = 0
        self.iterations = 0
        self.call_depth = 0
        self.loop_depth = 0
        self.function_depth = 0
        self.total_steps = 0
        self.multi = False
        self.current: _Builder | None = None
        self.workflows: list[Workflow] = []
        self.builtins = _Scope({name: _Builtin(name, impl) for name, impl in _BUILTINS.items()})

    # ------------------------------------------------------------ errors and budget
    def error(self, node: ast.AST | None, message: str) -> ParseError:
        line = getattr(node, "lineno", None)
        column = getattr(node, "col_offset", None)
        return ParseError(
            message,
            source=self.source,
            line=line,
            column=column + 1 if column is not None else None,
        )

    def fail(self, node: ast.AST | None, message: str) -> NoReturn:
        raise self.error(node, message)

    def unsupported_error(self, node: ast.AST) -> ParseError:
        hint = _HINTS.get(type(node))
        return self.error(node, hint or f"unsupported syntax: {type(node).__name__}")

    def unsupported(self, node: ast.AST) -> NoReturn:
        raise self.unsupported_error(node)

    def tick(self, node: ast.AST) -> None:
        self.operations += 1
        if self.operations > self.limits.max_operations:
            self.fail(
                node,
                f"the script does too much work (over {self.limits.max_operations} operations)",
            )

    def loop_tick(self, node: ast.AST) -> None:
        self.iterations += 1
        if self.iterations > self.limits.max_loop_iterations:
            self.fail(node, f"loops run more than {self.limits.max_loop_iterations} iterations")

    def checked(self, value: Value, node: ast.AST) -> Value:
        """Enforce size limits on a newly produced value."""
        if isinstance(value, str):
            if len(value) > self.limits.max_string_length:
                self.fail(node, f"string longer than {self.limits.max_string_length} characters")
        elif isinstance(value, list | tuple | dict):
            if len(value) > _MAX_COLLECTION:
                self.fail(node, f"collection larger than {_MAX_COLLECTION} items")
        elif isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            self.fail(node, "number is not finite")
        elif _is_number(value) and abs(value) > _MAX_NUMBER:
            self.fail(node, "number is too large")
        return value

    # ------------------------------------------------------------ entry point
    def compile(self, text: str) -> list[Workflow]:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # e.g. invalid escape sequences in XPaths
                tree = ast.parse(text, filename=self.source, mode="exec")
        except SyntaxError as exc:
            raise ParseError(
                f"syntax error: {exc.msg}", source=self.source, line=exc.lineno, column=exc.offset
            ) from None
        except (RecursionError, MemoryError, ValueError) as exc:
            raise ParseError(f"cannot parse script: {exc}", source=self.source) from None

        body = list(tree.body)
        description = ast.get_docstring(tree, clean=True)
        if description is not None:
            body = body[1:]
        self.multi = any(_workflow_block(node) is not None for node in ast.walk(tree))
        if not self.multi:
            self.current = _Builder(name=self.default_name, description=description, node=tree)

        module = _Scope(parent=self.builtins)
        try:
            self.exec_block(body, module)
        except RecursionError:
            raise ParseError("script is nested too deeply", source=self.source) from None

        if not self.multi:
            if self.current is None:  # pragma: no cover - set above for single-workflow scripts
                self.fail(tree, "internal error: no workflow")
            self.workflows.append(self.finish(self.current))
        elif not self.workflows:
            self.fail(tree, "no workflow defined")
        elif description:  # the module docstring describes every workflow without its own
            self.workflows = [
                wf if wf.description else wf.model_copy(update={"description": description})
                for wf in self.workflows
            ]
        return self.workflows

    def finish(self, builder: _Builder) -> Workflow:
        if not builder.steps:
            self.fail(builder.node, f"workflow '{builder.name}' has no steps")
        return build_workflow(
            name=builder.name,
            env=builder.env,
            description=builder.description,
            variables=builder.variables,
            steps=builder.steps,
            where=Location(self.source, line=getattr(builder.node, "lineno", None)),
        )

    # ------------------------------------------------------------ statements
    def exec_block(self, body: Sequence[ast.stmt], scope: _Scope) -> None:
        for stmt in body:
            self.tick(stmt)
            self.exec_statement(stmt, scope)

    def exec_statement(self, stmt: ast.stmt, scope: _Scope) -> None:
        if isinstance(stmt, ast.Expr):
            value = stmt.value
            if isinstance(value, ast.Call):
                self.call(value, scope, statement=True)
            elif isinstance(value, ast.Constant) and isinstance(value.value, str):
                pass  # docstrings and stray strings act as comments
            elif type(value) in _HINTS:
                self.unsupported(value)
            else:
                self.fail(stmt, "this expression has no effect; call an action or assign it")
        elif isinstance(stmt, ast.Assign):
            result = self.eval(stmt.value, scope)
            for target in stmt.targets:
                self.bind(target, result, scope)
        elif isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                self.bind(stmt.target, self.eval(stmt.value, scope), scope)
        elif isinstance(stmt, ast.AugAssign):
            self.aug_assign(stmt, scope)
        elif isinstance(stmt, ast.If):
            branch = stmt.body if self.truthy(self.eval(stmt.test, scope)) else stmt.orelse
            self.exec_block(branch, scope)
        elif isinstance(stmt, ast.For):
            self.exec_for(stmt, scope)
        elif isinstance(stmt, ast.While):
            self.exec_while(stmt, scope)
        elif isinstance(stmt, ast.Break | ast.Continue):
            if self.loop_depth == 0:
                self.fail(
                    stmt,
                    f"'{'break' if isinstance(stmt, ast.Break) else 'continue'}' outside a loop",
                )
            raise _Break if isinstance(stmt, ast.Break) else _Continue
        elif isinstance(stmt, ast.FunctionDef):
            self.define(stmt, scope)
        elif isinstance(stmt, ast.Return):
            if self.function_depth == 0:
                self.fail(stmt, "'return' outside a function")
            raise _Return(self.eval(stmt.value, scope) if stmt.value is not None else None)
        elif isinstance(stmt, ast.Pass):
            return
        elif isinstance(stmt, ast.With):
            self.exec_with(stmt, scope)
        elif isinstance(stmt, ast.Assert):
            if not self.truthy(self.eval(stmt.test, scope)):
                detail = self.eval(stmt.msg, scope) if stmt.msg is not None else None
                suffix = f": {self.to_str(detail)}" if detail is not None else ""
                self.fail(stmt, f"assertion failed{suffix}")
        else:
            self.unsupported(stmt)

    def exec_for(self, stmt: ast.For, scope: _Scope) -> None:
        items = self.iterate(self.eval(stmt.iter, scope), stmt.iter)
        broke = False
        self.loop_depth += 1
        try:
            for item in items:
                self.loop_tick(stmt)
                self.bind(stmt.target, item, scope)
                try:
                    self.exec_block(stmt.body, scope)
                except _Continue:
                    continue
                except _Break:
                    broke = True
                    break
        finally:
            self.loop_depth -= 1
        if not broke:
            self.exec_block(stmt.orelse, scope)

    def exec_while(self, stmt: ast.While, scope: _Scope) -> None:
        broke = False
        self.loop_depth += 1
        try:
            while self.truthy(self.eval(stmt.test, scope)):
                self.loop_tick(stmt)
                try:
                    self.exec_block(stmt.body, scope)
                except _Continue:
                    continue
                except _Break:
                    broke = True
                    break
        finally:
            self.loop_depth -= 1
        if not broke:
            self.exec_block(stmt.orelse, scope)

    def exec_with(self, stmt: ast.With, scope: _Scope) -> None:
        call = _workflow_block(stmt)
        if call is None:
            self.fail(stmt, "only 'with workflow(\"name\"):' blocks are allowed")
        if self.current is not None:
            self.fail(stmt, "'with workflow(...)' blocks cannot be nested")
        args, kwargs = self.arguments(call, scope)
        builder = self.header(call, args, kwargs, _Builder(name="", node=stmt))
        if any(existing.name == builder.name for existing in self.workflows):
            self.fail(stmt, f"workflow '{builder.name}' is defined twice")
        self.current = builder
        try:
            self.exec_block(stmt.body, scope)
        finally:
            self.current = None
        self.workflows.append(self.finish(builder))

    def define(self, stmt: ast.FunctionDef, scope: _Scope) -> None:
        if stmt.decorator_list:
            self.fail(stmt, "decorators are not supported")
        arguments = stmt.args
        if arguments.vararg is not None or arguments.kwarg is not None:
            self.fail(stmt, "*args and **kwargs parameters are not supported")
        if getattr(stmt, "type_params", None):
            self.fail(stmt, "type parameters are not supported")
        self.check_name(stmt, stmt.name)
        positional = [*arguments.posonlyargs, *arguments.args]
        for argument in [*positional, *arguments.kwonlyargs]:
            self.check_name(argument, argument.arg)
        defaults = {
            argument.arg: self.eval(default, scope)
            for argument, default in zip(
                positional[len(positional) - len(arguments.defaults) :],
                arguments.defaults,
                strict=True,
            )
        }
        kw_defaults = {
            argument.arg: self.eval(default, scope)
            for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
            if default is not None
        }
        scope.values[stmt.name] = _Function(stmt, scope, defaults, kw_defaults)

    def aug_assign(self, stmt: ast.AugAssign, scope: _Scope) -> None:
        target = stmt.target
        if isinstance(target, ast.Name):
            found, current = self.lookup(target, target.id, scope)
            if not found:
                self.fail(stmt, f"name '{target.id}' is not defined")
        elif isinstance(target, ast.Subscript):
            current = self.eval(target, scope)
        else:
            self.unsupported(target)
        self.bind(target, self.binop(stmt.op, current, self.eval(stmt.value, scope), stmt), scope)

    def lookup(self, node: ast.AST, name: str, scope: _Scope) -> tuple[bool, Value]:
        try:
            return scope.lookup(name)
        except _UnboundLocalError:
            self.fail(
                node,
                f"local variable '{name}' is used before it is assigned (a name assigned "
                "inside a function is local to the whole function; there is no 'global')",
            )

    def check_name(self, node: ast.AST, name: str) -> None:
        if name in _RESERVED:
            self.fail(node, f"'{name}' is a built-in action and cannot be redefined")
        if name.startswith("__"):
            self.fail(node, f"names starting with '__' are not allowed: '{name}'")

    def bind(self, target: ast.expr, value: Value, scope: _Scope) -> None:
        if isinstance(target, ast.Name):
            self.check_name(target, target.id)
            scope.values[target.id] = value
        elif isinstance(target, ast.Tuple | ast.List):
            items = self.iterate(value, target)
            starred = [
                i for i, element in enumerate(target.elts) if isinstance(element, ast.Starred)
            ]
            if len(starred) > 1:
                self.fail(target, "only one starred target is allowed")
            if starred:
                before, after = starred[0], len(target.elts) - starred[0] - 1
                if len(items) < before + after:
                    self.fail(target, f"not enough values to unpack (got {len(items)})")
                rest = items[before : len(items) - after]
                values = [*items[:before], list(rest), *items[len(items) - after :]]
            else:
                if len(items) != len(target.elts):
                    self.fail(
                        target, f"cannot unpack {len(items)} values into {len(target.elts)} names"
                    )
                values = list(items)
            for element, item in zip(target.elts, values, strict=True):
                inner = element.value if isinstance(element, ast.Starred) else element
                self.bind(inner, item, scope)
        elif isinstance(target, ast.Subscript):
            container = self.eval(target.value, scope)
            if isinstance(target.slice, ast.Slice):
                self.fail(target, "slice assignment is not supported")
            key = self.eval(target.slice, scope)
            if isinstance(container, list):
                if not isinstance(key, int) or isinstance(key, bool):
                    self.fail(target, "list indices must be integers")
                try:
                    container[key] = value
                except IndexError:
                    self.fail(target, "list index out of range")
            elif isinstance(container, dict):
                if not isinstance(key, str):
                    self.fail(target, "dict keys must be strings")
                container[key] = value
                self.checked(container, target)
            else:
                self.fail(target, f"'{_type_name(container)}' does not support item assignment")
        else:
            self.unsupported(target)

    # ------------------------------------------------------------ calls
    def arguments(self, call: ast.Call, scope: _Scope) -> tuple[list[Value], dict[str, Value]]:
        args: list[Value] = []
        for argument in call.args:
            if isinstance(argument, ast.Starred):
                args.extend(self.iterate(self.eval(argument.value, scope), argument))
            else:
                args.append(self.eval(argument, scope))
        kwargs: dict[str, Value] = {}
        for keyword in call.keywords:
            if keyword.arg is None:
                mapping = self.eval(keyword.value, scope)
                if not isinstance(mapping, dict):
                    self.fail(keyword, "'**' needs a dict")
                pairs: Iterable[tuple[str, Value]] = mapping.items()
            else:
                pairs = [(keyword.arg, self.eval(keyword.value, scope))]
            for name, value in pairs:
                if name in kwargs:
                    self.fail(keyword, f"got multiple values for argument '{name}'")
                kwargs[name] = value
        return args, kwargs

    def call(self, node: ast.Call, scope: _Scope, *, statement: bool = False) -> Value:
        func = node.func
        if isinstance(func, ast.Attribute):
            receiver = self.eval(func.value, scope)
            args, kwargs = self.arguments(node, scope)
            return self.call_method(node, receiver, func.attr, args, kwargs)
        if not isinstance(func, ast.Name):
            callee = self.eval(func, scope)
            args, kwargs = self.arguments(node, scope)
            return self.invoke(node, callee, args, kwargs)
        name = func.id
        if name == "workflow":
            self.workflow_header(node, scope, statement=statement)
            return None
        if name in ACTIONS or name in ALIASES:
            if not statement:
                self.fail(
                    node,
                    f"{name}() runs in the browser and returns no value; call it as a statement",
                )
            self.emit(node, name, scope)
            return None
        found, target = self.lookup(node, name, scope)
        if not found:
            hint = suggest(name, [*ACTIONS, *ALIASES, *_BUILTINS])
            self.fail(node, f"name '{name}' is not defined{hint}")
        args, kwargs = self.arguments(node, scope)
        return self.invoke(node, target, args, kwargs)

    def invoke(
        self, node: ast.AST, callee: Value, args: list[Value], kwargs: dict[str, Value]
    ) -> Value:
        if isinstance(callee, _Function):
            return self.call_function(node, callee, args, kwargs)
        if isinstance(callee, _Builtin):
            return self.checked(callee.impl(self, node, args, kwargs), node)
        raise self.error(node, f"'{_type_name(callee)}' object is not callable")

    def call_function(
        self, node: ast.AST, function: _Function, args: list[Value], kwargs: dict[str, Value]
    ) -> Value:
        arguments = function.node.args
        posonly = [a.arg for a in arguments.posonlyargs]
        positional = [*posonly, *(a.arg for a in arguments.args)]
        keyword_only = [a.arg for a in arguments.kwonlyargs]
        if len(args) > len(positional):
            self.fail(
                node,
                f"{function.name}() takes {len(positional)} positional argument(s) "
                f"but {len(args)} were given",
            )
        bound: dict[str, Value] = dict(zip(positional, args, strict=False))
        for name, value in kwargs.items():
            if name in posonly:
                self.fail(
                    node, f"{function.name}() got positional-only argument '{name}' by keyword"
                )
            if name not in positional and name not in keyword_only:
                self.fail(node, f"{function.name}() got an unexpected argument '{name}'")
            if name in bound:
                self.fail(node, f"{function.name}() got multiple values for '{name}'")
            bound[name] = value
        for name in positional:
            if name not in bound:
                if name not in function.defaults:
                    self.fail(node, f"{function.name}() is missing argument '{name}'")
                bound[name] = function.defaults[name]
        for name in keyword_only:
            if name not in bound:
                if name not in function.kw_defaults:
                    self.fail(node, f"{function.name}() is missing keyword argument '{name}'")
                bound[name] = function.kw_defaults[name]
        if self.call_depth >= self.limits.max_call_depth:
            self.fail(
                node, f"function calls are nested more than {self.limits.max_call_depth} deep"
            )
        local = _Scope(dict(bound), parent=function.scope, local_names=function.local_names)
        saved_loop_depth = self.loop_depth
        self.call_depth += 1
        self.function_depth += 1
        self.loop_depth = 0
        try:
            self.exec_block(function.node.body, local)
        except _Return as result:
            return result.value
        finally:
            self.call_depth -= 1
            self.function_depth -= 1
            self.loop_depth = saved_loop_depth
        return None

    def workflow_header(self, node: ast.Call, scope: _Scope, *, statement: bool) -> None:
        if not statement or self.function_depth:
            self.fail(node, "workflow(...) must be a top-level statement")
        if self.multi:
            self.fail(node, "use either workflow(...) or 'with workflow(...)' blocks, not both")
        builder = self.current
        if builder is None:  # pragma: no cover - single-workflow scripts always have one
            self.fail(node, "internal error: no workflow")
        if builder.explicit:
            self.fail(node, "workflow(...) is called twice")
        if builder.steps:
            self.fail(node, "workflow(...) must come before the first step")
        args, kwargs = self.arguments(node, scope)
        description = builder.description
        self.header(node, args, kwargs, builder)
        if builder.description is None:
            builder.description = description
        builder.node = node

    def header(
        self, node: ast.AST, args: list[Value], kwargs: dict[str, Value], builder: _Builder
    ) -> _Builder:
        if len(args) > 1:
            self.fail(node, "workflow() takes one positional argument (the name)")
        unknown = sorted(set(kwargs) - {"name", "env", "description", "variables"})
        if unknown:
            self.fail(node, f"workflow() got an unknown argument '{unknown[0]}'")
        if args and "name" in kwargs:
            self.fail(node, "workflow() got the name twice")
        name = args[0] if args else kwargs.get("name")
        if not isinstance(name, str) or not name:
            self.fail(node, "workflow() needs a name string")
        env, description, variables = (
            kwargs.get("env"),
            kwargs.get("description"),
            kwargs.get("variables"),
        )
        if env is not None and not isinstance(env, str):
            self.fail(node, "env must be a string")
        if description is not None and not isinstance(description, str):
            self.fail(node, "description must be a string")
        if variables is not None and not isinstance(variables, dict):
            self.fail(node, "variables must be a dict")
        builder.name = name
        builder.env = env
        builder.description = description
        builder.variables = variables
        builder.explicit = True
        return builder

    def emit(self, node: ast.Call, name: str, scope: _Scope) -> None:
        if self.current is None:
            self.fail(
                node, "in a script with 'with workflow(...)' blocks, steps must be inside one"
            )
        where = Location(self.source, line=node.lineno, column=node.col_offset + 1)
        args, kwargs = self.arguments(node, scope)
        if name == "print":
            separator = kwargs.pop("sep", " ")
            if not isinstance(separator, str):
                self.fail(node, "print() sep must be a string")
            args = [separator.join(self.to_str(arg) for arg in args)]
        step_type, _ = resolve_action(name, where)
        fields = bind_positional(step_type, args, action=name, where=where)
        for key, value in kwargs.items():
            if key in fields:
                self.fail(node, f"{name}() got multiple values for '{key}'")
            fields[key] = value
        self.total_steps += 1
        if self.total_steps > self.limits.max_steps:
            self.fail(node, f"script produces more than {self.limits.max_steps} steps")
        self.current.steps.append(build_step(name, fields, where))

    def call_method(
        self,
        node: ast.AST,
        receiver: Value,
        name: str,
        args: list[Value],
        kwargs: dict[str, Value],
    ) -> Value:
        if name.startswith("_"):
            self.fail(node, f"'{name}' is not available in scripts")
        if isinstance(receiver, str):
            table: Mapping[str, _MethodImpl] = _STR_METHODS
        elif isinstance(receiver, list):
            table = _LIST_METHODS
        elif isinstance(receiver, dict):
            table = _DICT_METHODS
        else:
            self.fail(node, f"'{_type_name(receiver)}' values have no methods in scripts")
        method = table.get(name)
        if method is None:
            self.fail(
                node,
                f"'{_type_name(receiver)}' has no method '{name}' in scripts{suggest(name, table)}",
            )
        try:
            result = method(receiver, args, kwargs)
        except _MethodArgumentError as exc:
            self.fail(node, f"{_type_name(receiver)}.{name}(): {exc}")
        except (TypeError, ValueError, IndexError, KeyError, OverflowError) as exc:
            self.fail(node, f"{_type_name(receiver)}.{name}() failed: {exc}")
        if isinstance(receiver, list | dict):
            self.checked(receiver, node)
        return self.checked(result, node)

    # ------------------------------------------------------------ expressions
    def eval(self, node: ast.expr, scope: _Scope, depth: int = 0) -> Value:
        self.tick(node)
        if depth > _MAX_NESTING:
            self.fail(node, "expression is nested too deeply")
        if isinstance(node, ast.Constant):
            constant: object = node.value
            if constant is None or isinstance(constant, str | bool | int | float):
                return self.checked(constant, node)
            self.fail(node, f"unsupported literal of type {type(constant).__name__}")
        if isinstance(node, ast.Name):
            if node.id.startswith("__"):
                self.fail(node, f"names starting with '__' are not allowed: '{node.id}'")
            found, value = self.lookup(node, node.id, scope)
            if not found:
                if node.id in ACTIONS or node.id in ALIASES:
                    self.fail(node, f"'{node.id}' is an action; call it, e.g. {node.id}(...)")
                hint = suggest(node.id, list(_visible_names(scope)))
                self.fail(node, f"name '{node.id}' is not defined{hint}")
            return value
        if isinstance(node, ast.JoinedStr):
            return self.checked(
                "".join(self.fstring_part(part, scope, depth) for part in node.values), node
            )
        if isinstance(node, ast.BinOp):
            left = self.eval(node.left, scope, depth + 1)
            right = self.eval(node.right, scope, depth + 1)
            return self.binop(node.op, left, right, node)
        if isinstance(node, ast.UnaryOp):
            return self.unaryop(node, self.eval(node.operand, scope, depth + 1))
        if isinstance(node, ast.BoolOp):
            result: Value = None
            for operand in node.values:
                result = self.eval(operand, scope, depth + 1)
                if isinstance(node.op, ast.And) != self.truthy(result):
                    return result
            return result
        if isinstance(node, ast.Compare):
            return self.compare(node, scope, depth)
        if isinstance(node, ast.IfExp):
            branch = (
                node.body if self.truthy(self.eval(node.test, scope, depth + 1)) else node.orelse
            )
            return self.eval(branch, scope, depth + 1)
        if isinstance(node, ast.List | ast.Tuple):
            items: list[Value] = []
            for element in node.elts:
                if isinstance(element, ast.Starred):
                    items.extend(self.iterate(self.eval(element.value, scope, depth + 1), element))
                else:
                    items.append(self.eval(element, scope, depth + 1))
                self.checked(items, node)
            return items if isinstance(node, ast.List) else tuple(items)
        if isinstance(node, ast.Dict):
            mapping: dict[str, Value] = {}
            for key_node, value_node in zip(node.keys, node.values, strict=True):
                if key_node is None:
                    unpacked = self.eval(value_node, scope, depth + 1)
                    if not isinstance(unpacked, dict):
                        self.fail(value_node, "'**' needs a dict")
                    mapping.update(unpacked)
                else:
                    key = self.eval(key_node, scope, depth + 1)
                    if not isinstance(key, str):
                        self.fail(key_node, "dict keys must be strings")
                    mapping[key] = self.eval(value_node, scope, depth + 1)
                self.checked(mapping, node)
            return mapping
        if isinstance(node, ast.Subscript):
            return self.subscript(node, scope, depth)
        if isinstance(node, ast.Call):
            return self.call(node, scope)
        if isinstance(node, ast.ListComp | ast.GeneratorExp):
            return self.comprehension(
                node, scope, lambda inner: self.eval(node.elt, inner, depth + 1)
            )
        if isinstance(node, ast.DictComp):
            pairs = self.comprehension(
                node,
                scope,
                lambda inner: (
                    self.eval(node.key, inner, depth + 1),
                    self.eval(node.value, inner, depth + 1),
                ),
            )
            result_dict: dict[str, Value] = {}
            for pair in pairs:
                if not isinstance(pair, tuple):  # pragma: no cover - produced above
                    self.fail(node, "internal error in dict comprehension")
                key, value = pair
                if not isinstance(key, str):
                    self.fail(node, "dict keys must be strings")
                result_dict[key] = value
            return self.checked(result_dict, node)
        if isinstance(node, ast.Attribute):
            self.fail(
                node,
                "attribute access is not allowed; only methods of strings, lists and dicts "
                "can be called (e.g. name.upper())",
            )
        raise self.unsupported_error(node)

    def fstring_part(self, part: ast.expr, scope: _Scope, depth: int) -> str:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            return part.value
        if not isinstance(part, ast.FormattedValue):  # pragma: no cover - ast guarantees this
            self.unsupported(part)
        value = self.eval(part.value, scope, depth + 1)
        if isinstance(value, _Function | _Builtin):
            self.fail(part, "functions cannot be formatted")
        if part.conversion == ord("r"):
            value = self.to_repr(value)
        elif part.conversion in (ord("s"), ord("a")):
            value = self.to_str(value)
        spec = ""
        if part.format_spec is not None:
            spec = self.to_str(self.eval(part.format_spec, scope, depth + 1))
            if not _SAFE_FORMAT_SPEC.fullmatch(spec):
                self.fail(part, f"unsupported format spec '{spec}'")
        if isinstance(value, list | tuple | dict):
            if spec:
                self.fail(part, "format specs apply to strings and numbers only")
            return self.to_str(value)
        try:
            return format(value, spec)
        except (TypeError, ValueError) as exc:
            self.fail(part, f"cannot format value: {exc}")

    def unaryop(self, node: ast.UnaryOp, operand: Value) -> Value:
        if isinstance(node.op, ast.Not):
            return not self.truthy(operand)
        if not _is_number(operand):
            self.fail(node, "unary +, - and ~ need a number")
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(operand, int):
            return ~operand
        raise self.error(node, "~ needs an integer")

    def binop(self, op: ast.operator, left: Value, right: Value, node: ast.AST) -> Value:
        if _is_number(left) and _is_number(right):
            try:
                if isinstance(op, ast.Add):
                    result: int | float = left + right
                elif isinstance(op, ast.Sub):
                    result = left - right
                elif isinstance(op, ast.Mult):
                    result = left * right
                elif isinstance(op, ast.Div):
                    result = left / right
                elif isinstance(op, ast.FloorDiv):
                    result = left // right
                elif isinstance(op, ast.Mod):
                    result = left % right
                elif isinstance(op, ast.Pow):
                    if abs(right) > 64 or (
                        abs(left) > 1 and right > 0 and right * math.log10(abs(left)) > 15
                    ):
                        self.fail(node, "number is too large")
                    result = left**right
                    if isinstance(result, complex):
                        self.fail(node, "complex numbers are not supported")
                else:
                    self.fail(node, "unsupported operator for numbers")
            except ZeroDivisionError:
                self.fail(node, "division by zero")
            return self.checked(result, node)
        if isinstance(op, ast.Add):
            if isinstance(left, str) and isinstance(right, str):
                if len(left) + len(right) > self.limits.max_string_length:
                    self.fail(
                        node, f"string longer than {self.limits.max_string_length} characters"
                    )
                return left + right
            if isinstance(left, list) and isinstance(right, list):
                return self.checked(left + right, node)
            if isinstance(left, tuple) and isinstance(right, tuple):
                return self.checked(left + right, node)
        if isinstance(op, ast.Mult):
            sequence, count = (left, right) if isinstance(right, int) else (right, left)
            if (
                isinstance(count, int)
                and not isinstance(count, bool)
                and isinstance(sequence, str | list | tuple)
            ):
                size = len(sequence) * max(count, 0)
                limit = (
                    self.limits.max_string_length if isinstance(sequence, str) else _MAX_COLLECTION
                )
                if size > limit:
                    self.fail(node, "result of repetition is too large")
                return sequence * count
        if isinstance(op, ast.Mod) and isinstance(left, str):
            self.fail(node, "'%' formatting is not supported; use an f-string")
        raise self.error(
            node, f"unsupported operation between {_type_name(left)} and {_type_name(right)}"
        )

    def compare(self, node: ast.Compare, scope: _Scope, depth: int) -> Value:
        left = self.eval(node.left, scope, depth + 1)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = self.eval(comparator, scope, depth + 1)
            if not self.compare_pair(op, left, right, node):
                return False
            left = right
        return True

    def compare_pair(self, op: ast.cmpop, left: Value, right: Value, node: ast.AST) -> bool:
        try:
            if isinstance(op, ast.Eq):
                return left == right
            if isinstance(op, ast.NotEq):
                return left != right
            if isinstance(op, ast.In | ast.NotIn):
                if not isinstance(right, str | list | tuple | dict):
                    self.fail(
                        node, f"'in' needs a string, list, tuple or dict, not {_type_name(right)}"
                    )
                if isinstance(right, str) and not isinstance(left, str):
                    self.fail(node, "'in <string>' needs a string on the left")
                contained = left in right
                return contained if isinstance(op, ast.In) else not contained
            if isinstance(op, ast.Is | ast.IsNot):
                if not (
                    left is None
                    or right is None
                    or isinstance(left, bool)
                    or isinstance(right, bool)
                ):
                    self.fail(node, "'is' only compares with None, True or False; use '=='")
                same = left is right
                return same if isinstance(op, ast.Is) else not same
            if isinstance(op, ast.Lt | ast.LtE | ast.Gt | ast.GtE) and isinstance(
                left, str | int | float | list | tuple
            ):
                a: Any = left
                if isinstance(op, ast.Lt):
                    return bool(a < right)
                if isinstance(op, ast.LtE):
                    return bool(a <= right)
                if isinstance(op, ast.Gt):
                    return bool(a > right)
                return bool(a >= right)
        except TypeError:
            pass
        raise self.error(node, f"cannot compare {_type_name(left)} with {_type_name(right)}")

    def subscript(self, node: ast.Subscript, scope: _Scope, depth: int) -> Value:
        container = self.eval(node.value, scope, depth + 1)
        if isinstance(node.slice, ast.Slice):
            if not isinstance(container, str | list | tuple):
                self.fail(node, f"'{_type_name(container)}' cannot be sliced")
            bounds = []
            for part in (node.slice.lower, node.slice.upper, node.slice.step):
                value = self.eval(part, scope, depth + 1) if part is not None else None
                if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
                    self.fail(node, "slice bounds must be integers")
                bounds.append(value)
            if bounds[2] == 0:
                self.fail(node, "slice step cannot be zero")
            return container[slice(*bounds)]
        key = self.eval(node.slice, scope, depth + 1)
        try:
            if isinstance(container, dict):
                if not isinstance(key, str):
                    self.fail(node, "dict keys must be strings")
                return container[key]
            if isinstance(container, str | list | tuple):
                if not isinstance(key, int) or isinstance(key, bool):
                    self.fail(node, "indices must be integers")
                return container[key]
        except IndexError:
            self.fail(node, "index out of range")
        except KeyError:
            self.fail(node, f"key {key!r} not found")
        raise self.error(node, f"'{_type_name(container)}' is not subscriptable")

    def comprehension(
        self,
        node: ast.ListComp | ast.GeneratorExp | ast.DictComp,
        scope: _Scope,
        produce: Callable[[_Scope], Value | tuple[Value, Value]],
    ) -> list[Value]:
        inner = _Scope(parent=scope)  # like Python 3, comprehensions have their own scope
        results: list[Value] = []

        def walk(index: int) -> None:
            if index == len(node.generators):
                results.append(produce(inner))
                if len(results) > _MAX_COLLECTION:
                    self.fail(node, f"collection larger than {_MAX_COLLECTION} items")
                return
            generator = node.generators[index]
            if generator.is_async:
                self.fail(node, "async comprehensions are not allowed")
            source = self.eval(generator.iter, scope if index == 0 else inner)
            for item in self.iterate(source, generator.iter):
                self.loop_tick(node)
                self.bind(generator.target, item, inner)
                if all(self.truthy(self.eval(condition, inner)) for condition in generator.ifs):
                    walk(index + 1)

        walk(0)
        return results

    # ------------------------------------------------------------ value helpers
    def iterate(self, value: Value, node: ast.AST) -> list[Value]:
        if isinstance(value, list | tuple):
            return list(value)
        if isinstance(value, str):
            return list(value)
        if isinstance(value, dict):
            return list(value)
        raise self.error(node, f"'{_type_name(value)}' is not iterable")

    @staticmethod
    def truthy(value: Value) -> bool:
        return bool(value) if not isinstance(value, _Function | _Builtin) else True

    def to_str(self, value: Value) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, _Function | _Builtin):
            return repr(value)
        return self.to_repr(value)

    def to_repr(self, value: Value) -> str:
        if isinstance(value, list):
            return "[" + ", ".join(self.to_repr(item) for item in value) + "]"
        if isinstance(value, tuple):
            inner = ", ".join(self.to_repr(item) for item in value)
            return f"({inner},)" if len(value) == 1 else f"({inner})"
        if isinstance(value, dict):
            return "{" + ", ".join(f"{k!r}: {self.to_repr(v)}" for k, v in value.items()) + "}"
        return repr(value)


# ---------------------------------------------------------------- built-in functions
def _arity(
    node: ast.AST, name: str, args: Sequence[Value], low: int, high: int, comp: _Compiler
) -> None:
    if not low <= len(args) <= high:
        expected = f"{low}" if low == high else f"{low} to {high}"
        comp.fail(node, f"{name}() takes {expected} argument(s), got {len(args)}")


def _no_kwargs(
    node: ast.AST, name: str, kwargs: Mapping[str, Value], comp: _Compiler, *allowed: str
) -> None:
    unknown = sorted(set(kwargs) - set(allowed))
    if unknown:
        comp.fail(node, f"{name}() got an unexpected argument '{unknown[0]}'")


def _b_len(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "len", kwargs, comp)
    _arity(node, "len", args, 1, 1, comp)
    if not isinstance(args[0], str | list | tuple | dict):
        comp.fail(node, f"len() of {_type_name(args[0])} is not defined")
    return len(args[0])


def _b_str(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "str", kwargs, comp)
    _arity(node, "str", args, 0, 1, comp)
    return comp.to_str(args[0]) if args else ""


def _number(
    comp: _Compiler, node: ast.AST, name: str, args: list[Value], kwargs: dict[str, Value]
) -> Value:
    _no_kwargs(node, name, kwargs, comp)
    _arity(node, name, args, 0, 1, comp)
    if not args:
        return 0 if name == "int" else 0.0
    value = args[0]
    if isinstance(value, str) and len(value) > 64:
        comp.fail(node, f"{name}() argument is too long")
    if not isinstance(value, str | int | float | bool):
        comp.fail(node, f"{name}() cannot convert {_type_name(value)}")
    try:
        return int(value) if name == "int" else float(value)
    except (ValueError, OverflowError):
        comp.fail(node, f"{name}() cannot convert {value!r}")


def _b_int(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    return _number(comp, node, "int", args, kwargs)


def _b_float(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    return _number(comp, node, "float", args, kwargs)


def _b_bool(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "bool", kwargs, comp)
    _arity(node, "bool", args, 0, 1, comp)
    return comp.truthy(args[0]) if args else False


def _numbers(
    comp: _Compiler, node: ast.AST, name: str, values: Sequence[Value]
) -> list[int | float]:
    result: list[int | float] = []
    for value in values:
        if not _is_number(value):
            comp.fail(node, f"{name}() needs numbers, got {_type_name(value)}")
        result.append(value)
    return result


def _b_abs(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "abs", kwargs, comp)
    _arity(node, "abs", args, 1, 1, comp)
    return abs(_numbers(comp, node, "abs", args)[0])


def _b_round(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "round", kwargs, comp)
    _arity(node, "round", args, 1, 2, comp)
    number = _numbers(comp, node, "round", args[:1])[0]
    if len(args) == 2:
        digits = args[1]
        if not isinstance(digits, int) or isinstance(digits, bool) or abs(digits) > 15:
            comp.fail(node, "round() digits must be a small integer")
        return round(number, digits)
    return round(number)


def _extremum(
    comp: _Compiler, node: ast.AST, name: str, args: list[Value], kwargs: dict[str, Value]
) -> Value:
    _no_kwargs(node, name, kwargs, comp, "default")
    values = comp.iterate(args[0], node) if len(args) == 1 else list(args)
    if not values:
        if "default" in kwargs:
            return kwargs["default"]
        comp.fail(node, f"{name}() of an empty sequence")
    try:
        return (min if name == "min" else max)(values)  # type: ignore[type-var]
    except TypeError:
        comp.fail(node, f"{name}() cannot compare these values")


def _b_min(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    return _extremum(comp, node, "min", args, kwargs)


def _b_max(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    return _extremum(comp, node, "max", args, kwargs)


def _b_sum(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "sum", kwargs, comp, "start")
    _arity(node, "sum", args, 1, 2, comp)
    start = args[1] if len(args) == 2 else kwargs.get("start", 0)
    return sum(
        _numbers(comp, node, "sum", comp.iterate(args[0], node)),
        _numbers(comp, node, "sum", [start])[0],
    )


def _b_range(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "range", kwargs, comp)
    _arity(node, "range", args, 1, 3, comp)
    ints: list[int] = []
    for value in args:
        if not isinstance(value, int) or isinstance(value, bool):
            comp.fail(node, "range() arguments must be integers")
        ints.append(value)
    if len(ints) == 3 and ints[2] == 0:
        comp.fail(node, "range() step must not be zero")
    result = range(*ints)
    try:
        size = len(result)
    except OverflowError:
        size = comp.limits.max_loop_iterations + 1
    if size > min(comp.limits.max_loop_iterations, _MAX_COLLECTION):
        largest = min(comp.limits.max_loop_iterations, _MAX_COLLECTION)
        comp.fail(node, f"range() is too large ({largest} items max)")
    return list(result)


def _b_enumerate(
    comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]
) -> Value:
    _no_kwargs(node, "enumerate", kwargs, comp, "start")
    _arity(node, "enumerate", args, 1, 2, comp)
    start = args[1] if len(args) == 2 else kwargs.get("start", 0)
    if not isinstance(start, int) or isinstance(start, bool):
        comp.fail(node, "enumerate() start must be an integer")
    return [(start + index, item) for index, item in enumerate(comp.iterate(args[0], node))]


def _b_zip(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "zip", kwargs, comp)
    sequences = [comp.iterate(arg, node) for arg in args]
    return [tuple(items) for items in zip(*sequences, strict=False)]


def _b_sorted(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "sorted", kwargs, comp, "reverse")
    _arity(node, "sorted", args, 1, 1, comp)
    try:
        return sorted(
            comp.iterate(args[0], node), reverse=comp.truthy(kwargs.get("reverse", False))
        )  # type: ignore[type-var]
    except TypeError:
        comp.fail(node, "sorted() cannot compare these values")


def _b_reversed(
    comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]
) -> Value:
    _no_kwargs(node, "reversed", kwargs, comp)
    _arity(node, "reversed", args, 1, 1, comp)
    return list(reversed(comp.iterate(args[0], node)))


def _b_list(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "list", kwargs, comp)
    _arity(node, "list", args, 0, 1, comp)
    return comp.iterate(args[0], node) if args else []


def _b_tuple(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "tuple", kwargs, comp)
    _arity(node, "tuple", args, 0, 1, comp)
    return tuple(comp.iterate(args[0], node)) if args else ()


def _b_dict(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _arity(node, "dict", args, 0, 1, comp)
    result: dict[str, Value] = {}
    if args:
        source = args[0]
        pairs = source.items() if isinstance(source, dict) else comp.iterate(source, node)
        for pair in pairs:
            if not isinstance(pair, tuple | list) or len(pair) != 2 or not isinstance(pair[0], str):
                comp.fail(node, "dict() needs (string key, value) pairs")
            result[pair[0]] = pair[1]
    result.update(kwargs)
    return result


def _b_any(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "any", kwargs, comp)
    _arity(node, "any", args, 1, 1, comp)
    return any(comp.truthy(item) for item in comp.iterate(args[0], node))


def _b_all(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "all", kwargs, comp)
    _arity(node, "all", args, 1, 1, comp)
    return all(comp.truthy(item) for item in comp.iterate(args[0], node))


def _b_var(comp: _Compiler, node: ast.AST, args: list[Value], kwargs: dict[str, Value]) -> Value:
    _no_kwargs(node, "var", kwargs, comp)
    _arity(node, "var", args, 1, 1, comp)
    name = args[0]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
        comp.fail(node, "var() needs a variable name such as 'user_name'")
    return "${" + name + "}"


_BUILTINS: Final[Mapping[str, _BuiltinImpl]] = {
    "len": _b_len,
    "str": _b_str,
    "int": _b_int,
    "float": _b_float,
    "bool": _b_bool,
    "abs": _b_abs,
    "round": _b_round,
    "min": _b_min,
    "max": _b_max,
    "sum": _b_sum,
    "range": _b_range,
    "enumerate": _b_enumerate,
    "zip": _b_zip,
    "sorted": _b_sorted,
    "reversed": _b_reversed,
    "list": _b_list,
    "tuple": _b_tuple,
    "dict": _b_dict,
    "any": _b_any,
    "all": _b_all,
    "var": _b_var,
}
BUILTIN_NAMES: Final = tuple(sorted(_BUILTINS))
"""Built-in functions available to scripts."""


# ---------------------------------------------------------------- methods
class _MethodArgumentError(Exception):
    pass


_MethodImpl = Callable[[Value, list[Value], dict[str, Value]], Value]


def _strings(*values: Value) -> list[str]:
    for value in values:
        if not isinstance(value, str):
            raise _MethodArgumentError(f"expected a string, got {_type_name(value)}")
    return list(values)  # type: ignore[arg-type]


def _ints(*values: Value) -> list[int]:
    for value in values:
        if not isinstance(value, int) or isinstance(value, bool):
            raise _MethodArgumentError(f"expected an integer, got {_type_name(value)}")
    return list(values)  # type: ignore[arg-type]


def _method(low: int, high: int, impl: Callable[..., Value], *keywords: str) -> _MethodImpl:
    def call(receiver: Value, args: list[Value], kwargs: dict[str, Value]) -> Value:
        unknown = sorted(set(kwargs) - set(keywords))
        if unknown:
            raise _MethodArgumentError(f"unexpected argument '{unknown[0]}'")
        if not low <= len(args) <= high:
            expected = f"{low}" if low == high else f"{low} to {high}"
            raise _MethodArgumentError(f"takes {expected} argument(s), got {len(args)}")
        return impl(receiver, *args, **kwargs)

    return call


_STRIPPERS: Final[Mapping[str, Callable[[str, str | None], str]]] = {
    "strip": str.strip,
    "lstrip": str.lstrip,
    "rstrip": str.rstrip,
}


def _str_strip(kind: str) -> Callable[..., Value]:
    stripper = _STRIPPERS[kind]

    def strip(text: str, chars: Value = None) -> Value:
        if chars is not None:
            _strings(chars)
        return stripper(text, chars)  # type: ignore[arg-type]

    return strip


def _split(text: str, sep: Value = None, maxsplit: Value = -1) -> Value:
    if sep is not None:
        _strings(sep)
        if sep == "":
            raise _MethodArgumentError("empty separator")
    _ints(maxsplit)
    return list(text.split(sep, maxsplit))  # type: ignore[arg-type]


def _replace(text: str, old: Value, new: Value, count: Value = -1) -> Value:
    old_s, new_s = _strings(old, new)
    (count_i,) = _ints(count)
    occurrences = text.count(old_s) if old_s else len(text) + 1
    if count_i >= 0:
        occurrences = min(occurrences, count_i)
    if len(text) + occurrences * max(len(new_s) - len(old_s), 0) > 1_000_000:
        raise _MethodArgumentError("result is too large")
    return text.replace(old_s, new_s, count_i)


def _join(separator: str, items: Value) -> Value:
    if not isinstance(items, list | tuple):
        raise _MethodArgumentError("join() needs a list or tuple of strings")
    return separator.join(_strings(*items))


def _zfill(text: str, width: Value) -> Value:
    (width_i,) = _ints(width)
    if width_i > 10_000:
        raise _MethodArgumentError("width is too large")
    return text.zfill(width_i)


_STR_METHODS: Final[Mapping[str, _MethodImpl]] = {
    "upper": _method(0, 0, lambda s: s.upper()),
    "lower": _method(0, 0, lambda s: s.lower()),
    "title": _method(0, 0, lambda s: s.title()),
    "capitalize": _method(0, 0, lambda s: s.capitalize()),
    "casefold": _method(0, 0, lambda s: s.casefold()),
    "strip": _method(0, 1, _str_strip("strip")),
    "lstrip": _method(0, 1, _str_strip("lstrip")),
    "rstrip": _method(0, 1, _str_strip("rstrip")),
    "split": _method(0, 2, _split, "sep", "maxsplit"),
    "replace": _method(2, 3, _replace),
    "join": _method(1, 1, _join),
    "startswith": _method(1, 1, lambda s, p: s.startswith(_strings(p)[0])),
    "endswith": _method(1, 1, lambda s, p: s.endswith(_strings(p)[0])),
    "removeprefix": _method(1, 1, lambda s, p: s.removeprefix(_strings(p)[0])),
    "removesuffix": _method(1, 1, lambda s, p: s.removesuffix(_strings(p)[0])),
    "find": _method(1, 1, lambda s, p: s.find(_strings(p)[0])),
    "count": _method(1, 1, lambda s, p: s.count(_strings(p)[0])),
    "zfill": _method(1, 1, _zfill),
    "isdigit": _method(0, 0, lambda s: s.isdigit()),
    "isalpha": _method(0, 0, lambda s: s.isalpha()),
    "isalnum": _method(0, 0, lambda s: s.isalnum()),
}


def _list_insert(items: list[Value], index: Value, value: Value) -> Value:
    items.insert(_ints(index)[0], value)
    return None


def _list_pop(items: list[Value], index: Value = -1) -> Value:
    if not items:
        raise _MethodArgumentError("pop from an empty list")
    return items.pop(_ints(index)[0])


_LIST_METHODS: Final[Mapping[str, _MethodImpl]] = {
    "append": _method(1, 1, lambda items, value: items.append(value)),
    "extend": _method(1, 1, lambda items, values: items.extend(_as_sequence(values))),
    "insert": _method(2, 2, _list_insert),
    "pop": _method(0, 1, _list_pop),
    "index": _method(1, 1, lambda items, value: items.index(value)),
    "count": _method(1, 1, lambda items, value: items.count(value)),
    "copy": _method(0, 0, lambda items: list(items)),
}


def _as_sequence(values: Value) -> list[Value]:
    if not isinstance(values, list | tuple):
        raise _MethodArgumentError("extend() needs a list or tuple")
    return list(values)


def _dict_get(mapping: dict[str, Value], key: Value, default: Value = None) -> Value:
    return mapping.get(_strings(key)[0], default)


_DICT_METHODS: Final[Mapping[str, _MethodImpl]] = {
    "get": _method(1, 2, _dict_get),
    "keys": _method(0, 0, lambda mapping: list(mapping.keys())),
    "values": _method(0, 0, lambda mapping: list(mapping.values())),
    "items": _method(0, 0, lambda mapping: [tuple(pair) for pair in mapping.items()]),
    "copy": _method(0, 0, lambda mapping: dict(mapping)),
    "update": _method(1, 1, lambda mapping, other: mapping.update(_as_mapping(other))),
}


def _as_mapping(value: Value) -> dict[str, Value]:
    if not isinstance(value, dict):
        raise _MethodArgumentError("update() needs a dict")
    return value


METHOD_NAMES: Final[Mapping[str, tuple[str, ...]]] = {
    "str": tuple(sorted(_STR_METHODS)),
    "list": tuple(sorted(_LIST_METHODS)),
    "dict": tuple(sorted(_DICT_METHODS)),
}
"""Methods scripts may call, by receiver type."""


# ---------------------------------------------------------------- helpers
def _workflow_block(node: ast.AST) -> ast.Call | None:
    """The ``workflow(...)`` call of a ``with workflow(...):`` statement, if it is one."""
    if not isinstance(node, ast.With):
        return None
    if len(node.items) != 1 or node.items[0].optional_vars is not None:
        return None
    call = node.items[0].context_expr
    if (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "workflow"
    ):
        return call
    return None


def _visible_names(scope: _Scope) -> Iterable[str]:
    current: _Scope | None = scope
    while current is not None:
        yield from current.values
        current = current.parent
    yield from ACTIONS
    yield from ALIASES


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _type_name(value: object) -> str:
    if value is None:
        return "None"
    if isinstance(value, _Function | _Builtin):
        return "function"
    return type(value).__name__


def parse_dsl(text: str, *, source: str, default_name: str, limits: Limits) -> list[Workflow]:
    """Compile a nauto script into workflows."""
    if "\x00" in text:
        raise ParseError("script contains NUL bytes", source=source)
    return _Compiler(source=source, default_name=default_name, limits=limits).compile(text)
