"""The WebDriver driver's pure parts: keys, values, locator translation, launch settings."""

from __future__ import annotations

import math

import pytest

from nauto.core.capabilities import Capability
from nauto.core.errors import BrowserLaunchError, ConfigError, UnsupportedError
from nauto.core.locators import Locator
from nauto.core.options import LaunchOptions, ProxySettings
from nauto.core.specs import BrowserSpec
from nauto.drivers.webdriver import WebDriverDriver
from nauto.drivers.webdriver import launch as launching
from nauto.drivers.webdriver.driver import _segments
from nauto.drivers.webdriver.protocol import deserialize, key_actions, resource_type, serialize


def test_key_chords() -> None:
    assert key_actions("Enter") == [
        {"type": "keyDown", "value": ""},
        {"type": "keyUp", "value": ""},
    ]
    shift_h = key_actions("Shift+KeyH")
    assert [action["value"] for action in shift_h] == ["", "H", "H", ""]
    assert key_actions("ControlOrMeta+a", mac=True)[0]["value"] == ""
    assert key_actions("Control+a")[0]["value"] == ""
    with pytest.raises(ValueError, match="not a modifier"):
        key_actions("a+b")
    with pytest.raises(ValueError, match="unknown key"):
        key_actions("Hyper")


def test_values_round_trip() -> None:
    sent = serialize({"a": [1, "two", None, True], "n": math.inf})
    assert sent["type"] == "object"
    assert serialize({"sharedId": "x"}) == {"sharedId": "x"}
    remote = {
        "type": "object",
        "value": [
            ["a", {"type": "array", "value": [{"type": "number", "value": 1}, {"type": "null"}]}],
            ["w", {"type": "window", "value": {"context": "ctx-1"}}],
            ["n", {"type": "number", "value": "NaN"}],
            ["el", {"type": "node", "sharedId": "s"}],
        ],
    }
    value = deserialize(remote)
    assert value["a"] == [1, None]
    assert value["w"] == "ctx-1"
    assert math.isnan(value["n"])
    assert value["el"] is None
    with pytest.raises(TypeError):
        serialize(object())


def test_resource_types() -> None:
    assert resource_type({"destination": "style"}) == "stylesheet"
    assert resource_type({"destination": "", "initiatorType": "fetch"}) == "fetch"
    assert resource_type({}) == "other"


def test_locators_become_engine_parts() -> None:
    locator = (
        Locator.parse("iframe#pay >> nth=0")
        .frame()
        .find('text="Pay now" >> role=button[name="Go"]')
    )
    outer, inner = _segments(locator)
    assert outer == [{"kind": "css", "value": "iframe#pay"}, {"kind": "nth", "index": 0}]
    assert inner[0] == {"kind": "text", "value": "Pay now", "exact": True}
    assert inner[1]["kind"] == "role"
    assert inner[1]["name"] == "Go"
    assert _segments(Locator.parse("text=/sh.p/i"))[0][0]["value"] == {
        "regex": "sh.p",
        "flags": "i",
    }
    assert _segments(Locator.test_id("go"))[0] == [
        {"kind": "attr", "name": "data-testid", "value": "go"}
    ]
    with pytest.raises(UnsupportedError, match="Playwright"):
        _segments(Locator.parse("react=App"))
    with pytest.raises(ConfigError, match="ending with frame"):
        _segments(Locator.parse("iframe").frame())


def test_capabilities() -> None:
    driver = WebDriverDriver()
    firefox = driver.capabilities(BrowserSpec.parse("firefox@webdriver"))
    assert Capability.EGRESS_PROXY in firefox
    assert Capability.TRACING not in firefox
    assert Capability.DOWNLOADS not in firefox
    assert Capability.EGRESS_PROXY not in driver.capabilities(BrowserSpec.parse("safari"))


def test_firefox_proxy_preferences() -> None:
    prefs = launching._proxy_prefs(ProxySettings(server="http://127.0.0.1:9", enforce=True))
    assert prefs["network.proxy.http"] == "127.0.0.1"
    assert prefs["network.proxy.ssl_port"] == 9
    assert prefs["network.proxy.allow_hijacking_localhost"] is True
    socks = launching._proxy_prefs(ProxySettings(server="socks5://proxy:1080"))
    assert socks["network.proxy.socks_version"] == 5
    with pytest.raises(ConfigError, match="credentials"):
        launching._proxy_prefs(ProxySettings(server="http://h:1", username="u", password="p"))


def test_chromium_capabilities_for_driver_servers() -> None:
    options = LaunchOptions(
        headless=True, proxy=ProxySettings(server="http://127.0.0.1:9", enforce=True)
    )
    chrome = launching._capabilities(BrowserSpec.parse("chrome@webdriver"), options)
    assert chrome["webSocketUrl"] is True
    assert "--headless=new" in chrome["goog:chromeOptions"]["args"]
    assert "--proxy-bypass-list=<-loopback>" in chrome["goog:chromeOptions"]["args"]
    edge = launching._capabilities(BrowserSpec.parse("msedge@webdriver"), LaunchOptions())
    assert edge["browserName"] == "MicrosoftEdge"
    assert launching._capabilities(BrowserSpec.parse("safari"), LaunchOptions()) == {
        "webSocketUrl": True,
        "unhandledPromptBehavior": "ignore",
        "browserName": "safari",
    }


async def test_missing_browsers_and_drivers_say_what_to_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(BrowserLaunchError) as missing:
        await launching.launch(BrowserSpec.parse("chrome@webdriver"), LaunchOptions())
    assert missing.value.code == "BROWSER_NOT_INSTALLED"
    assert "chromedriver" in str(missing.value)
    with pytest.raises(ConfigError, match="Safari, not WebKit"):
        await launching.launch(BrowserSpec(browser="webkit", driver="webdriver"), LaunchOptions())
    gone = BrowserSpec.parse("firefox:/nowhere/firefox@webdriver")
    with pytest.raises(BrowserLaunchError):
        await launching.launch(gone, LaunchOptions())
