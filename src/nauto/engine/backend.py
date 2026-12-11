"""Ports between the engine and a browser implementation.

The executor and runner only talk to these protocols; :mod:`nauto.engine.playwright_backend`
implements them with Playwright, and the test-suite implements them with fakes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, TypeVar

from nauto.ir import Step

__all__ = ["Backend", "BrowserHandle", "DriverOutput", "PageDriver", "Session"]


@dataclass(frozen=True, slots=True)
class DriverOutput:
    """What a browser step produced, if anything."""

    value: str | None = None
    """Text for ``extract``."""
    data: bytes | None = None
    """Bytes for ``snapshot`` (UTF-8 HTML) and ``screenshot`` (PNG)."""
    name_hint: str | None = None
    """Suggested artifact name (the page title for snapshots)."""


class PageDriver(Protocol):
    """Performs browser steps on one page."""

    async def run(self, step: Step, *, timeout_ms: float) -> DriverOutput | None:
        """Perform ``step`` (already rendered and policy-checked)."""
        ...


class Session(Protocol):
    """One isolated browser context with a page, owned by a single job."""

    @property
    def driver(self) -> PageDriver: ...

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes | None:
        """A JPEG of the page as it is now (for live view), or `None` if there is none."""
        ...

    async def close(self) -> None: ...


class BrowserHandle(Protocol):
    """A running browser process (a pod)."""

    def is_connected(self) -> bool: ...

    async def close(self) -> None: ...


BrowserT = TypeVar("BrowserT", bound=BrowserHandle)


class Backend(Protocol[BrowserT]):
    """Starts browsers and opens isolated sessions in them."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def launch(self) -> BrowserT: ...

    async def open_session(self, browser: BrowserT) -> Session: ...
