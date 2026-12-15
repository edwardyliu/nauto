"""Runner configuration.

:class:`RunnerConfig` is an immutable, validated model. Build it in code, or from
environment variables with :meth:`RunnerConfig.from_env` (``NAUTO_<FIELD>``, e.g.
``NAUTO_CONCURRENCY=8``, ``NAUTO_NETWORK__ALLOW_HOSTS=example.com,*.example.org``).
"""

from __future__ import annotations

import math
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Self
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from nauto.core.environment import scrubbed_environment
from nauto.core.errors import ConfigError
from nauto.core.options import ContextOptions, LaunchOptions, ProxySettings
from nauto.core.specs import DEFAULT_DRIVER, BrowserSpec

__all__ = [
    "BrowserName",
    "NetworkPolicy",
    "ResourceType",
    "RunnerConfig",
    "TraceMode",
    "local_config",
    "wants_headless",
]

BrowserName = Literal["chromium", "firefox", "webkit", "safari"]
ResourceType = Literal["image", "media", "font", "stylesheet"]
TraceMode = Literal["off", "on", "retain-on-failure"]

_ENV_PREFIX: Final = "NAUTO_"


class NetworkPolicy(BaseModel):
    """Which URLs pages may load. Enforced on navigations and on every request.

    Host patterns accept ``*`` wildcards (``*.example.com``). With ``allow_hosts`` set,
    only matching hosts are reachable; ``deny_hosts`` always wins. When
    ``block_private_networks`` is on, hosts resolving to loopback, private, link-local
    (cloud metadata), multicast or reserved addresses are refused.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    allowed_schemes: frozenset[Literal["http", "https"]] = frozenset({"http", "https"})
    """URL schemes pages may open; `file:`, `chrome:`, `javascript:` and others never are."""
    allow_hosts: tuple[str, ...] = ()
    """If non-empty, only these host patterns are reachable."""
    deny_hosts: tuple[str, ...] = ()
    """Host patterns that are always blocked."""
    block_private_networks: bool = False
    """Refuse hosts that resolve to non-public IP addresses (SSRF protection)."""

    @field_validator("allowed_schemes", "allow_hosts", "deny_hosts", mode="before")
    @classmethod
    def _split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(part.strip().lower() for part in value.split(",") if part.strip())
        return value

    @field_validator("allow_hosts", "deny_hosts")
    @classmethod
    def _lower_hosts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(host.lower() for host in value)

    @property
    def filters_requests(self) -> bool:
        """True when per-request filtering is needed (beyond the navigation check)."""
        return bool(self.allow_hosts or self.deny_hosts or self.block_private_networks)


class RunnerConfig(BaseModel):
    """Everything the runner needs to launch browsers and schedule jobs."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    # --- browser
    browser: BrowserName = "chromium"
    """Browser family: chromium, firefox, webkit, or safari (with the webdriver driver)."""
    channel: str | None = None
    """Installed Chromium-based browser to use instead of the bundled one: `chrome`, `msedge`."""
    driver: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")] = "playwright"
    """How browsers are driven: `playwright`, or `webdriver` (WebDriver BiDi: the installed
    Firefox, or Chrome, Edge and Safari through their WebDriver servers)."""
    headless: bool = True
    """Run without a visible window."""
    chromium_sandbox: bool = True
    """Keep Chromium's OS-level renderer sandbox on. Only disable inside an isolated container."""
    scrub_browser_env: bool = True
    """Launch browsers with a minimal environment so secrets in env vars do not reach them."""
    slow_mo: Annotated[float, Field(ge=0, le=10_000)] = 0
    """Milliseconds to pause before each browser operation, to watch a run as it happens."""
    proxy: str | None = Field(default=None, repr=False)
    """Send browser traffic through this proxy: `http://host:port`, `socks5://host:port`;
    credentials may be included (`http://user:password@host:port`)."""

    # --- scheduling
    concurrency: Annotated[int, Field(ge=1, le=256)] = 4
    """Jobs running at the same time."""
    contexts_per_pod: Annotated[int, Field(ge=1, le=64)] = 4
    """Isolated browser contexts (jobs) one browser process hosts concurrently."""
    pods: Annotated[int, Field(ge=1, le=64)] | None = None
    """Browser processes to use; default `ceil(concurrency / contexts_per_pod)`."""
    recycle_after: Annotated[int, Field(ge=1)] | None = 50
    """Restart a browser after it has served this many jobs (bounds memory growth)."""

    # --- timeouts & retries (seconds)
    step_timeout: Annotated[float, Field(gt=0, le=3_600)] = 10.0
    """Default timeout for element actions, waits and assertions."""
    navigation_timeout: Annotated[float, Field(gt=0, le=3_600)] = 30.0
    """Default timeout for navigations and load-state waits."""
    job_timeout: Annotated[float, Field(gt=0)] | None = 600.0
    """Hard limit for one job (all of its workflows); `None` disables it."""
    job_retries: Annotated[int, Field(ge=0, le=5)] = 1
    """Times to re-run a job after an infrastructure failure (crash or launch failure)."""

    # --- pages
    viewport: tuple[
        Annotated[int, Field(ge=100, le=10_000)], Annotated[int, Field(ge=100, le=10_000)]
    ] = (
        1280,
        720,
    )
    """Viewport width and height in CSS pixels."""
    locale: str | None = None
    """Browser locale, e.g. `en-GB`."""
    timezone_id: str | None = None
    """IANA time zone, e.g. `Europe/London`."""
    user_agent: str | None = None
    """Override the user agent string."""
    ignore_https_errors: bool = False
    """Accept invalid TLS certificates (test environments only)."""
    block_resources: frozenset[ResourceType] = frozenset()
    """Resource types to skip loading for speed: image, media, font, stylesheet."""
    network: NetworkPolicy = Field(default_factory=NetworkPolicy)
    """URL restrictions applied to every page."""
    base_url: str | None = None
    """Relative URLs given to `goto` and `fetch` (`/login`) are resolved against this
    (`http://localhost:8000`)."""
    strict_selectors: bool = True
    """Python scripts: fail when a selector given to an action (click, fill, text ...)
    matches several elements, instead of using the first (workflows always use the
    first match)."""
    storage_state: Path | None = None
    """Start every context with the cookies and local storage saved by
    `Browser.save_state()` (sign in once, reuse the session)."""

    # --- results
    artifacts_dir: Path | None = None
    """Where snapshots and screenshots are written; `None` keeps them in memory."""
    screenshot_on_failure: bool = True
    """Capture a screenshot when a step or task fails."""
    trace: TraceMode = "off"
    """Record a Playwright trace per job (`on`, or `retain-on-failure` to keep only failed
    jobs' traces) and save it as a `trace` artifact; open it with `playwright show-trace`."""

    # --- live view
    live_view_interval: Annotated[float, Field(ge=0.2, le=60)] | None = None
    """Seconds between live-view frames (JPEG screenshots sent as ``frame`` events to the
    runner's ``on_event`` handler); `None` disables live view."""
    live_view_quality: Annotated[int, Field(ge=10, le=95)] = 50
    """JPEG quality of live-view frames."""

    @field_validator("viewport", mode="before")
    @classmethod
    def _parse_viewport(cls, value: object) -> object:
        if isinstance(value, str):
            width, sep, height = value.lower().partition("x")
            if not sep:
                raise ValueError("expected WIDTHxHEIGHT, e.g. 1280x720")
            return (width.strip(), height.strip())
        return value

    @field_validator("block_resources", mode="before")
    @classmethod
    def _split_resources(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(part.strip() for part in value.split(",") if part.strip())
        return value

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("expected an absolute http(s) URL such as http://localhost:8000")
        return value

    @field_validator("proxy")
    @classmethod
    def _check_proxy(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https", "socks5"} or not parts.hostname:
            raise ValueError("expected a proxy URL such as http://host:port or socks5://host:port")
        return value

    @model_validator(mode="after")
    def _check_channel(self) -> Self:
        if self.browser == "safari" and self.driver == "playwright":
            raise ValueError("safari needs driver='webdriver' (use 'webkit' with playwright)")
        if self.channel and self.browser != "chromium":
            raise ValueError("channel is only supported with browser='chromium'")
        if self.proxy and self.network.filters_requests:
            raise ValueError(
                "proxy cannot be combined with host filtering or private-network blocking "
                "(those route every browser connection through nauto's own egress proxy)"
            )
        return self

    def proxy_settings(self) -> ProxySettings | None:
        """``proxy`` as driver settings (credentials split out), or ``None``."""
        if self.proxy is None:
            return None
        parts = urlsplit(self.proxy)
        netloc = parts.hostname or ""
        if ":" in netloc:  # IPv6 literal
            netloc = f"[{netloc}]"
        if parts.port is not None:
            netloc = f"{netloc}:{parts.port}"
        if parts.username:
            return ProxySettings(
                server=f"{parts.scheme}://{netloc}",
                username=unquote(parts.username),
                password=unquote(parts.password or ""),
            )
        return ProxySettings(server=f"{parts.scheme}://{netloc}")

    @property
    def spec(self) -> BrowserSpec:
        """The browser to run (``browser`` and ``channel``) as a :class:`BrowserSpec`."""
        return BrowserSpec(browser=self.browser, channel=self.channel, driver=self.driver)

    def browser_spec(self, text: str | None) -> BrowserSpec:
        """Parse a browser name (``firefox``, ``chrome@webdriver``) for this configuration:
        a name without ``@driver`` uses the configured ``driver`` when it is not the
        default one. ``None`` is :attr:`spec`."""
        if text is None:
            return self.spec
        spec = BrowserSpec.parse(text)
        if "@" not in text and self.driver != DEFAULT_DRIVER and spec.driver == DEFAULT_DRIVER:
            spec = spec.model_copy(update={"driver": self.driver})
        return spec

    def launch_options(self, *, egress_proxy: str | None = None) -> LaunchOptions:
        """How drivers launch browsers for this configuration. With ``egress_proxy`` (the
        URL of nauto's egress proxy) every connection is sent through it."""
        proxy = self.proxy_settings()
        if egress_proxy is not None:
            proxy = ProxySettings(server=egress_proxy, enforce=True)
        return LaunchOptions(
            headless=self.headless,
            slow_mo_ms=self.slow_mo,
            sandbox=self.chromium_sandbox,
            env=scrubbed_environment() if self.scrub_browser_env else None,
            proxy=proxy,
        )

    def context_options(self, *, downloads: bool = False) -> ContextOptions:
        """How drivers open an isolated context for one job or session."""
        return ContextOptions(
            viewport=self.viewport,
            locale=self.locale,
            timezone_id=self.timezone_id,
            user_agent=self.user_agent,
            ignore_https_errors=self.ignore_https_errors,
            storage_state=self.storage_state,
            accept_downloads=downloads,
            # Service workers could fetch resources without passing through interception.
            block_service_workers=bool(self.block_resources),
            timeout_ms=self.step_timeout * 1000,
            navigation_timeout_ms=self.navigation_timeout * 1000,
        )

    @property
    def pod_count(self) -> int:
        """Effective number of browser processes."""
        return self.pods or math.ceil(self.concurrency / self.contexts_per_pod)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, **overrides: Any) -> RunnerConfig:
        """Build a config from ``NAUTO_*`` variables; ``overrides`` win over the environment.

        Nested network settings use a double underscore: ``NAUTO_NETWORK__DENY_HOSTS``.
        """
        source = os.environ if environ is None else environ
        values: dict[str, Any] = {}
        network: dict[str, Any] = {}
        for key, raw in source.items():
            if not key.startswith(_ENV_PREFIX):
                continue
            name = key[len(_ENV_PREFIX) :].lower()
            if name.startswith("network__"):
                field = name[len("network__") :]
                if field in NetworkPolicy.model_fields:
                    network[field] = _coerce_env(raw)
            elif name in cls.model_fields and name != "network":
                values[name] = _coerce_env(raw)
        if network:
            values["network"] = network
        values.update(overrides)
        try:
            return cls.model_validate(values)
        except ValidationError as exc:
            raise ConfigError(_describe(exc)) from None


LOCAL_ARTIFACTS: Final = Path("nauto-artifacts")
_TRUTHY: Final = frozenset({"1", "true", "yes", "on"})


def wants_headless(environ: Mapping[str, str] | None = None) -> bool:
    """Whether a local run should hide the browser when nobody said either way.

    Local runs (``nauto run``, ``python script.py``, :func:`nauto.run`,
    :func:`nauto.browser`) show the browser, except in CI (``CI`` is set) and on Linux
    without a display (no ``DISPLAY``/``WAYLAND_DISPLAY``). ``NAUTO_HEADLESS`` decides
    when it is set.
    """
    source = os.environ if environ is None else environ
    explicit = source.get("NAUTO_HEADLESS", "").strip().lower()
    if explicit:
        return explicit in _TRUTHY
    if source.get("CI", "").strip().lower() in {*_TRUTHY, "1"}:
        return True
    platform: str = sys.platform  # a plain str: decided at run time, not by type checkers
    if platform.startswith("linux"):
        return not (source.get("DISPLAY") or source.get("WAYLAND_DISPLAY"))
    return False


def local_config(
    environ: Mapping[str, str] | None = None, *, base: RunnerConfig | None = None, **overrides: Any
) -> RunnerConfig:
    """Runner settings for a local run: ``NAUTO_*`` variables, then ``overrides`` (``None``
    values are ignored), with local defaults: a visible browser when possible (see
    :func:`wants_headless`) and artifacts in ``./nauto-artifacts``.

    With ``base`` the overrides apply to that configuration instead of the environment.
    """
    source = os.environ if environ is None else environ
    values = {key: value for key, value in overrides.items() if value is not None}
    if base is not None:
        try:
            return base.model_validate({**base.model_dump(), **values})
        except ValidationError as exc:
            raise ConfigError(_describe(exc)) from None
    if "headless" not in values and "NAUTO_HEADLESS" not in source:
        values["headless"] = wants_headless(source)
    if "artifacts_dir" not in values and "NAUTO_ARTIFACTS_DIR" not in source:
        values["artifacts_dir"] = LOCAL_ARTIFACTS
    return RunnerConfig.from_env(source, **values)


def _coerce_env(raw: str) -> object:
    """Environment values are strings; map the empty string and ``none`` to ``None``."""
    stripped = raw.strip()
    return None if stripped.lower() in {"", "none", "null"} else stripped


def _describe(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        for error in exc.errors(include_url=False)
    )
