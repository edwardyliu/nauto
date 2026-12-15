"""Browser specs, capabilities, the driver registry, structured errors and the
translation of Playwright's errors."""

from __future__ import annotations

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

import nauto
from nauto import Job, Runner, RunnerConfig
from nauto.core.capabilities import Capabilities, Capability
from nauto.core.errors import (
    ActionError,
    CheckError,
    ConfigError,
    ErrorCode,
    ParseError,
    UnsupportedError,
)
from nauto.core.errors import TimeoutError as NautoTimeoutError
from nauto.core.options import LaunchOptions
from nauto.core.specs import BrowserSpec
from nauto.drivers import get_driver
from nauto.drivers.base import Driver
from nauto.drivers.fake import FakeDriver
from nauto.drivers.playwright import PlaywrightDriver
from nauto.drivers.playwright.errors import translate


# ---------------------------------------------------------------- specs
@pytest.mark.parametrize(
    ("text", "browser", "channel", "driver", "name"),
    [
        ("chromium", "chromium", None, "playwright", "chromium"),
        ("chrome", "chromium", "chrome", "playwright", "chrome"),
        ("Edge", "chromium", "msedge", "playwright", "msedge"),
        ("msedge-beta", "chromium", "msedge-beta", "playwright", "msedge-beta"),
        ("firefox", "firefox", None, "playwright", "firefox"),
        ("webkit", "webkit", None, "playwright", "webkit"),
        ("safari", "safari", None, "webdriver", "safari@webdriver"),
        ("firefox@webdriver", "firefox", None, "webdriver", "firefox@webdriver"),
    ],
)
def test_browser_specs(
    text: str, browser: str, channel: str | None, driver: str, name: str
) -> None:
    spec = BrowserSpec.parse(text)
    assert (spec.browser, spec.channel, spec.driver, spec.name) == (browser, channel, driver, name)


def test_unknown_browsers_list_the_known_ones() -> None:
    with pytest.raises(ConfigError, match="unknown browser 'netscape'; use one of: chromium"):
        BrowserSpec.parse("netscape")
    assert RunnerConfig(browser="chromium", channel="chrome").spec == BrowserSpec.parse("chrome")


# ---------------------------------------------------------------- drivers and capabilities
def test_driver_registry() -> None:
    assert isinstance(get_driver("playwright"), PlaywrightDriver)
    assert isinstance(get_driver("fake"), FakeDriver)
    assert get_driver("webdriver").name == "webdriver"
    with pytest.raises(ConfigError) as planned:
        get_driver("remote")
    assert planned.value.hint is not None
    with pytest.raises(ConfigError, match="unknown driver 'nope'"):
        get_driver("nope")


def test_drivers_satisfy_the_port() -> None:
    drivers: list[Driver] = [PlaywrightDriver(), FakeDriver()]
    assert [driver.name for driver in drivers] == ["playwright", "fake"]


def test_capabilities() -> None:
    driver = PlaywrightDriver()
    assert Capability.PDF in driver.capabilities(BrowserSpec.parse("chrome"))
    firefox = driver.capabilities(BrowserSpec.parse("firefox"))
    assert Capability.PDF not in firefox
    assert Capability.NETWORK_INTERCEPT in firefox
    with pytest.raises(UnsupportedError) as missing:
        firefox.require(Capability.PDF, "pdf()")
    error = missing.value
    assert error.code == ErrorCode.UNSUPPORTED
    assert error.details == {"capability": "pdf", "driver": "playwright", "browser": "firefox"}
    assert str(error).startswith("pdf() needs the 'pdf' capability")


class _NoPdf(FakeDriver):
    def capabilities(self, spec: BrowserSpec) -> Capabilities:
        return Capabilities("fake", spec.name, frozenset(Capability) - {Capability.PDF})


@nauto.task
def wants_pdf(page: nauto.Page) -> dict[str, object]:
    try:
        page.pdf()
    except nauto.UnsupportedError as exc:
        return exc.to_dict()
    return {}


async def test_the_api_checks_capabilities_before_calling_the_driver() -> None:
    driver = _NoPdf()
    config = RunnerConfig(screenshot_on_failure=False)
    report = await Runner(config, driver=driver).run([Job.of_task(wants_pdf)])
    assert report.value["code"] == "UNSUPPORTED"
    assert report.value["details"]["capability"] == "pdf"
    assert "pdf" not in driver.actions


async def test_safari_is_not_a_playwright_browser() -> None:
    launch = PlaywrightDriver().launch(BrowserSpec(browser="safari"), LaunchOptions())
    with pytest.raises(ConfigError, match="cannot drive Safari") as error:
        await launch
    assert error.value.hint is not None


# ---------------------------------------------------------------- structured errors
def test_errors_serialise_and_copy_with_their_code() -> None:
    error = NautoTimeoutError("timed out", code=ErrorCode.ELEMENT_NOT_FOUND, hint="check it")
    assert error.to_dict() == {
        "error": "TimeoutError",
        "code": "ELEMENT_NOT_FOUND",
        "message": "timed out",
        "hint": "check it",
        "details": {},
    }
    located = error.with_message("click #a: timed out")
    assert isinstance(located, NautoTimeoutError)
    assert isinstance(located, TimeoutError), "still a built-in TimeoutError"
    assert (str(located), located.code, located.hint) == (
        "click #a: timed out",
        error.code,
        "check it",
    )
    assert ActionError("x").code == "ACTION_FAILED"
    assert CheckError("x").code == "CHECK_FAILED"
    parsed = ParseError("bad", source="a.json", line=3)
    assert str(parsed) == "a.json:3: bad"
    assert parsed.to_dict()["details"] == {"source": "a.json", "line": 3}
    assert str(parsed.with_message("worse")) == "a.json:3: worse"


# ---------------------------------------------------------------- Playwright's errors
def test_missing_elements() -> None:
    error = translate(
        PlaywrightTimeoutError(
            "Locator.click: Timeout 300ms exceeded.\nCall log:\n"
            "  - waiting for locator('#missing')\n"
        )
    )
    assert isinstance(error, NautoTimeoutError)
    assert str(error) == "timed out after 0.3s"
    assert error.code == ErrorCode.ELEMENT_NOT_FOUND
    assert error.details == {"waiting_for": "waiting for locator('#missing')"}


def test_covered_elements() -> None:
    error = translate(
        PlaywrightTimeoutError(
            "Locator.click: Timeout 5000ms exceeded.\nCall log:\n"
            "  - waiting for locator('#save')\n"
            '  - locator resolved to <button id="save">Save</button>\n'
            "  - attempting click action\n"
            '  - <div class="modal">…</div> intercepts pointer events\n'
        )
    )
    assert isinstance(error, NautoTimeoutError)
    assert error.code == ErrorCode.ELEMENT_NOT_ACTIONABLE
    assert str(error).startswith('timed out after 5s: <div class="modal">')
    assert error.hint is not None
    assert "force=True" in error.hint


def test_ambiguous_locators() -> None:
    error = translate(
        PlaywrightError(
            "Locator.click: Error: strict mode violation: locator('li') resolved to 3 elements:\n"
            '    1) <li>Tea</li> aka get_by_text("Tea")\n'
            '    2) <li>Mug</li> aka get_by_text("Mug")\n'
            '    3) <li>Pot</li> aka get_by_text("Pot")\n'
        )
    )
    assert isinstance(error, ActionError)
    assert error.code == ErrorCode.AMBIGUOUS_LOCATOR
    assert str(error) == "matches 3 elements, but this needs exactly one"
    assert error.details["count"] == 3
    assert error.details["candidates"][0] == '<li>Tea</li> aka get_by_text("Tea")'


def test_network_and_closed_pages() -> None:
    refused = translate(PlaywrightError("Page.goto: net::ERR_CONNECTION_REFUSED at http://x/"))
    assert isinstance(refused, ActionError)
    assert refused.code == ErrorCode.NAVIGATION_FAILED
    assert refused.hint is not None
    assert "server running" in refused.hint
    closed = translate(
        PlaywrightError("Page.title: Target page, context or browser has been closed")
    )
    assert isinstance(closed, ActionError)
    assert closed.code == ErrorCode.PAGE_CLOSED


def test_failed_expectations_become_check_errors() -> None:
    error = translate(
        AssertionError(
            "Locator expected to contain text 'never'\nActual value: Welcome\nCall log:\n  - x\n"
        )
    )
    assert isinstance(error, CheckError)
    assert str(error) == "expected to contain text 'never' | Actual value: Welcome"
    other = ValueError("not ours")
    assert translate(other) is other
