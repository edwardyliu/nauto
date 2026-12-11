"""The nauto scripting language: functional behaviour."""

from __future__ import annotations

import pytest

import nauto
from nauto import ir
from nauto.errors import ParseError


def compile_one(source: str, **kwargs: object) -> ir.Workflow:
    (workflow,) = nauto.loads(source, format="dsl", **kwargs)  # type: ignore[arg-type]
    return workflow


def test_header_docstring_and_defaults() -> None:
    workflow = compile_one(
        '"""Signs a user up."""\n'
        'workflow("signup", env="TEST", variables={"user": "ada", "count": 2})\n'
        'goto("https://example.com")\n'
    )
    assert workflow.name == "signup"
    assert workflow.env == "TEST"
    assert workflow.description == "Signs a user up."
    assert workflow.variables == {"user": "ada", "count": "2"}
    assert compile_one("reload()", name="from-file").name == "from-file"


def test_positional_binding_with_optional_leading_selector() -> None:
    workflow = compile_one(
        'type("hello")\ntype("#q", "hello")\npress("Enter")\npress("#q", "Tab")\n'
        'wait_for("#a")\nwait_for("#a", "hidden")\ndrag("#box", 10, -5)\n'
        'select("#s", "ca")\nselect("#s", text="Canada")\nsnapshot()\n'
    )
    assert workflow.steps == (
        ir.TypeText(text="hello"),
        ir.TypeText(selector="#q", text="hello"),
        ir.Press(key="Enter"),
        ir.Press(selector="#q", key="Tab"),
        ir.WaitFor(selector="#a"),
        ir.WaitFor(selector="#a", state="hidden"),
        ir.Drag(selector="#box", dx=10, dy=-5),
        ir.SelectOption(selector="#s", value="ca"),
        ir.SelectOption(selector="#s", text="Canada"),
        ir.Snapshot(),
    )


def test_aliases() -> None:
    workflow = compile_one(
        'navigate("https://a")\nright_click("#m")\nrefresh()\npause(0.5)\nprint("hi")'
    )
    assert workflow.steps == (
        ir.Goto(url="https://a"),
        ir.Click(selector="#m", button="right"),
        ir.Reload(),
        ir.Sleep(seconds=0.5),
        ir.Log(message="hi"),
    )
    with pytest.raises(ParseError, match="'right_click' always sets button='right'"):
        compile_one('right_click("#m", button="left")')


def test_loops_constants_and_fstrings() -> None:
    workflow = compile_one(
        'BASE = "https://shop.example"\n'
        "pages = ['a', 'b']\n"
        "for page in pages:\n"
        "    goto(f'{BASE}/{page}')\n"
        "for i in range(1, 3):\n"
        "    offset = i * 10\n"
        "    drag('#box', offset, -offset)\n"
        "for user, pw in [('ann', 'x1'), ('bob', 'x2')]:\n"
        "    fill('#u', user)\n"
        "    fill('#p', pw + '!')\n"
        "n = 1\n"
        "n += 2\n"
        "click(f'#item-{n}', label='item ' + 'three')\n"
    )
    assert workflow.steps == (
        ir.Goto(url="https://shop.example/a"),
        ir.Goto(url="https://shop.example/b"),
        ir.Drag(selector="#box", dx=10, dy=-10),
        ir.Drag(selector="#box", dx=20, dy=-20),
        ir.Fill(selector="#u", value="ann"),
        ir.Fill(selector="#p", value="x1!"),
        ir.Fill(selector="#u", value="bob"),
        ir.Fill(selector="#p", value="x2!"),
        ir.Click(selector="#item-3", label="item three"),
    )


def test_loop_bodies_have_their_own_scope() -> None:
    with pytest.raises(ParseError, match="name 'inner' is not defined"):
        compile_one("for i in range(2):\n    inner = i\nlog(f'{inner}')")


def test_runtime_templates_are_left_alone() -> None:
    # Inside an f-string, braces are doubled to produce a runtime ${...} template.
    workflow = compile_one('goto("${base_url}/x")\nlog(f"{1}: ${{greeting}}")')
    assert workflow.steps == (ir.Goto(url="${base_url}/x"), ir.Log(message="1: ${greeting}"))


def test_multi_workflow_blocks() -> None:
    source = (
        '"""Two flows."""\n'
        'HOST = "https://a.example"\n'
        'with workflow("first", env="E"):\n'
        "    goto(HOST)\n"
        'with workflow("second", variables={"host": HOST}):\n'
        "    goto('${host}')\n"
        "    reload()\n"
    )
    first, second = nauto.loads(source, format="dsl")
    assert (first.name, first.env, first.description) == ("first", "E", "Two flows.")
    assert second.variables == {"host": "https://a.example"}
    assert len(second.steps) == 2


@pytest.mark.parametrize(
    ("source", "message", "line"),
    [
        ('reload()\nworkflow("late")', "must be the first statement", 2),
        ('with workflow("a"):\n    reload()\nreload()', "steps must be inside", 3),
        ('workflow("a")\nwith workflow("b"):\n    reload()', "mixing workflow", 1),
        ('with workflow("a"):\n    with workflow("b"):\n        reload()', "top level", 2),
        ('with open("x"):\n    reload()', "only 'with workflow", 1),
        ('workflow("a")', "has no steps", 1),
        ("clik('#a')", "did you mean 'click'", 1),
        ("click('#a', '#b')", "at most 1 positional", 1),
        ("click('#a', selector='#b')", "multiple values for 'selector'", 1),
        ("click('#a', timeout=-1)", "timeout", 1),
        ("x = range(3)", "calls are only allowed as statements", 1),
        ("range(3)", "only allowed in a for loop", 1),
        ("click(undefined_name)", "name 'undefined_name' is not defined", 1),
        ("for i in 'abc':\n    reload()", "can only loop over", 1),
        ("for i in range(0, 5, 0):\n    reload()", "step must not be zero", 1),
        ("for i in range(3):\n    reload()\nelse:\n    reload()", "for/else", 1),
        ("click = 1", "reserved name", 1),
        ("a, b = [1]", "cannot unpack", 1),
        ("log(f'{[1]}')", "only scalars", 1),
        ("log('a' - 'b')", "unsupported operation", 1),
        ("drag('#a', -'x', 1)", "unary", 1),
        ("reload(", "syntax error", 1),
    ],
)
def test_compile_errors_have_locations(source: str, message: str, line: int) -> None:
    with pytest.raises(ParseError, match=message) as caught:
        nauto.loads(source, format="dsl", source="flow.nauto")
    assert caught.value.source == "flow.nauto"
    assert caught.value.line == line
