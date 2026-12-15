"""What a browser driver can do with a given browser.

Drivers declare their :class:`Capabilities` per browser. The API checks them before
calling the driver, so an unsupported call fails at once with
:class:`~nauto.core.errors.UnsupportedError` (code ``UNSUPPORTED``), naming the missing
capability, instead of behaving differently from one browser to the next.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from nauto.core.errors import UnsupportedError

__all__ = ["Capabilities", "Capability"]


class Capability(StrEnum):
    """One thing a driver may or may not be able to do."""

    CONTEXTS = "contexts"
    """Several isolated contexts (cookies, storage) in one browser process."""
    NETWORK_INTERCEPT = "network_intercept"
    """Block, mock or modify requests (``block``, ``block_urls``, ``mock``)."""
    NETWORK_EVENTS = "network_events"
    """See the page's responses (``capture_responses``, ``wait_for_response``)."""
    HTTP_REQUESTS = "http_requests"
    """HTTP requests with the session's cookies (``fetch``)."""
    EXTRA_HEADERS = "extra_headers"
    """Send extra HTTP headers with every request (``set_headers``)."""
    DOWNLOADS = "downloads"
    """Save files the page downloads (``download``)."""
    PDF = "pdf"
    """Print the page to PDF (``pdf``)."""
    TRACING = "tracing"
    """Record a replayable trace of a session (``trace``)."""
    DIALOGS = "dialogs"
    """Answer ``alert``/``confirm``/``prompt`` dialogs (``on_dialog``)."""
    STORAGE_STATE = "storage_state"
    """Save and restore cookies and local storage (``save_state``, ``storage_state``)."""
    PERMISSIONS = "permissions"
    """Grant browser permissions (``grant_permissions``)."""
    GEOLOCATION = "geolocation"
    """Emulate a location (``set_geolocation``)."""
    OFFLINE = "offline"
    """Emulate losing the network (``set_offline``)."""
    INIT_SCRIPTS = "init_scripts"
    """Run JavaScript before every page's own scripts (``add_init_script``)."""
    EGRESS_PROXY = "egress_proxy"
    """Send every browser connection, loopback included, through nauto's egress proxy
    (needed to enforce host allow/deny lists and private-network blocking)."""


@dataclass(frozen=True, slots=True)
class Capabilities:
    """The capabilities of one driver with one browser."""

    driver: str
    browser: str
    supported: frozenset[Capability]

    def __contains__(self, capability: object) -> bool:
        return capability in self.supported

    def require(self, capability: Capability, what: str) -> None:
        """Raise :class:`UnsupportedError` unless ``capability`` is supported; ``what``
        names the operation that needs it (``"pdf()"``)."""
        if capability in self.supported:
            return
        raise UnsupportedError(
            f"{what} needs the {capability.value!r} capability, which the {self.driver} "
            f"driver does not have for {self.browser}",
            hint="use a browser or driver that supports it (see nauto.Capability)",
            details={
                "capability": capability.value,
                "driver": self.driver,
                "browser": self.browser,
            },
        )

    @classmethod
    def everything(cls, driver: str, browser: str) -> Capabilities:
        """Every capability (fakes and the most complete drivers)."""
        return cls(driver, browser, frozenset(Capability))
