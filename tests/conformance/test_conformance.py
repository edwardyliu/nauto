"""One behaviour, every driver: these tests run in each browser of ``BROWSERS`` and must
pass identically (a driver without a capability skips the tests that need it)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import nauto
from nauto import Page, expect
from tests.conformance.conftest import BROWSERS

pytestmark = [pytest.mark.integration, pytest.mark.browsers(*BROWSERS)]


def test_navigation(page: Page) -> None:
    page.goto("/index.html")
    expect(page).to_have_title("nauto demo")
    page.click("#to-form")
    expect(page).to_have_url("*/form.html")
    page.back()
    expect(page).to_have_url("*/index.html")
    page.forward()
    expect(page).to_have_url("*/form.html")
    page.reload()
    assert page.title() == "Sign-up form"


def test_forms_and_keyboard(page: Page) -> None:
    page.goto("/form.html")
    page.fill("#name", "Ada")
    page.type("#email", "ada@example.com", delay=0)
    assert page.value("#email") == "ada@example.com"
    page.select("#country", label="Japan")
    assert page.value("#country") == "jp"
    page.check("#agree")
    assert page.is_checked("#agree")
    page.uncheck("#agree")
    assert not page.is_checked("#agree")
    page.press("#bio", "Shift+KeyH")
    page.type("#bio", "ello", delay=0)
    assert page.value("#bio") == "Hello"
    page.key_down("Shift")
    expect(page.find("#shift")).to_have_text("yes")
    page.key_up("Shift")
    page.clear("#name")
    assert page.value("#name") == ""
    page.fill_form({"#name": "Grace", "#country": "ca", "#agree": True}, submit="#submit")
    expect(page.find("#result")).to_have_text("Welcome, Grace! (Canada)")


def test_pointer(page: Page) -> None:
    page.goto("/mouse.html")
    page.click("#click-pad", modifiers=["Shift"])
    page.right_click("#right-pad")
    page.double_click("#double-pad")
    page.hover("#hover-pad")
    page.drag_to("#card", "#done")
    box = page.find("#press-pad").box()
    assert box is not None
    page.mouse_move(box["x"] + 10, box["y"] + 10)
    page.mouse_down()
    expect(page.find("#button-state")).to_contain_text("down")
    page.mouse_up()
    results = {
        name: page.text(f"#{name}")
        for name in ("clicks", "right-clicks", "double-clicks", "hovered", "modifiers", "dropped")
    }
    assert results == {
        "clicks": "1",
        "right-clicks": "1",
        "double-clicks": "1",
        "hovered": "yes",
        "modifiers": "shift",
        "dropped": "Write tests -> done",
    }


def test_events_and_javascript(page: Page) -> None:
    page.goto("/events.html")
    page.dispatch("#widget", "nauto:ping", "pong")
    expect(page.find("#custom")).to_have_text("ping pong")
    page.find("#field").fill("changed")
    page.find("#field").blur()
    expect(page.find("#changed")).to_have_text("yes")
    assert page.evaluate("x => x * 2", 21) == 42
    assert page.evaluate("document.title") == page.title()
    assert page.find("#field").evaluate("e => e.id") == "field"
    assert page.evaluate("() => ({a: [1, 'two', null], b: true})") == {
        "a": [1, "two", None],
        "b": True,
    }


def test_reading(page: Page) -> None:
    page.goto("/shop.html")
    assert page.texts(".product h2") == ["Teapot", "Kettle", "Mug"]
    assert page.count(".product") == 3
    assert page.attrs(".product", "data-sku") == ["A1", "B2", "C3"]
    assert page.table("#stock")[1] == {"Item": "Kettle", "Stock": "0", "Price": "$40.00"}
    assert page.links("#products a")[0]["text"] == "Details"
    assert page.extract({"title": "h1", "names": [".product h2"]}) == {
        "title": "Demo shop",
        "names": ["Teapot", "Kettle", "Mug"],
    }
    assert "<h2>Mug</h2>" in page.html("[data-sku=C3]")


def test_locators(page: Page) -> None:
    page.goto("/form.html")
    assert page.get_by_role("heading", name="Sign-up form").text() == "Sign-up form"
    assert page.get_by_role("button", name="Sign up").attr("id") == "submit"
    assert page.get_by_label("Email").attr("id") == "email"
    assert page.get_by_text("I agree to the terms").count("input") == 1
    assert page.find("//label[@for='name']").text() == "Name"
    assert page.find("#signup >> #email").attr("type") == "email"
    assert page.find("button").nth(1).attr("id") == "clear-form"
    assert page.find("button").last.attr("id") == "clear-form"
    assert page.find("button").filter(has_text="Reset").attr("id") == "clear-form"
    assert page.find("text=Sign up").attr("id") == "submit"
    assert page.find('role=button[name="Reset"]').attr("id") == "clear-form"


def test_errors_carry_codes(page: Page) -> None:
    page.goto("/form.html")
    with pytest.raises(nauto.ActionError) as ambiguous:
        page.click("button", timeout=1)
    assert ambiguous.value.code == "AMBIGUOUS_LOCATOR"
    assert ambiguous.value.details["count"] == 2
    with pytest.raises(nauto.TimeoutError) as missing:
        page.click("#missing", timeout=0.3)
    assert missing.value.code == "ELEMENT_NOT_FOUND"
    assert str(missing.value) == "click #missing: timed out after 0.3s"
    page.evaluate(
        "() => { const d = document.createElement('div'); d.id = 'veil';"
        " d.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.2)';"
        " document.body.append(d); }"
    )
    with pytest.raises(nauto.TimeoutError) as covered:
        page.click("#submit", timeout=0.5)
    assert covered.value.code == "ELEMENT_NOT_ACTIONABLE"
    assert "veil" in str(covered.value)
    with pytest.raises(nauto.CheckError):
        page.assert_text("h1", "Nope", timeout=0.3)


def test_waits(page: Page) -> None:
    page.goto("/waits.html")
    page.wait_for("#late")
    page.wait_for("#spinner", "detached")
    page.click("#load")
    page.wait_for_text("loaded")
    page.wait_until(lambda: page.count(".item") == 3, timeout=5)
    page.click("#go")
    page.wait_for_url("*?step=2")
    assert page.text("#data") == "loaded"


def test_frames_tabs_dialogs_and_uploads(page: Page, tmp_path: Path) -> None:
    page.goto("/shop.html")
    checkout = page.frame("#checkout")
    checkout.fill("#card", "4242 4242 4242 4242")
    checkout.click("#pay")
    expect(checkout.find("#paid")).to_have_text("paid with 4242")
    page.click("#open-help")
    help_page = page.browser.next_page()
    assert help_page.text("#help") == "How to shop"
    help_page.close()
    page.click("#coupon")  # dismissed by default
    expect(page.find("#code")).to_have_text("(cancelled)")
    page.on_dialog("accept", text="SAVE10")
    page.click("#coupon")
    expect(page.find("#code")).to_have_text("SAVE10")
    assert page.dialogs == ["Coupon code?", "Coupon code?"]
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for file in files:
        file.write_text(file.name, encoding="utf-8")
    page.upload("#upload", [str(file) for file in files])
    expect(page.find("#files")).to_have_text("a.txt, b.txt")


@pytest.mark.requires("network_intercept", "network_events")
def test_network(page: Page) -> None:
    page.goto("/shop.html")
    page.capture_responses("*/products.json*")
    page.click("#more")
    captured = page.wait_for_response("*/products.json*")
    assert captured.status == 200
    page.mock(
        "*/products.json*", json={"products": [{"sku": "Z9", "name": "Mocked", "price": "$1"}]}
    )
    page.click("#more")
    page.wait_for_text("Mocked")
    page.goto("/waits.html")
    page.block_urls("*/data.json")
    page.click("#load")
    page.wait(0.3)
    assert page.text("#data") == "none"


def test_sessions_cookies_and_tabs(browser: nauto.Browser, base_url: str) -> None:
    assert browser.cookies() == []
    page = browser.page
    page.goto("/set-cookie?value=abc")
    assert [cookie["name"] for cookie in browser.cookies()] == ["token"]
    browser.add_cookies([{"name": "flavour", "value": "mint", "url": base_url}])
    page.goto("/show-cookie")
    assert "flavour=mint" in page.text("#cookie")
    extra = browser.new_page()
    extra.goto("/index.html")
    assert len(browser.pages) == 2
    extra.close()
    browser.clear_cookies()
    assert browser.cookies() == []


@pytest.mark.requires("init_scripts")
def test_init_scripts_and_viewport(page: Page) -> None:
    page.browser.add_init_script("window.injected = 'yes'")
    page.set_viewport(500, 400)
    page.goto("/index.html")
    assert page.evaluate("window.injected") == "yes"
    assert page.evaluate("[innerWidth, innerHeight]") == [500, 400]


def test_screenshots(page: Page) -> None:
    page.goto("/index.html")
    assert page.screenshot("whole", full_page=True).read_bytes().startswith(b"\x89PNG")
    assert page.find("h1").screenshot("heading").read_bytes().startswith(b"\x89PNG")
    assert re.search(r"nauto demo", page.content())


@pytest.mark.requires("pdf")
def test_pdf(page: Page) -> None:
    page.goto("/index.html")
    assert page.pdf("home").read_bytes().startswith(b"%PDF")


def test_snapshot_refs_and_export(browser: nauto.Browser) -> None:
    browser.start_recording()
    page = browser.page
    page.goto("/form.html")
    snapshot = page.snapshot()
    assert 'heading "Sign-up form" [level=1]' in snapshot

    def ref(label: str) -> str:
        match = re.search(rf"{re.escape(label)}.*?\[ref=(e\d+)\]", snapshot)
        assert match is not None, label
        return match[1]

    page.ref(ref('textbox "Name"')).fill("Ada")
    page.ref(ref('combobox "Country"')).select("Japan")
    page.ref(ref('checkbox "I agree to the terms"')).check()
    page.ref(ref('button "Sign up"')).click()
    expect(page.find("#result")).to_have_text("Welcome, Ada! (Japan)")
    assert ref('textbox "Name"') in page.snapshot(), "refs survive new snapshots"
    script = browser.export("python")
    assert "page.get_by_role('textbox', name='Name', exact=True).fill('Ada')" in script
    assert "ref=" not in script
    workflow = browser.export("json")
    assert '"action": "check"' in workflow
