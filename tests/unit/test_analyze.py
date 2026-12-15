"""Static analysis of scripts: tasks are found without running any code."""

from __future__ import annotations

import re

import pytest

from nauto.core.errors import ParseError, ScriptError
from nauto.scripting.analyze import MAX_SOURCE_BYTES, analyze

SCRIPT = '''"""Shop helpers."""
import nauto
import nauto as na
from nauto import task as job

raise SystemExit("top-level code never runs during analysis")


@nauto.task
def buy(page: nauto.Page, sku: str, qty: int = 1, *, gift: bool = False) -> str:
    """Buy one item.

    Details."""


@na.task(retries=2, timeout=90, name="check-out")
async def checkout(page, **extra):
    pass


@job
def refund(page, order_id):
    pass


def helper(page):
    """Not a task."""


class NotATask:
    @nauto.task
    def method(self, page): ...
'''


def test_finds_tasks_and_their_inputs() -> None:
    info = analyze(SCRIPT, filename="shop.py")
    assert info.description == "Shop helpers."
    assert [task.name for task in info.tasks] == ["buy", "check-out", "refund"]
    buy, checkout, refund = info.tasks
    assert buy.description == "Buy one item."
    assert [(p.name, p.annotation, p.default, p.required) for p in buy.params] == [
        ("sku", "str", None, True),
        ("qty", "int", "1", False),
        ("gift", "bool", "False", False),
    ]
    assert (checkout.function, checkout.is_async, checkout.retries, checkout.timeout) == (
        "checkout",
        True,
        2,
        90.0,
    )
    assert checkout.accepts_any
    assert refund.params[0].name == "order_id"
    assert info.task("refund") is refund
    assert buy.to_dict()["params"][1] == {
        "name": "qty",
        "annotation": "int",
        "default": "1",
        "required": False,
    }


def test_choosing_a_task() -> None:
    info = analyze(SCRIPT)
    with pytest.raises(ScriptError, match="several tasks"):
        info.task()
    with pytest.raises(ScriptError, match="no task named 'nope'"):
        info.task("nope")
    with pytest.raises(ScriptError, match="defines no task"):
        analyze("x = 1\n").task()


def test_input_checks() -> None:
    buy = analyze(SCRIPT).task("buy")
    buy.check_inputs({"sku"})
    buy.check_inputs(set(), rows=[{"sku"}, {"sku", "qty"}])
    with pytest.raises(ScriptError, match="needs a value for sku"):
        buy.check_inputs(set(), rows=[{"sku"}, {"qty"}])
    with pytest.raises(ScriptError, match="no input named 'colour'"):
        buy.check_inputs({"sku", "colour"})
    analyze(SCRIPT).task("check-out").check_inputs({"anything"})


@pytest.mark.parametrize(
    ("source", "message", "line"),
    [
        ("@nauto.task\ndef t(:\n", "invalid syntax", 2),
        ("import nauto\n@nauto.task\ndef t():\n    pass\n", "first parameter receives the page", 3),
        ("import nauto\n@nauto.task\ndef t(page, *rest):\n    pass\n", "*args is not allowed", 3),
        ("import nauto\n@nauto.task(retries=n)\ndef t(page):\n    pass\n", "literal value", 2),
        ("import nauto\n@nauto.task(retries='2')\ndef t(page):\n    pass\n", "wrong type", 2),
        ("import nauto\n@nauto.task(colour=1)\ndef t(page):\n    pass\n", "unknown task option", 2),
        ("import nauto\n@nauto.task(2)\ndef t(page):\n    pass\n", "passed by name", 2),
        (
            "import nauto\n@nauto.task\ndef t(page): ...\n"
            "@nauto.task(name='t')\ndef u(page): ...\n",
            "two tasks are named 't'",
            5,
        ),
    ],
)
def test_errors_point_at_the_line(source: str, message: str, line: int) -> None:
    with pytest.raises(ParseError, match=re.escape(message)) as caught:
        analyze(source, filename="bad.py")
    assert caught.value.line == line
    assert caught.value.source == "bad.py"


def test_hostile_input_is_rejected_cleanly() -> None:
    with pytest.raises(ParseError, match="larger than"):
        analyze("#" * (MAX_SOURCE_BYTES + 1))
    deep = "x = " + "(" * 10_000 + ")" * 10_000
    with pytest.raises(ParseError):
        analyze(deep)


def test_unrelated_decorators_and_shadowed_names_are_ignored() -> None:
    source = (
        "import other as nauto\nfrom tasks import task\n"
        "@nauto.task\ndef a(page): ...\n@task\ndef b(page): ...\n"
    )
    assert analyze(source).tasks == ()
