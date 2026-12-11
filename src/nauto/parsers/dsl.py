"""The nauto scripting language: Python syntax, compiled to the IR without executing it.

Scripts look like Python::

    \"\"\"Optional docstring: becomes the workflow description.\"\"\"
    workflow("checkout", env="TEST", variables={"base_url": "http://127.0.0.1:8000"})

    goto("${base_url}/form.html")
    fill("#name", "Ada")
    for item in ["apples", "pears"]:
        type("#search", f"{item}\\n")
    click("#submit", button="right", optional=True)

Security model
--------------
The source is parsed with :func:`ast.parse`, which only builds a syntax tree, and the
tree is then *interpreted* by this module. Nothing is ever passed to ``eval``, ``exec``
or ``compile``, no Python object from the script is called, and names resolve only
against a symbol table this compiler owns. Every syntax node outside an explicit
allowlist is rejected with a :class:`~nauto.errors.ParseError`, including imports,
attribute access, subscripts, function/class definitions, lambdas, comprehensions,
``if``/``while``/``try``, ``global``, walrus and starred expressions, and calls to
anything other than actions, ``workflow`` and ``range``.

Allowed constructs:

* action calls as statements: ``click("#a", timeout=5)`` (positional binding follows each
  action's ``positional`` spec; aliases such as ``right_click`` work);
* ``workflow(name, env=..., description=..., variables={...})`` as the first statement,
  **or** one or more top-level ``with workflow(...):`` blocks for multi-workflow files;
* compile-time constants: ``base = "https://example.com"``, ``n += 1``;
* literals (str, int, float, bool, None, lists, tuples, dicts with string keys),
  ``+``/``-``/``*`` on numbers, ``+`` on strings and lists, unary minus, and f-strings
  without conversions or format specs;
* ``for x in range(...)`` / ``for x in [...]`` / ``for a, b in [(..), (..)]`` loops,
  unrolled at compile time (names bound inside a loop body are local to that iteration);
* ``pass`` and comments.

Resource limits (source size, total steps, loop iterations, string length, nesting depth)
bound the work done for hostile input. ``${variable}`` placeholders inside strings are
*runtime* templates and are left untouched by the compiler.
"""

from __future__ import annotations

import ast
import warnings
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, TypeGuard

from nauto.errors import ParseError
from nauto.ir import ACTIONS, ALIASES, Step, Workflow
from nauto.parsers.common import (
    Limits,
    Location,
    bind_positional,
    build_step,
    build_workflow,
    resolve_action,
)

__all__ = ["parse_dsl"]

Value = str | int | float | bool | None | list["Value"] | tuple["Value", ...] | dict[str, "Value"]

_RESERVED: Final = frozenset({"workflow", "range", *ACTIONS, *ALIASES})
_MAX_NESTING: Final = 50
_MAX_NUMBER: Final = 10**12
_MAX_COLLECTION: Final = 10_000

_HINTS: Final[Mapping[type[ast.AST], str]] = {
    ast.Import: "imports are not allowed",
    ast.ImportFrom: "imports are not allowed",
    ast.If: "conditionals are not supported; mark steps that may fail with optional=True",
    ast.While: "while loops are not supported; use 'for ... in range(n)'",
    ast.FunctionDef: "function definitions are not allowed",
    ast.AsyncFunctionDef: "function definitions are not allowed",
    ast.ClassDef: "class definitions are not allowed",
    ast.Try: "try/except is not supported; mark steps that may fail with optional=True",
    ast.Assert: "use the assert_* actions (assert_text, assert_visible, ...) instead",
    ast.Global: "'global' is not allowed",
    ast.Nonlocal: "'nonlocal' is not allowed",
    ast.Delete: "'del' is not allowed",
    ast.Return: "'return' is not allowed",
    ast.Raise: "'raise' is not allowed",
    ast.Attribute: "attribute access is not allowed",
    ast.Subscript: "subscripts are not allowed",
    ast.Lambda: "lambdas are not allowed",
    ast.NamedExpr: "the walrus operator is not allowed",
    ast.ListComp: "comprehensions are not allowed; use a for loop",
    ast.SetComp: "comprehensions are not allowed; use a for loop",
    ast.DictComp: "comprehensions are not allowed; use a for loop",
    ast.GeneratorExp: "generator expressions are not allowed",
    ast.Await: "'await' is not allowed",
    ast.Yield: "'yield' is not allowed",
    ast.YieldFrom: "'yield' is not allowed",
    ast.Starred: "starred expressions are not allowed",
}


@dataclass
class _Scope:
    """Compile-time symbol table (lexically chained)."""

    values: dict[str, Value] = field(default_factory=dict)
    parent: _Scope | None = None

    def lookup(self, name: str) -> tuple[bool, Value]:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.values:
                return True, scope.values[name]
            scope = scope.parent
        return False, None

    def child(self) -> _Scope:
        return _Scope(parent=self)


@dataclass
class _Header:
    name: str
    env: str | None = None
    description: str | None = None
    variables: dict[str, Value] | None = None


class _Compiler:
    def __init__(self, *, source: str, default_name: str, limits: Limits) -> None:
        self.source = source
        self.default_name = default_name
        self.limits = limits
        self.total_steps = 0
        self.iterations = 0

    # ------------------------------------------------------------ errors
    def error(self, node: ast.AST | None, message: str) -> ParseError:
        line = getattr(node, "lineno", None)
        column = getattr(node, "col_offset", None)
        return ParseError(
            message,
            source=self.source,
            line=line,
            column=column + 1 if column is not None else None,
        )

    def unsupported(self, node: ast.AST) -> ParseError:
        hint = _HINTS.get(type(node))
        return self.error(node, hint or f"unsupported syntax: {type(node).__name__}")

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

        blocks = [stmt for stmt in body if isinstance(stmt, ast.With)]
        if blocks:
            return self._compile_blocks(body, description)

        header = _Header(name=self.default_name)
        first_call = _workflow_call(body[0]) if body else None
        if first_call is not None:
            header = self._header(first_call, _Scope())
            body = body[1:]
        if header.description is None:
            header.description = description
        steps = list(self._statements(body, _Scope(), depth=0))
        return [self._workflow(header, steps, body[0] if body else (first_call or tree))]

    def _compile_blocks(self, body: list[ast.stmt], description: str | None) -> list[Workflow]:
        globals_scope = _Scope()
        workflows: list[Workflow] = []
        for stmt in body:
            if isinstance(stmt, ast.With):
                if len(stmt.items) != 1 or stmt.items[0].optional_vars is not None:
                    raise self.error(stmt, "use 'with workflow(\"name\"):' (one item, no 'as')")
                call = stmt.items[0].context_expr
                if not (isinstance(call, ast.Call) and _call_name(call) == "workflow"):
                    raise self.error(stmt, "only 'with workflow(...):' blocks are allowed")
                header = self._header(call, globals_scope)
                if header.description is None and len(workflows) == 0 and description:
                    header.description = description
                steps = list(self._statements(stmt.body, globals_scope.child(), depth=1))
                workflows.append(self._workflow(header, steps, stmt))
            elif isinstance(stmt, ast.Assign | ast.AugAssign | ast.Pass):
                list(self._statements([stmt], globals_scope, depth=0))
            elif _workflow_call(stmt) is not None:
                raise self.error(stmt, "mixing workflow(...) with 'with workflow(...)' blocks")
            else:
                raise self.error(
                    stmt, "in a multi-workflow script, steps must be inside 'with workflow(...)'"
                )
        return workflows

    def _workflow(self, header: _Header, steps: list[Step], node: ast.AST) -> Workflow:
        if not steps:
            raise self.error(node, f"workflow '{header.name}' has no steps")
        return build_workflow(
            name=header.name,
            env=header.env,
            description=header.description,
            variables=header.variables,
            steps=steps,
            where=Location(self.source, line=getattr(node, "lineno", None)),
        )

    # ------------------------------------------------------------ headers
    def _header(self, call: ast.Call, scope: _Scope) -> _Header:
        args, kwargs = self._arguments(call, scope)
        if len(args) > 1:
            raise self.error(call, "workflow() takes one positional argument (the name)")
        allowed = {"name", "env", "description", "variables"}
        unknown = sorted(set(kwargs) - allowed)
        if unknown:
            raise self.error(call, f"workflow() got an unknown argument '{unknown[0]}'")
        if args and "name" in kwargs:
            raise self.error(call, "workflow() got the name twice")
        name = args[0] if args else kwargs.get("name")
        if not isinstance(name, str):
            raise self.error(call, "workflow() needs a name string")
        env, description, variables = (
            kwargs.get("env"),
            kwargs.get("description"),
            kwargs.get("variables"),
        )
        if env is not None and not isinstance(env, str):
            raise self.error(call, "env must be a string")
        if description is not None and not isinstance(description, str):
            raise self.error(call, "description must be a string")
        if variables is not None and not isinstance(variables, dict):
            raise self.error(call, "variables must be a dict literal")
        return _Header(name=name, env=env, description=description, variables=variables)

    # ------------------------------------------------------------ statements
    def _statements(self, body: Sequence[ast.stmt], scope: _Scope, depth: int) -> Iterator[Step]:
        if depth > _MAX_NESTING:
            raise self.error(body[0] if body else None, "blocks are nested too deeply")
        for stmt in body:
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                yield self._step(stmt.value, scope)
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
                if not isinstance(stmt.value.value, str):
                    raise self.error(stmt, "a bare value has no effect")
                # stray string literals act as comments
            elif isinstance(stmt, ast.Expr):
                if type(stmt.value) in _HINTS:
                    raise self.unsupported(stmt.value)
                raise self.error(stmt, "a bare expression has no effect; call an action instead")
            elif isinstance(stmt, ast.Assign):
                self._assign(stmt, scope)
            elif isinstance(stmt, ast.AugAssign):
                self._aug_assign(stmt, scope)
            elif isinstance(stmt, ast.For):
                yield from self._for(stmt, scope, depth)
            elif isinstance(stmt, ast.Pass):
                continue
            elif isinstance(stmt, ast.With):
                raise self.error(stmt, "'with workflow(...)' blocks must be at the top level")
            else:
                raise self.unsupported(stmt)

    def _step(self, call: ast.Call, scope: _Scope) -> Step:
        name = _call_name(call)
        if name is None:
            raise self.unsupported(call.func)
        if name == "workflow":
            raise self.error(call, "workflow(...) must be the first statement of the script")
        if name == "range":
            raise self.error(call, "range() is only allowed in a for loop")
        where = Location(self.source, line=call.lineno, column=call.col_offset + 1)
        step_type, _ = resolve_action(name, where)
        args, kwargs = self._arguments(call, scope)
        fields = bind_positional(step_type, args, action=name, where=where)
        for key, value in kwargs.items():
            if key in fields:
                raise self.error(call, f"{name}() got multiple values for '{key}'")
            fields[key] = value
        self.total_steps += 1
        if self.total_steps > self.limits.max_steps:
            raise self.error(call, f"script produces more than {self.limits.max_steps} steps")
        return build_step(name, fields, where)

    def _arguments(self, call: ast.Call, scope: _Scope) -> tuple[list[Value], dict[str, Value]]:
        args: list[Value] = []
        for arg in call.args:
            if isinstance(arg, ast.Starred):
                raise self.unsupported(arg)
            args.append(self._eval(arg, scope))
        kwargs: dict[str, Value] = {}
        for keyword in call.keywords:
            if keyword.arg is None:
                raise self.error(keyword, "'**' arguments are not allowed")
            if keyword.arg in kwargs:  # pragma: no cover - rejected by the Python parser
                raise self.error(keyword, f"duplicate argument '{keyword.arg}'")
            kwargs[keyword.arg] = self._eval(keyword.value, scope)
        return args, kwargs

    def _bind(self, target: ast.expr, value: Value, scope: _Scope) -> None:
        if isinstance(target, ast.Name):
            if target.id in _RESERVED or target.id.startswith("__"):
                raise self.error(target, f"'{target.id}' is a reserved name")
            scope.values[target.id] = value
        elif isinstance(target, ast.Tuple | ast.List):
            if not isinstance(value, list | tuple) or len(value) != len(target.elts):
                raise self.error(
                    target, f"cannot unpack {_type_name(value)} into {len(target.elts)} names"
                )
            for element, item in zip(target.elts, value, strict=True):
                if not isinstance(element, ast.Name):
                    raise self.unsupported(element)
                self._bind(element, item, scope)
        else:
            raise self.unsupported(target)

    def _assign(self, stmt: ast.Assign, scope: _Scope) -> None:
        value = self._eval(stmt.value, scope)
        for target in stmt.targets:
            self._bind(target, value, scope)

    def _aug_assign(self, stmt: ast.AugAssign, scope: _Scope) -> None:
        if not isinstance(stmt.target, ast.Name):
            raise self.unsupported(stmt.target)
        found, current = scope.lookup(stmt.target.id)
        if not found:
            raise self.error(stmt, f"name '{stmt.target.id}' is not defined")
        result = self._binop(stmt.op, current, self._eval(stmt.value, scope), stmt)
        self._bind(stmt.target, result, scope)

    def _for(self, stmt: ast.For, scope: _Scope, depth: int) -> Iterator[Step]:
        if stmt.orelse:
            raise self.error(stmt, "for/else is not supported")
        items: Sequence[Value]
        if isinstance(stmt.iter, ast.Call) and _call_name(stmt.iter) == "range":
            items = self._range(stmt.iter, scope)
        else:
            iterable = self._eval(stmt.iter, scope)
            if not isinstance(iterable, list | tuple):
                raise self.error(
                    stmt.iter,
                    f"can only loop over range(...), a list or a tuple, not {_type_name(iterable)}",
                )
            items = iterable
        for item in items:
            self.iterations += 1
            if self.iterations > self.limits.max_loop_iterations:
                raise self.error(
                    stmt, f"loops run more than {self.limits.max_loop_iterations} iterations"
                )
            body_scope = scope.child()
            self._bind(stmt.target, item, body_scope)
            yield from self._statements(stmt.body, body_scope, depth + 1)

    def _range(self, call: ast.Call, scope: _Scope) -> range:
        args, kwargs = self._arguments(call, scope)
        if kwargs or not 1 <= len(args) <= 3:
            raise self.error(call, "range() takes 1 to 3 integer arguments")
        ints: list[int] = []
        for value in args:
            if not isinstance(value, int) or isinstance(value, bool):
                raise self.error(call, "range() arguments must be integers")
            ints.append(value)
        if len(ints) == 3 and ints[2] == 0:
            raise self.error(call, "range() step must not be zero")
        result = range(*ints)
        try:
            size = len(result)
        except OverflowError:
            size = self.limits.max_loop_iterations + 1
        if size > self.limits.max_loop_iterations:
            raise self.error(
                call, f"range() is too large ({self.limits.max_loop_iterations} iterations max)"
            )
        return result

    # ------------------------------------------------------------ expressions
    def _eval(self, node: ast.expr, scope: _Scope, depth: int = 0) -> Value:
        if depth > _MAX_NESTING:
            raise self.error(node, "expression is nested too deeply")
        if isinstance(node, ast.Constant):
            constant: object = node.value
            if constant is None or isinstance(constant, str | bool | int | float):
                return self._check_size(constant, node)
            raise self.error(node, f"unsupported literal of type {type(constant).__name__}")
        if isinstance(node, ast.Name):
            if node.id.startswith("__"):
                raise self.error(node, f"'{node.id}' is not allowed")
            found, value = scope.lookup(node.id)
            if not found:
                hint = " (did you mean to quote it?)" if node.id not in _RESERVED else ""
                raise self.error(node, f"name '{node.id}' is not defined{hint}")
            return value
        if isinstance(node, ast.JoinedStr):
            return self._check_size(
                "".join(self._fstring_part(part, scope, depth) for part in node.values), node
            )
        if isinstance(node, ast.BinOp):
            left = self._eval(node.left, scope, depth + 1)
            right = self._eval(node.right, scope, depth + 1)
            return self._binop(node.op, left, right, node)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            operand = self._eval(node.operand, scope, depth + 1)
            if not _is_number(operand):
                raise self.error(node, "unary +/- needs a number")
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.List | ast.Tuple):
            if len(node.elts) > _MAX_COLLECTION:
                raise self.error(node, "collection literal is too large")
            items = [self._eval_element(element, scope, depth) for element in node.elts]
            return items if isinstance(node, ast.List) else tuple(items)
        if isinstance(node, ast.Dict):
            result: dict[str, Value] = {}
            for key_node, value_node in zip(node.keys, node.values, strict=True):
                if key_node is None:
                    raise self.error(value_node, "'**' unpacking is not allowed")
                key = self._eval(key_node, scope, depth + 1)
                if not isinstance(key, str):
                    raise self.error(key_node, "dict keys must be strings")
                result[key] = self._eval(value_node, scope, depth + 1)
            return result
        if isinstance(node, ast.Call):
            raise self.error(
                node, "calls are only allowed as statements (actions) or in 'for ... in range()'"
            )
        raise self.unsupported(node)

    def _eval_element(self, node: ast.expr, scope: _Scope, depth: int) -> Value:
        if isinstance(node, ast.Starred):
            raise self.unsupported(node)
        return self._eval(node, scope, depth + 1)

    def _fstring_part(self, part: ast.expr, scope: _Scope, depth: int) -> str:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            return part.value
        if isinstance(part, ast.FormattedValue):
            if part.conversion != -1 or part.format_spec is not None:
                raise self.error(part, "f-string conversions and format specs are not supported")
            value = self._eval(part.value, scope, depth + 1)
            if isinstance(value, list | tuple | dict):
                raise self.error(part, "only scalars can be formatted into an f-string")
            return "" if value is None else str(value)
        raise self.unsupported(part)  # pragma: no cover - ast only produces the cases above

    def _binop(self, op: ast.operator, left: Value, right: Value, node: ast.AST) -> Value:
        if _is_number(left) and _is_number(right):
            result: int | float
            if isinstance(op, ast.Add):
                result = left + right
            elif isinstance(op, ast.Sub):
                result = left - right
            elif isinstance(op, ast.Mult):
                result = left * right
            else:
                raise self.error(node, "only +, - and * are supported on numbers")
            if abs(result) > _MAX_NUMBER:
                raise self.error(node, "number is too large")
            return result
        if isinstance(op, ast.Add) and isinstance(left, str) and isinstance(right, str):
            return self._check_size(left + right, node)
        if isinstance(op, ast.Add) and isinstance(left, list) and isinstance(right, list):
            if len(left) + len(right) > _MAX_COLLECTION:
                raise self.error(node, "list is too large")
            return left + right
        raise self.error(
            node, f"unsupported operation between {_type_name(left)} and {_type_name(right)}"
        )

    def _check_size(self, value: Value, node: ast.AST) -> Value:
        if isinstance(value, str) and len(value) > self.limits.max_string_length:
            raise self.error(node, f"string longer than {self.limits.max_string_length} characters")
        if _is_number(value) and abs(value) > _MAX_NUMBER:
            raise self.error(node, "number is too large")
        return value


def _call_name(call: ast.Call) -> str | None:
    return call.func.id if isinstance(call.func, ast.Name) else None


def _workflow_call(stmt: ast.stmt) -> ast.Call | None:
    """Return the call if ``stmt`` is a bare ``workflow(...)`` statement."""
    if (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Call)
        and _call_name(stmt.value) == "workflow"
    ):
        return stmt.value
    return None


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _type_name(value: object) -> str:
    return "None" if value is None else type(value).__name__


def parse_dsl(text: str, *, source: str, default_name: str, limits: Limits) -> list[Workflow]:
    """Compile a nauto script into workflows."""
    if "\x00" in text:
        raise ParseError("script contains NUL bytes", source=source)
    return _Compiler(source=source, default_name=default_name, limits=limits).compile(text)
