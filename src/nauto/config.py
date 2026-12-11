"""Runner configuration.

:class:`RunnerConfig` is an immutable, validated model. Build it in code, or from
environment variables with :meth:`RunnerConfig.from_env` (``NAUTO_<FIELD>``, e.g.
``NAUTO_CONCURRENCY=8``, ``NAUTO_NETWORK__ALLOW_HOSTS=example.com,*.example.org``).
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from nauto.errors import ConfigError

__all__ = ["BrowserName", "NetworkPolicy", "ResourceType", "RunnerConfig"]

BrowserName = Literal["chromium", "firefox", "webkit"]
ResourceType = Literal["image", "media", "font", "stylesheet"]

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
    """Browser engine: chromium, firefox or webkit."""
    channel: str | None = None
    """Installed Chromium-based browser to use instead of the bundled one: `chrome`, `msedge`."""
    headless: bool = True
    """Run without a visible window."""
    chromium_sandbox: bool = True
    """Keep Chromium's OS-level renderer sandbox on. Only disable inside an isolated container."""
    scrub_browser_env: bool = True
    """Launch browsers with a minimal environment so secrets in env vars do not reach them."""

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

    # --- results
    artifacts_dir: Path | None = None
    """Where snapshots and screenshots are written; `None` keeps them in memory."""
    screenshot_on_failure: bool = True
    """Capture a screenshot when a step fails."""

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

    @model_validator(mode="after")
    def _check_channel(self) -> Self:
        if self.channel and self.browser != "chromium":
            raise ValueError("channel is only supported with browser='chromium'")
        return self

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


def _coerce_env(raw: str) -> object:
    """Environment values are strings; map the empty string and ``none`` to ``None``."""
    stripped = raw.strip()
    return None if stripped.lower() in {"", "none", "null"} else stripped


def _describe(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        for error in exc.errors(include_url=False)
    )
