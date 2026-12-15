"""The WebDriver driver (:class:`WebDriverDriver`): browsers over the W3C WebDriver BiDi
protocol. Firefox is driven directly; Chrome, Edge and Safari through their WebDriver
servers on ``PATH``. Write specs as ``firefox@webdriver``, ``chrome@webdriver`` or
``safari``."""

from __future__ import annotations

from nauto.drivers.webdriver.driver import (
    BidiTarget,
    WebDriverBrowser,
    WebDriverContext,
    WebDriverDriver,
    WebDriverPage,
)

__all__ = ["BidiTarget", "WebDriverBrowser", "WebDriverContext", "WebDriverDriver", "WebDriverPage"]
