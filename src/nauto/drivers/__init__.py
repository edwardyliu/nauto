"""Browser drivers: adapters from the driver port (:mod:`nauto.drivers.base`) to a backend.

=============  ==================================================================
``playwright``  Chromium (bundled, or installed Chrome/Edge through ``channel``),
                Playwright's Firefox build and WebKit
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

__all__ = ["DRIVERS", "get_driver"]

DRIVERS: Final = {
    "playwright": ("nauto.drivers.playwright", "PlaywrightDriver"),
    "fake": ("nauto.drivers.fake", "FakeDriver"),
}
"""Driver name -> (module, class)."""
_PLANNED: Final = frozenset({"webdriver", "remote"})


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
