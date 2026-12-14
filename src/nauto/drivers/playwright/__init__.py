"""The Playwright driver (:class:`PlaywrightDriver`). The only part of nauto that imports
Playwright."""

from __future__ import annotations

from nauto.drivers.playwright.driver import (
    PlaywrightBrowser,
    PlaywrightContext,
    PlaywrightDriver,
    PlaywrightPage,
    compile_locator,
)

__all__ = [
    "PlaywrightBrowser",
    "PlaywrightContext",
    "PlaywrightDriver",
    "PlaywrightPage",
    "compile_locator",
]
