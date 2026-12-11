"""The nauto scripting language: functional behaviour."""

from __future__ import annotations

from textwrap import dedent

import pytest

import nauto
from nauto import ir
from nauto.errors import ParseError


def compile_one(source: str, **kwargs: object) -> ir.Workflow:
    (workflow,) = nauto.loads(dedent(source), format="dsl", **kwargs)  # type: ignore[arg-type]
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


def test_python_scoping() -> None:
    # Like Python: loops and ifs share the enclosing scope; functions have locals.
    workflow = compile_one(
        """
        total = 0
        for i in range(3):
            total += i
            last = i
        def shadow():
            total = 100
            return total
        log(f"{total} {last} {shadow()} {total}")
        """
    )
    assert workflow.steps == (ir.Log(message="3 2 100 3"),)


@pytest.mark.parametrize(
    "source",
    [
        "count = 0\ndef bump():\n    count += 1\nbump()",
        "X = 1\ndef f():\n    y = X\n    X = 2\nf()",
        "MODE = 'a'\ndef f(flag):\n    if flag:\n        MODE = 'b'\n"
        "    return MODE\nlog(f(False))",
    ],
)
def test_names_assigned_in_a_function_are_local_to_all_of_it(source: str) -> None:
    # As in Python (UnboundLocalError): no silent fallback to the module variable.
    with pytest.raises(ParseError, match="used before it is assigned"):
        compile_one(source)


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
    assert second.description == "Two flows.", "the docstring describes every workflow"
    assert second.variables == {"host": "https://a.example"}
    (own,) = nauto.loads(
        '"""Module."""\nwith workflow("w", description="Own."):\n    reload()', format="dsl"
    )
    assert own.description == "Own."
    assert len(second.steps) == 2


def test_functions() -> None:
    workflow = compile_one(
        """
        def login(user: str, password: str = "secret", *, remember: bool = False) -> None:
            '''Log a user in.'''
            fill("#user", user)
            fill("#password", password)
            if remember:
                check("#remember")
            click("#login")

        def url(path):
            return BASE + path

        BASE = "https://app.example"
        goto(url("/login"))
        login("ada")
        login("bob", "pw", remember=True)
        """
    )
    assert workflow.steps == (
        ir.Goto(url="https://app.example/login"),
        ir.Fill(selector="#user", value="ada"),
        ir.Fill(selector="#password", value="secret"),
        ir.Click(selector="#login"),
        ir.Fill(selector="#user", value="bob"),
        ir.Fill(selector="#password", value="pw"),
        ir.Check(selector="#remember"),
        ir.Click(selector="#login"),
    )


def test_closures_and_recursion() -> None:
    workflow = compile_one(
        """
        def make_clicker(prefix):
            def clicker(n):
                click(f"{prefix}-{n}")
            return clicker

        def countdown(n):
            if n == 0:
                return
            log(str(n))
            countdown(n - 1)

        make_clicker("#row")(7)
        countdown(2)
        """
    )
    assert workflow.steps == (
        ir.Click(selector="#row-7"),
        ir.Log(message="2"),
        ir.Log(message="1"),
    )


def test_conditionals_and_loops() -> None:
    workflow = compile_one(
        """
        ENV = "staging"
        if ENV == "prod":
            goto("https://example.com")
        elif ENV in ("staging", "qa") and not False:
            goto("https://staging.example.com")
        else:
            goto("http://localhost")

        n = 0
        while True:
            n += 1
            if n % 2 == 0:
                continue
            if n > 5:
                break
            click(f"#odd-{n}")

        for page in ["a", "b"]:
            if page == "missing":
                break
        else:
            log("all pages visited")

        mode = "fast" if n > 3 else "slow"
        log(mode)
        """
    )
    assert [step.action for step in workflow.steps] == [
        "goto",
        "click",
        "click",
        "click",
        "log",
        "log",
    ]
    assert workflow.steps[0] == ir.Goto(url="https://staging.example.com")
    assert workflow.steps[1:4] == tuple(ir.Click(selector=f"#odd-{n}") for n in (1, 3, 5))
    assert workflow.steps[-1] == ir.Log(message="fast")


def test_data_helpers() -> None:
    workflow = compile_one(
        """
        users = [{"name": "ada", "age": 36}, {"name": "alan", "age": 41}]
        names = [u["name"].title() for u in users if u["age"] > 30]
        by_name = {u["name"]: u["age"] for u in users}
        names.append("Grace")
        first, *rest = names
        parts = [p.strip() for p in "x, y ,z".split(",")]
        print(len(names), max(by_name.values()), sorted(by_name), names[-1], rest)
        print(", ".join(parts), parts[::-1], "abc"[1:], str(3.5), int("42") + 1)
        print(f"{3.14159:.2f}|{7:03d}|{'x':>3}|{True!r}", sep="")
        print(sum(range(5)), list(enumerate("ab", start=1)), list(zip([1, 2], "xy")))
        print(any([0, 1]), all([]), abs(-2), round(2.567, 1), "Ada".lower().startswith("a"))
        fill("#who", var("user_name"))
        """
    )
    assert workflow.steps == (
        ir.Log(message="3 41 ['ada', 'alan'] Grace ['Alan', 'Grace']"),
        ir.Log(message="x, y, z ['z', 'y', 'x'] bc 3.5 43"),
        ir.Log(message="3.14|007|  x|True"),
        ir.Log(message="10 [(1, 'a'), (2, 'b')] [(1, 'x'), (2, 'y')]"),
        ir.Log(message="True True 2 2.6 True"),
        ir.Fill(selector="#who", value="${user_name}"),
    )


def test_workflow_header_after_constants_and_generated_workflows() -> None:
    single = compile_one(
        """
        BASE = "https://a.example"
        workflow("w", variables={"base": BASE})
        goto("${base}")
        """
    )
    assert single.variables == {"base": "https://a.example"}
    generated = nauto.loads(
        dedent(
            """
            def signup(user):
                with workflow(f"signup-{user}", env="GEN"):
                    fill("#name", user)

            for user in ["ada", "bob"]:
                signup(user)
            """
        ),
        format="dsl",
    )
    assert [w.name for w in generated] == ["signup-ada", "signup-bob"]
    assert generated[1].steps == (ir.Fill(selector="#name", value="bob"),)


def test_log_levels_and_print() -> None:
    workflow = compile_one(
        "log('fine')\nlog('careful', level='warning')\nwarn('watch out')\nprint('a', 1, None)"
    )
    assert workflow.steps == (
        ir.Log(message="fine"),
        ir.Log(message="careful", level="warning"),
        ir.Log(message="watch out", level="warning"),
        ir.Log(message="a 1 None"),
    )


@pytest.mark.parametrize(
    ("source", "message", "line"),
    [
        ('reload()\nworkflow("late")', "must come before the first step", 2),
        ('with workflow("a"):\n    reload()\nreload()', "steps must be inside", 3),
        ('workflow("a")\nwith workflow("b"):\n    reload()', "not both", 1),
        ('with workflow("a"):\n    with workflow("b"):\n        reload()', "cannot be nested", 2),
        (
            'with workflow("a"):\n    reload()\nwith workflow("a"):\n    reload()',
            "defined twice",
            3,
        ),
        ('with open("x"):\n    reload()', "only 'with workflow", 1),
        ('workflow("a")', "has no steps", 1),
        ("clik('#a')", "did you mean 'click'", 1),
        ("click('#a', '#b')", "at most 1 positional", 1),
        ("click('#a', selector='#b')", "multiple values for 'selector'", 1),
        ("click('#a', timeout=-1)", "timeout", 1),
        ("x = click('#a')", "returns no value", 1),
        ("if click('#a'):\n    reload()", "returns no value", 1),
        ("reload()\nlen()", "takes 1 argument", 2),
        ("click(undefined_name)", "name 'undefined_name' is not defined", 1),
        ("for i in 5:\n    reload()", "'int' is not iterable", 1),
        ("for i in range(0, 5, 0):\n    reload()", "step must not be zero", 1),
        ("reload()\nbreak", "'break' outside a loop", 2),
        ("reload()\nreturn 1", "'return' outside a function", 2),
        ("click = 1", "built-in action", 1),
        ("def goto():\n    pass", "built-in action", 1),
        ("a, b = [1]", "cannot unpack", 1),
        ("log(f'{len}')", "functions cannot be formatted", 1),
        ("log(f'{1:>99999}')", "unsupported format spec", 1),
        ("def f(a):\n    reload()\nf()", "missing argument 'a'", 3),
        ("def f(a):\n    reload()\nf(1, 2)", "takes 1 positional", 3),
        ("def f(a):\n    reload()\nf(b=1)", "unexpected argument 'b'", 3),
        ("def f(*args):\n    pass", r"\*args and \*\*kwargs", 1),
        ("@decorate\ndef f():\n    pass", "decorators", 2),
        ("assert 1 == 2, 'math is broken'", "assertion failed: math is broken", 1),
        ("x = [1][5]", "index out of range", 1),
        ("x = {'a': 1}['b']", "key 'b' not found", 1),
        ("x = 'a'.upper.__self__", "attribute access is not allowed", 1),
        ("x = 'a'.frobnicate()", "has no method 'frobnicate'", 1),
        ("x = 1 is 1", "'is' only compares", 1),
        ("x = 'a' < 1", "cannot compare", 1),
        ("x = 1 / 0", "division by zero", 1),
        ("if visible('#banner'):\n    click('#banner')", "name 'visible' is not defined", 1),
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
