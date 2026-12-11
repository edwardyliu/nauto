"""The DSL must never execute code, whatever the input.

Every snippet below is valid Python that would do something dangerous if it were
executed. The compiler must reject all of them, and none may have side effects.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

import nauto
from nauto.errors import ParseError
from nauto.parsers import Limits

MALICIOUS = [
    "import os",
    "from os import system",
    "__import__('os').system('echo pwned')",
    "eval('1+1')",
    "exec('x=1')",
    "compile('1', 'f', 'eval')",
    "open('pwned.txt', 'w').write('x')",
    "getattr(click, '__globals__')",
    "globals()",
    "breakpoint()",
    "click.__class__",
    "().__class__.__bases__[0].__subclasses__()",
    "x = [].__class__",
    "goto(__builtins__)",
    "goto(__name__)",
    "log({'a': 1}['a'])",
    "f = lambda: 1",
    "log([x for x in 'ab'])",
    "log({x: 1 for x in 'ab'})",
    "log((x for x in 'ab'))",
    "def f():\n    pass",
    "class C:\n    pass",
    "@decorator\ndef f():\n    pass",
    "async def f():\n    pass",
    "while True:\n    click('#a')",
    "if True:\n    click('#a')",
    "try:\n    click('#a')\nexcept Exception:\n    pass",
    "assert False",
    "global x",
    "del x",
    "raise SystemExit",
    "with open('/etc/passwd') as f:\n    log(f)",
    "click(*['#a'])",
    "click(**{'selector': '#a'})",
    "log(x := 'a')",
    "match x:\n    case _:\n        pass",
    "log(1 if True else 2)",
    "log(not True)",
    "log(1 < 2)",
    "log(2 ** 3)",
    "log(b'bytes')",
    "log(1j)",
    "log(...)",
    "log({1, 2})",
    "log('%s' % 'x')",
    "log(f'{x!r}')",
    "log(f'{1:>{10}}')",
    "x = yield 1",
    "x: int = 1",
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
        ("for i in range(10**9):\n    reload()", "only \\+, - and \\*"),
        ("for i in range(1000000):\n    reload()", "range\\(\\) is too large"),
        ("for i in range(500):\n    for j in range(500):\n        pass", "loops run more than"),
        ("s = 'aaaaaaaaaa'\n" + "s = s + s\n" * 14 + "log(s)", "string longer than"),
        ("log(999999 * 999999 * 999999)", "number is too large"),
        ("log(" + "[" * 60 + "]" * 60 + ")", "nested too deeply"),
        ("log(" + "(" * 300 + "1" + ")" * 300 + ")", "syntax error|cannot parse"),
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
