"""Service configuration, read from ``NAUTO_*`` environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from nauto.core.config import RunnerConfig
from nauto.core.errors import ConfigError

__all__ = ["ServerSettings", "SmtpSettings", "runner_config"]

_PREFIX: Final = "NAUTO_"
_SMTP_PREFIX: Final = "NAUTO_SMTP_"


def _split(value: object) -> object:
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    return value


class SmtpSettings(BaseModel):
    """Outgoing mail. With no ``host`` configured, reports are not emailed."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    host: str | None = None
    """SMTP server; unset disables email."""
    port: Annotated[int, Field(ge=1, le=65_535)] = 587
    """SMTP port."""
    username: str | None = None
    """Login user, if the server requires authentication."""
    password: SecretStr | None = None
    """Login password (kept out of logs and reprs)."""
    starttls: bool = True
    """Upgrade the connection with STARTTLS (ignored when `ssl` is on)."""
    ssl: bool = False
    """Use implicit TLS (typically port 465)."""
    sender: str = "nauto@localhost"
    """From address of report emails."""
    timeout: Annotated[float, Field(gt=0, le=300)] = 30.0
    """Seconds to wait for the SMTP server."""


class ServerSettings(BaseModel):
    """Settings of the HTTP API and queue workers."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    """Redis connection URL (may contain a password, hence secret)."""
    queue: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] = "nauto"
    """Redis queue name shared by the API and workers."""
    catalog_dir: Path | None = None
    """Workflow catalog directory; defaults to the bundled catalog."""
    scripts_dir: Path | None = None
    """Writable directory for scripts created in the web UI; unset makes the service
    read-only (no script editing and no unsaved-script runs)."""
    ui_dir: Path | None = None
    """Built web UI (``client/dist``) to serve at ``/``; omit to serve the API only."""
    internal_envs: tuple[str, ...] = ("DELTA",)
    """Catalog envs used by the service itself and hidden from ``/api/keys``."""
    trusted_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "::1")
    """Accepted ``Host`` header values (DNS-rebinding protection); empty accepts any."""
    allowed_recipient_domains: tuple[str, ...] = ()
    """If set, reports may only be emailed to these domains."""
    max_rows: Annotated[int, Field(ge=1, le=10_000)] = 500
    """Most rows one request may contain."""
    max_request_bytes: Annotated[int, Field(ge=1_024)] = 1024 * 1024
    """Largest accepted request body."""
    task_timeout: Annotated[int, Field(ge=10)] = 3_600
    """Seconds a queued task may run before the worker kills it."""
    result_ttl: Annotated[int, Field(ge=0)] = 86_400
    """Seconds task results (and their logs) are kept in Redis."""
    frame_ttl: Annotated[int, Field(ge=60)] = 3_600
    """Seconds the latest live-view frame of each job is kept in Redis."""
    smtp: SmtpSettings = Field(default_factory=SmtpSettings)
    """Outgoing mail (``NAUTO_SMTP_*``)."""
    api_token: SecretStr | None = None
    """Access token required by the API (``Authorization: Bearer``, or signing in from the
    web UI). Python scripts are code, so set it whenever anyone but you can reach the
    service; `nauto serve` refuses to listen beyond loopback without it."""
    session_ttl: Annotated[int, Field(ge=60, le=31 * 86_400)] = 7 * 86_400
    """Seconds a web UI sign-in lasts."""

    @field_validator("api_token")
    @classmethod
    def _strong_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < 16:
            raise ValueError("use at least 16 random characters")
        return value

    @field_validator("internal_envs", "trusted_hosts", "allowed_recipient_domains", mode="before")
    @classmethod
    def _split_lists(cls, value: object) -> object:
        return _split(value)

    @field_validator("allowed_recipient_domains")
    @classmethod
    def _lower(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(domain.lower().lstrip("@") for domain in value)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ServerSettings:
        source = os.environ if environ is None else environ
        values: dict[str, Any] = {}
        smtp: dict[str, Any] = {}
        for key, raw in source.items():
            value = raw.strip()
            if key.startswith(_SMTP_PREFIX):
                name = key[len(_SMTP_PREFIX) :].lower()
                if name in SmtpSettings.model_fields and value:
                    smtp[name] = value
            elif key.startswith(_PREFIX):
                name = key[len(_PREFIX) :].lower()
                if name in cls.model_fields and name != "smtp" and value:
                    values[name] = value
        if smtp:
            values["smtp"] = smtp
        try:
            return cls.model_validate(values)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in error['loc'])}: {error['msg']}"
                for error in exc.errors(include_url=False)
            )
            raise ConfigError(details) from None


SERVICE_LIVE_VIEW_INTERVAL: Final = 1.0


def runner_config(environ: Mapping[str, str] | None = None, **overrides: Any) -> RunnerConfig:
    """Runner settings for service tasks.

    Private networks are blocked unless the operator explicitly allows them, because task
    variables (URLs) come from users. Live view is on (one frame per second) unless
    ``NAUTO_LIVE_VIEW_INTERVAL`` says otherwise (``none`` turns it off).
    """
    source = os.environ if environ is None else environ
    config = RunnerConfig.from_env(source, **overrides)
    if "NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS" not in source:
        network = config.network.model_copy(update={"block_private_networks": True})
        config = config.model_copy(update={"network": network})
    if "NAUTO_LIVE_VIEW_INTERVAL" not in source and "live_view_interval" not in overrides:
        config = config.model_copy(update={"live_view_interval": SERVICE_LIVE_VIEW_INTERVAL})
    return config
