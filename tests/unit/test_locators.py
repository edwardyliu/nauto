"""Locators: parsing selector strings, refining them, describing them."""

from __future__ import annotations

import pytest

from nauto.core.locators import (
    Css,
    Engine,
    Frame,
    HasText,
    Locator,
    Nth,
    Role,
    Text,
    XPath,
    is_plain_css,
)


@pytest.mark.parametrize(
    ("selector", "parts"),
    [
        ("#id > a", (Css("#id > a"),)),
        ("input[name=q]", (Css("input[name=q]"),)),
        ("//div[@id='a']", (XPath("//div[@id='a']"),)),
        ("/html/body", (XPath("/html/body"),)),
        ("(//a)[2]", (XPath("(//a)[2]"),)),
        ("../p", (XPath("../p"),)),
        ("xpath=//a", (XPath("//a"),)),
        ("css=div.x", (Css("div.x"),)),
        ("text=Sign in", (Engine("text", "Sign in"),)),
        ('"Sign in"', (Engine("text", '"Sign in"'),)),
        ('role=button[name="Save"]', (Engine("role", 'button[name="Save"]'),)),
        ("data-testid=go", (Engine("data-testid", "go"),)),
        (".card >> text=Buy", (Css(".card"), Engine("text", "Buy"))),
        ("li >> nth=-1", (Css("li"), Nth(-1))),
        ('a[title=">>"] >> b', (Css('a[title=">>"]'), Css("b"))),
        ("div:has(> span) >> p", (Css("div:has(> span)"), Css("p"))),
    ],
)
def test_parse(selector: str, parts: tuple[object, ...]) -> None:
    assert Locator.parse(selector).parts == parts


@pytest.mark.parametrize("selector", ["", "   ", "a >> ", ">> a", "li >> nth=x"])
def test_parse_rejects_broken_selectors(selector: str) -> None:
    with pytest.raises(ValueError, match=r"selector|nth"):
        Locator.parse(selector)


def test_refining_and_describing() -> None:
    card = Locator.parse(".card")
    assert card.find("h2").parts == (Css(".card"), Css("h2"))
    assert card.first.parts[-1] == Nth(0)
    assert card.last.parts[-1] == Nth(-1)
    assert card.nth(2).is_single
    assert not card.is_single
    assert card.has_text("Tea").parts[-1] == HasText("Tea")
    frame = Locator.parse("iframe#pay").frame()
    assert frame.enters_frame
    assert frame.find("#card").parts == (Css("iframe#pay"), Frame(), Css("#card"))
    role = Locator.role("button", name="Save")
    assert role.parts == (Role("button", "Save"),)
    assert role.describe() == "role=button[name='Save']"
    assert Locator.text("Hi", exact=True).parts == (Text("Hi", exact=True),)
    assert str(card.find("h2").first) == ".card >> h2 >> nth=0"


def test_locators_are_values() -> None:
    assert Locator.parse("#a") == Locator.css("#a")
    assert hash(Locator.parse("#a >> nth=0")) == hash(Locator.css("#a").first)
    with pytest.raises(ValueError, match="at least one part"):
        Locator(())


def test_plain_css_detection() -> None:
    assert is_plain_css("#id > a")
    assert not is_plain_css("//a")
    assert not is_plain_css("text=x")
    assert not is_plain_css('"quoted"')
