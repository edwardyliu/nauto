"""Browser drivers: adapters from the driver port (:mod:`nauto.drivers.base`) to a backend.

=============  ==================================================================
``playwright``  Chromium (bundled, or installed Chrome/Edge through ``channel``),
                Playwright's Firefox build and WebKit
``webdriver``   WebDriver BiDi: the installed Firefox directly; Chrome, Edge and Safari
                through their WebDriver servers (:mod:`nauto.drivers.webdriver`)
``fake``        In memory, no browser: for unit tests (:mod:`nauto.drivers.fake`)
=============  ==================================================================

:func:`get_driver` returns a driver by name; concrete drivers are imported only when
asked for, so importing nauto never imports a browser library it does not use.
"""

from __future__ import annotations

import importlib
from typing import Final

from nauto.core.errors import ConfigError
from nauto.drivers.base import Driver

__all__ = ["DRIVERS", "capability_matrix", "get_driver"]

DRIVERS: Final = {
    "playwright": ("nauto.drivers.playwright", "PlaywrightDriver"),
    "webdriver": ("nauto.drivers.webdriver", "WebDriverDriver"),
    "fake": ("nauto.drivers.fake", "FakeDriver"),
}
"""Driver name -> (module, class)."""
_PLANNED: Final = frozenset({"remote"})


def get_driver(name: str) -> Driver:
    """A new instance of the driver called ``name``."""
    target = DRIVERS.get(name)
    if target is None:
        if name in _PLANNED:
            raise ConfigError(
                f"the {name!r} driver is not available in this version of nauto",
                hint="use the 'playwright' driver (chromium, chrome, msedge, firefox, webkit)",
            )
        raise ConfigError(f"unknown driver {name!r}; available: {', '.join(DRIVERS)}")
    module, attribute = target
    driver: Driver = getattr(importlib.import_module(module), attribute)()
    return driver


MATRIX_BROWSERS: Final = (
    "chromium",
    "chrome",
    "msedge",
    "firefox",
    "webkit",
    "firefox@webdriver",
    "chrome@webdriver",
    "msedge@webdriver",
    "safari",
)


def capability_matrix(browsers: tuple[str, ...] = MATRIX_BROWSERS) -> str:
    """A Markdown table of what each browser's driver can do (``docs/BROWSERS.md``)."""
    from nauto.core.capabilities import Capability
    from nauto.core.specs import BrowserSpec

    specs = [BrowserSpec.parse(name) for name in browsers]
    rows = ["| Capability | " + " | ".join(f"`{spec.name}`" for spec in specs) + " |"]
    rows.append("|---|" + "---|" * len(specs))
    supported = [get_driver(spec.driver).capabilities(spec) for spec in specs]
    for capability in Capability:
        marks = ["yes" if capability in caps else "-" for caps in supported]
        rows.append(f"| `{capability.value}` | " + " | ".join(marks) + " |")
    return "\n".join(rows) + "\n"
