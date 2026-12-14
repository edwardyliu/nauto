"""v1 journal compatibility."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import nauto
from nauto.core.errors import ParseError
from nauto.workflows import ir

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "legacy"


@pytest.mark.parametrize(
    "name",
    sorted(p.name for p in FIXTURES.glob("*.json") if p.name != "test_printf.json"),
)
def test_every_bundled_v1_journal_converts(name: str) -> None:
    (workflow,) = nauto.load(FIXTURES / name)
    raw = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert workflow.name == raw["name"]
    assert workflow.env == raw["env"]
    assert workflow.steps


def test_unsupported_placeholders_explain_the_migration() -> None:
    with pytest.raises(ParseError, match=r"'\$\{@\}' has no v2 equivalent"):
        nauto.load(FIXTURES / "test_printf.json")


def legacy(*commands: object) -> ir.Workflow:
    document = json.dumps({"name": "n", "env": "E", "commands": list(commands)})
    (workflow,) = nauto.loads(document, format="json")
    return workflow


def test_dynamic_templates_become_extract_steps() -> None:
    workflow = legacy(
        ["DGET", "https://x.example/?q=${orderId}"],
        ["PRINTF", "id: ${//li[@id='a']/cite} all: ${@//li} user: ${usrId} first: ${1}"],
    )
    assert workflow.steps == (
        ir.Goto(url="https://x.example/?q=${orderId}"),
        ir.Extract(selector="xpath=//li[@id='a']/cite", into="_find1"),
        ir.Extract(selector="xpath=//li", into="_find2", all=True),
        ir.Log(
            message="id: ${_find1} all: ${_find2} user: ${usrId} first: ${_out1}",
            into="_out1",
        ),
    )


def test_output_zero_refers_to_env_and_name() -> None:
    workflow = legacy(["PRINTF", "${0}"])
    assert workflow.steps[0] == ir.SetVariable(name="_out0", value="E,n")


def test_keys_and_mouse_commands() -> None:
    workflow = legacy(
        ["SEND_KEYS", {"target": "//input", "argv": ["ab${ENTER}c", ["KEY_DOWN", "${SHIFT}x"]]}],
        ["CLICK"],
        ["CONTEXT_CLICK", "//div"],
        ["DRAG_AND_DROP", {"target": "//a", "argv": "//b"}],
        ["DRAG_AND_DROP_BY_OFFSET", {"target": "//a", "argv": [10, 20]}],
        ["MOVE_TO_ELEMENT_WITH_OFFSET", {"target": "//a", "argv": [1, 2]}],
        ["PAUSE", 1.5],
        ["REFRESH"],
        ["SNAP"],
    )
    assert workflow.steps == (
        ir.TypeText(selector="xpath=//input", text="ab"),
        ir.Press(selector="xpath=//input", key="Enter"),
        ir.TypeText(selector="xpath=//input", text="c"),
        ir.KeyDown(key="Shift"),
        ir.KeyDown(key="x"),
        ir.MouseDown(),
        ir.MouseUp(),
        ir.Click(selector="xpath=//div", button="right"),
        ir.DragAndDrop(source="xpath=//a", target="xpath=//b"),
        ir.Drag(selector="xpath=//a", dx=10, dy=20),
        ir.Hover(selector="xpath=//a", x=1, y=2),
        ir.Sleep(seconds=1.5),
        ir.Reload(),
        ir.Snapshot(),
    )


def test_waits() -> None:
    workflow = legacy(
        ["WAIT", {"target": "//a", "argv": ["UNTIL", "PRESENCE_OF_ELEMENT_LOCATED"]}],
        ["WAIT", {"target": "//a", "argv": ["UNTIL_NOT", "VISIBILITY_OF_ELEMENT_LOCATED"]}],
        ["WAIT", {"target": "Shop", "argv": ["UNTIL", "TITLE_CONTAINS"]}],
        ["WAIT", {"target": "/cart", "argv": ["UNTIL", "URL_CONTAINS"]}],
    )
    assert workflow.steps == (
        ir.WaitFor(selector="xpath=//a", state="attached"),
        ir.WaitFor(selector="xpath=//a", state="hidden"),
        ir.AssertTitle(title="Shop"),
        ir.AssertUrl(url="*/cart*"),
    )


def test_literal_dollars_are_not_templates() -> None:
    workflow = legacy(["GET", "https://x.example/${literal}"], ["SEND_KEYS", {"argv": "$5"}])
    rendered = nauto.workflows.template.render_step(workflow.steps[0], {})
    assert isinstance(rendered, ir.Goto)
    assert rendered.url == "https://x.example/${literal}"


@pytest.mark.parametrize(
    ("command", "message"),
    [
        (["MOVE_BY_OFFSET", {"argv": [1, 2]}], "use mouse_move"),
        (["WAIT", {"target": "x", "argv": ["UNTIL", "URL_MATCHES"]}], "no v2 equivalent"),
        (["SEND_KEYS", {"argv": "${NOPE}"}], "unsupported v1 special key"),
        (["EXEC", "rm -rf /"], "unknown v1 command 'EXEC'"),
        (["__init__"], "unknown v1 command"),
        (["DRAG_AND_DROP_BY_OFFSET", {"target": "//a", "argv": [1]}], "x_offset, y_offset"),
        ("GET", "a v1 command looks like"),
    ],
)
def test_conversion_errors(command: object, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        legacy(command)
