"""Example browser tests: each one runs in every ``--browser`` given to pytest."""

from __future__ import annotations

import pytest

import nauto
from nauto import Page, expect


def test_sign_up(page: Page) -> None:
    page.goto("/form.html")
    page.fill_form({"#name": "Ada Lovelace", "#country": "gb", "#agree": True}, submit="#submit")
    expect(page.find("#result")).to_have_text("Welcome, Ada Lovelace! (United Kingdom)")


def test_terms_must_be_accepted(page: Page) -> None:
    page.goto("/form.html")
    page.fill("#name", "Alan")
    page.click("#submit")
    expect(page.find("#result")).to_contain_text("accept the terms")


def test_shop_lists_three_products(page: Page) -> None:
    page.goto("/shop.html")
    expect(page).to_have_title("Demo shop")
    expect(page.find(".product")).to_have_count(3)
    assert page.texts(".product h2") == ["Teapot", "Kettle", "Mug"]
    # Selectors are strict: pick one element when several match.
    assert page.find(".product").filter(has_text="Mug").attr("data-sku") == "C3"


def test_navigation_between_pages(page: Page) -> None:
    page.goto("/index.html")
    page.click("#to-form")
    expect(page).to_have_url("*/form.html")
    expect(page.get_by_role("heading", name="Sign-up form")).to_be_visible()


@pytest.mark.requires("pdf")
def test_print_to_pdf(page: Page) -> None:
    page.goto("/index.html")
    assert page.pdf("home").read_bytes().startswith(b"%PDF")


@pytest.mark.only_browsers("chromium", "chrome", "msedge")
def test_chromium_only(page: Page) -> None:
    page.goto("/index.html")
    assert "Chrome" in page.evaluate("navigator.userAgent")


def test_sessions_are_isolated(browser: nauto.Browser) -> None:
    assert browser.cookies() == []
    second = browser.new_page()
    second.goto("/shop.html")
    assert len(browser.pages) == 2
