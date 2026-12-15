"""Recorded actions as code and as workflows."""

from __future__ import annotations

import json
import re

import pytest

from nauto.api.recording import ElementArg, RecordedAction, locator_code, render, selector_string
from nauto.core.errors import ScriptError
from nauto.core.locators import Locator
from nauto.scripting.analyze import analyze
from nauto.workflows.parsers import loads


def test_locators_as_code() -> None:
    assert locator_code(Locator.role("button", name="Save", exact=True)) == (
        "page.get_by_role('button', name='Save', exact=True)"
    )
    assert locator_code(Locator.parse(".card >> h2").first) == "page.find('.card').find('h2').first"
    framed = Locator.parse("#pay").frame().find(Locator.label("Card"))
    assert locator_code(framed) == "page.frame('#pay').get_by_label('Card')"
    assert locator_code(Locator.parse("li").has_text("Tea").nth(2)) == (
        "page.find('li').filter(has_text='Tea').nth(2)"
    )
    with pytest.raises(ScriptError, match="resolved"):
        locator_code(Locator.parse("ref=e3"))


def test_selector_strings() -> None:
    assert (
        selector_string(Locator.role("button", name="Go", exact=True)) == 'role=button[name="Go"s]'
    )
    assert selector_string(Locator.test_id("x").first) == '[data-testid="x"] >> nth=0'
    assert selector_string(Locator.label("Name")) is None


ACTIONS = [
    RecordedAction("page", "goto", ("https://shop.test/",)),
    RecordedAction(
        "page.get_by_label('Email', exact=True)",
        "fill",
        ("***",),
        locator=Locator.label("Email", exact=True),
    ),
    RecordedAction("page", "assert_text", ("#total", re.compile("\\$\\d+"))),
]


def test_python_and_pytest() -> None:
    script = render(ACTIONS, "python", name="Buy a teapot!")
    assert "def buy_a_teapot(page: nauto.Page) -> None:" in script
    assert "import re" in script
    assert "page.get_by_label('Email', exact=True).fill('***')" in script
    assert analyze(script).tasks[0].name == "buy_a_teapot"
    test = render(ACTIONS, "pytest", name="buy")
    assert "def test_buy(page: Page) -> None:" in test
    compile(test, "test_buy.py", "exec")


def test_workflows() -> None:
    actions = [
        RecordedAction("page", "goto", ("https://shop.test/",)),
        RecordedAction("page", "click", ("#buy",), {"button": "right"}),
        RecordedAction(
            "page.get_by_role('combobox', name='Size', exact=True)",
            "select",
            (),
            {"value": ["L"]},
            locator=Locator.role("combobox", name="Size", exact=True),
        ),
        RecordedAction(
            "page.find('#card')",
            "drag_to",
            (ElementArg("page.find('#done')", Locator.parse("#done")),),
            locator=Locator.parse("#card"),
        ),
        RecordedAction("page", "set_checked", ("#agree", False)),
    ]
    document = render(actions, "json", name="shop")
    steps = json.loads(document)["steps"]
    assert [step["action"] for step in steps] == [
        "goto",
        "click",
        "select",
        "drag_and_drop",
        "uncheck",
    ]
    assert steps[2]["selector"] == 'role=combobox[name="Size"s]'
    (workflow,) = loads(document, format="json")
    assert len(workflow.steps) == 5
    with pytest.raises(ScriptError, match="cannot be written as a workflow"):
        render(ACTIONS, "json")
