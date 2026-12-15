"""Browser specs: which browser to run, and through which driver.

A :class:`BrowserSpec` is written as a short name, optionally with ``@driver``::

    chromium    chrome    chrome-beta    msedge (or edge)    firefox    webkit
    safari      firefox@webdriver        chrome@playwright

``chromium:/opt/brave/brave`` (another browser of a family, by its executable), or built
in full (``BrowserSpec(browser="chromium", executable="/opt/brave/brave")``).
The ``playwright`` driver runs Chromium-based browsers (bundled Chromium, or installed
Chrome and Edge through ``channel``), Playwright's Firefox build and WebKit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from nauto.core.errors import ConfigError

__all__ = ["DEFAULT_DRIVER", "BrowserFamily", "BrowserSpec"]

BrowserFamily = Literal["chromium", "firefox", "webkit", "safari"]
DEFAULT_DRIVER: Final = "playwright"

_CHANNELS: Final = (
    "chrome",
    "chrome-beta",
    "chrome-dev",
    "chrome-canary",
    "msedge",
    "msedge-beta",
    "msedge-dev",
    "msedge-canary",
)
_ALIASES: Final = {"edge": "msedge"}


class BrowserSpec(BaseModel):
    """Which browser to run: its ``browser`` family, an installed ``channel`` or an
    ``executable``, and the ``driver`` that controls it."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    browser: BrowserFamily = "chromium"
    """Browser family: chromium, firefox, webkit or safari."""
    channel: str | None = None
    """An installed Chromium-based browser: chrome, msedge, chrome-beta ..."""
    executable: Path | None = None
    """Path of a browser executable to launch instead of the default one."""
    driver: str = DEFAULT_DRIVER
    """The driver that controls the browser (``playwright``)."""

    @classmethod
    def parse(cls, text: str) -> BrowserSpec:
        """A spec from its short name: ``chrome``, ``firefox``, ``msedge@playwright`` ..."""
        body, _, driver = text.strip().partition("@")
        family, colon, executable = body.partition(":")
        if colon and family.lower() in ("chromium", "firefox", "webkit") and executable:
            spec = cls(browser=family.lower(), executable=Path(executable))
            return spec.model_copy(update={"driver": driver.strip().lower()}) if driver else spec
        name = _ALIASES.get(body.lower(), body.lower())
        driver = driver.lower()
        if not name:
            raise ConfigError(f"invalid browser {text!r}: no browser name")
        driver = driver.strip() or None  # type: ignore[assignment]
        if name in ("chromium", "firefox", "webkit"):
            spec = cls(browser=name)
        elif name in _CHANNELS:
            spec = cls(browser="chromium", channel=name)
        elif name == "safari":
            spec = cls(browser="safari", driver="webdriver")
        else:
            known = ", ".join(("chromium", *_CHANNELS, "edge", "firefox", "webkit", "safari"))
            raise ConfigError(f"unknown browser {text!r}; use one of: {known}")
        return spec.model_copy(update={"driver": driver}) if driver else spec

    @property
    def name(self) -> str:
        """The short name of this spec (``chrome``, ``firefox@webdriver`` ...)."""
        base = self.channel or self.browser
        if self.executable is not None:
            base = f"{base}:{self.executable.name}"
        return base if self.driver == DEFAULT_DRIVER else f"{base}@{self.driver}"

    def __str__(self) -> str:
        return self.name
