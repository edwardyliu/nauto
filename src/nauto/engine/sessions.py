"""Browsers and sessions for the engine.

:class:`Browsers` starts a driver (:mod:`nauto.drivers`) and, when the network policy
filters hosts, nauto's :class:`~nauto.core.egress.EgressProxy`; it launches browser pods
and opens one :class:`Session` (a fresh, isolated context with one page) per job: no
shared cookies, storage or cache, no granted permissions, the run's default timeouts,
and downloads only when asked for.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from nauto.core.capabilities import Capability
from nauto.core.config import RunnerConfig
from nauto.core.egress import EgressProxy
from nauto.core.errors import BrowserLaunchError, ConfigError
from nauto.core.network import NetworkGuard
from nauto.core.specs import BrowserSpec
from nauto.drivers import get_driver
from nauto.drivers.base import BrowserHandle, ContextHandle, Driver, InterceptedRequest, PageHandle

if TYPE_CHECKING:
    from nauto.api.aio import AsyncBrowser
    from nauto.api.context import RunContext

__all__ = ["Browsers", "Session"]

logger = logging.getLogger("nauto.sessions")


class Session:
    """An isolated context and its first page, owned by one job."""

    __slots__ = ("_browser", "_context", "_page", "_tracing")

    def __init__(self, context: ContextHandle, page: PageHandle, *, tracing: bool = False) -> None:
        self._context = context
        self._page = page
        self._tracing = tracing
        self._browser: AsyncBrowser | None = None

    @property
    def context(self) -> ContextHandle:
        return self._context

    @property
    def page(self) -> PageHandle:
        """The page the session opened with."""
        return self._page

    def automation(self, ctx: RunContext) -> AsyncBrowser:
        """The session as the API's :class:`~nauto.api.aio.AsyncBrowser`. One wrapper per
        session: later calls return it with ``ctx`` made its run context."""
        from nauto.api.aio import AsyncBrowser

        if self._browser is None:
            self._browser = AsyncBrowser(self._context, ctx)
        else:
            self._browser._rebind(ctx)
        return self._browser

    async def capture_frame(self, *, quality: int, timeout_ms: float) -> bytes | None:
        """A JPEG of the page as it is now (live view), or ``None`` once it is closed."""
        if self._page.is_closed():
            return None
        return await self._page.capture_frame(quality=quality, timeout_ms=timeout_ms)

    async def stop_trace(self, keep: bool) -> bytes | None:
        """Stop the session's trace (if tracing); the trace zip when ``keep``."""
        if not self._tracing:
            return None
        self._tracing = False
        return await self._context.stop_tracing(keep=keep)

    async def close(self) -> None:
        await self._context.close()


class Browsers:
    """Launches pods with a driver and opens sessions in them."""

    def __init__(
        self,
        config: RunnerConfig,
        driver: Driver | None = None,
        *,
        spec: BrowserSpec | None = None,
        owns_driver: bool = True,
    ) -> None:
        self.config = config
        self.spec: BrowserSpec = spec if spec is not None else config.spec
        self._owns_driver = owns_driver
        self.driver: Driver = driver if driver is not None else get_driver(self.spec.driver)
        self.capabilities = self.driver.capabilities(self.spec)
        # Host filtering is enforced by an egress proxy every pod is launched behind,
        # because request interception does not see redirect hops.
        self._proxy: EgressProxy | None = None
        if config.network.filters_requests:
            if Capability.EGRESS_PROXY not in self.capabilities:
                raise ConfigError(
                    f"the {self.driver.name} driver cannot enforce host filtering or "
                    f"private-network blocking for {self.spec.name}",
                    hint="restrict egress at the network layer instead",
                    details={"capability": Capability.EGRESS_PROXY.value},
                )
            self._proxy = EgressProxy(NetworkGuard(config.network))

    async def start(self) -> None:
        if self._proxy is not None:
            await self._proxy.start()
        await self.driver.start()

    async def stop(self) -> None:
        try:
            if self._owns_driver:
                await self.driver.stop()
        finally:
            if self._proxy is not None:
                await self._proxy.stop()

    async def launch(self) -> BrowserHandle:
        """Launch one pod (:class:`~nauto.core.errors.BrowserLaunchError` on failure)."""
        egress = self._proxy.url if self._proxy is not None else None
        options = self.config.launch_options(egress_proxy=egress)
        try:
            return await self.driver.launch(self.spec, options)
        except BrowserLaunchError:
            raise
        except Exception as exc:
            raise BrowserLaunchError(f"could not launch {self.spec.name}: {exc}") from exc

    async def connect(self, endpoint: str) -> BrowserHandle:
        """Attach to a browser already running at ``endpoint``."""
        return await self.driver.connect(self.spec, endpoint)

    async def open_session(self, browser: BrowserHandle, *, downloads: bool = False) -> Session:
        """A fresh isolated context with one page. ``downloads`` lets pages download
        files (Python tasks save them as artifacts); workflows never need it."""
        config = self.config
        context = await browser.new_context(config.context_options(downloads=downloads))
        tracing = config.trace != "off"
        try:
            if config.block_resources:
                self.capabilities.require(Capability.NETWORK_INTERCEPT, "block_resources")
                blocked = config.block_resources

                async def block(request: InterceptedRequest) -> None:
                    if request.resource_type in blocked:
                        await request.abort()
                    else:
                        await request.fallback()

                await context.route(lambda url: True, block)
            if tracing:
                self.capabilities.require(Capability.TRACING, "trace")
                await context.start_tracing()
            page = await context.new_page()
        except BaseException:
            await context.close()
            raise
        return Session(context, page, tracing=tracing)
