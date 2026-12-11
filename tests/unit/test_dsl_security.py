"""The DSL must never execute code, whatever the input.

Every snippet below is valid Python that would do something dangerous (or escape the
language) if it were executed by Python. The compiler must reject all of them, and none
may have side effects.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

import nauto
from nauto.errors import ParseError
from nauto.parsers import Limits

MALICIOUS = [
    # imports and dynamic code
    "import os",
    "from os import system",
    "__import__('os').system('echo pwned')",
    "eval('1+1')",
    "exec('x=1')",
    "compile('1', 'f', 'eval')",
    "open('pwned.txt', 'w').write('x')",
    "getattr(click, '__globals__')",
    "globals()",
    "locals()",
    "vars()",
    "dir()",
    "type(1)",
    "breakpoint()",
    "input()",
    "exit()",
    "help()",
    # attribute / dunder escapes
    "click.__class__",
    "().__class__.__bases__[0].__subclasses__()",
    "x = [].__class__",
    "x = ''.__class__.__mro__",
    "x = 'a'.__len__()",
    "x = 'a'.upper.__globals__",
    "x = [].append.__self__",
    "x = len.__self__",
    "x = (1).real",
    "x = str.join(',', ['a'])",
    "x = {}.__class__",
    "goto(__builtins__)",
    "goto(__name__)",
    "__builtins__ = 1",
    "def __init__():\n    pass",
    # format-string tricks
    "x = '{0.__class__}'.format(1)",
    "x = '{x}'.format_map({'x': 1})",
    "x = '%s' % 'a'",
    "log(f'{1:{\"9\" * 9}}')",
    "log(f'{\"a\":>99999}')",
    # unsupported or dangerous statements
    "class C:\n    pass",
    "async def f():\n    pass",
    "try:\n    click('#a')\nexcept Exception:\n    pass",
    "global x",
    "del x",
    "raise SystemExit",
    "with open('/etc/passwd') as f:\n    log(f)",
    "f = lambda: 1",
    "log(x := 'a')",
    "match x:\n    case _:\n        pass",
    "x = yield 1",
    "x = {1, 2}",
    "x = {i for i in 'ab'}",
    "log(b'bytes')",
    "log(1j)",
    "log(...)",
    "click(**{'selector': '#a', '__class__': 1})",
]


@pytest.mark.parametrize("source", MALICIOUS)
def test_malicious_input_is_rejected(source: str) -> None:
    with pytest.raises(ParseError):
        nauto.loads(source, format="dsl")


def test_nothing_is_executed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for source in MALICIOUS:
        with pytest.raises(ParseError):
            nauto.loads(source, format="dsl")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("for i in range(10**9):\n    reload()", "range\\(\\) is too large"),
        ("for i in range(1000000):\n    reload()", "range\\(\\) is too large"),
        ("for i in range(500):\n    for j in range(500):\n        pass", "loops run more than"),
        ("while True:\n    pass", "loops run more than"),
        ("s = 'aaaaaaaaaa'\n" + "s = s + s\n" * 14 + "log(s)", "string longer than"),
        ("s = 'ab'\nfor i in range(20):\n    s = s + s", "string longer than"),
        ("x = [0]\nfor i in range(20):\n    x = x + x", "collection larger than"),
        ("x = 'a' * 10 ** 9", "repetition is too large"),
        ("x = 10 ** 100", "number is too large"),
        ("log(999999 * 999999 * 999999)", "number is too large"),
        ("x = [[]] * 100000", "repetition is too large"),
        ("x = [i for i in range(10000) for j in range(10000)]", "loops run more than|larger than"),
        ("def f():\n    f()\nf()", "nested more than"),
        ("def f(n):\n    f(n)\n    f(n)\nf(0)", "nested more than|too much work"),
        (
            "def f(n):\n    if n == 0:\n        return 0\n    return f(n - 1) + f(n - 1)\nf(30)",
            "too much work",
        ),
        ("log(" + "[" * 70 + "]" * 70 + ")", "nested too deeply|cannot parse"),
        ("log(" + "(" * 300 + "1" + ")" * 300 + ")", "syntax error|cannot parse"),
        ("x = int('9' * 100)", "too long"),
        ("reload()\x00", "NUL"),
    ],
)
def test_resource_limits(source: str, message: str) -> None:
    started = time.perf_counter()
    with pytest.raises(ParseError, match=message):
        nauto.loads(source, format="dsl")
    assert time.perf_counter() - started < 5, "limits must stop work early"


def test_step_limit_counts_unrolled_steps() -> None:
    source = "for i in range(50):\n    reload()"
    with pytest.raises(ParseError, match="more than 20 steps"):
        nauto.loads(source, format="dsl", limits=Limits(max_steps=20))
    assert len(nauto.loads(source, format="dsl")[0].steps) == 50


def test_operation_budget_is_configurable() -> None:
    source = "n = 0\nfor i in range(1000):\n    n += 1\nreload()"
    with pytest.raises(ParseError, match="too much work"):
        nauto.loads(source, format="dsl", limits=Limits(max_operations=500))
    assert nauto.loads(source, format="dsl")[0].steps
