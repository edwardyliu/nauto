"""Settings of the nauto cluster: the gateway (``nauto serve``) and workers (``nauto worker``),
read from ``NAUTO_*`` environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from nauto.core.config import RunnerConfig
from nauto.core.errors import ConfigError

__all__ = ["ClusterSettings", "runner_config"]

_PREFIX: Final = "NAUTO_"
SERVICE_LIVE_VIEW_INTERVAL: Final = 1.0


def _split(value: object) -> object:
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    return value


class ClusterSettings(BaseModel):
    """Settings shared by the gateway and the workers."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    """Redis connection URL (may contain a password, hence secret)."""
    queue: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] = "nauto"
    """Namespace of every Redis key, so several clusters can share one Redis."""
    api_token: SecretStr | None = None
    """Access token for the gateway (``Authorization: Bearer``, or signing in from the web
    UI). Scripts are code, so set it whenever anyone but you can reach the gateway; `nauto
    serve` refuses to listen beyond loopback without it."""
    session_ttl: Annotated[int, Field(ge=60, le=31 * 86_400)] = 7 * 86_400
    """Seconds a web UI sign-in lasts."""
    trusted_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "::1")
    """Accepted ``Host`` header values (DNS-rebinding protection); empty accepts any."""
    scripts_dir: Path | None = None
    """Writable script library for the web UI; unset makes it read-only (no script editing
    and no unsaved-script runs)."""
    ui_dir: Path | None = None
    """Built web UI (``client/dist``) to serve at ``/``; omit to serve the API only."""
    artifacts_dir: Path | None = None
    """Where workers write screenshots, downloads and traces, and the gateway serves them
    from (a volume both see); unset keeps artifacts out of the cluster."""
    max_rows: Annotated[int, Field(ge=1, le=100_000)] = 1_000
    """Most data rows one run may have."""
    max_request_bytes: Annotated[int, Field(ge=1_024)] = 1024 * 1024
    """Largest accepted request body."""
    result_ttl: Annotated[int, Field(ge=60)] = 7 * 86_400
    """Seconds a finished run (results, logs) is kept."""
    labels: tuple[str, ...] = ()
    """Workers: the browsers this worker serves (``chromium,firefox@webdriver``); default:
    the runner's browser."""
    capacity: Annotated[int, Field(ge=1, le=256)] = 4
    """Workers: jobs and sessions one worker runs at once."""
    lease_seconds: Annotated[float, Field(ge=5, le=3_600)] = 60
    """Workers: a claimed job whose worker stops renewing it for this long is reclaimed by
    another worker."""
    max_deliveries: Annotated[int, Field(ge=1, le=20)] = 3
    """Workers: deliveries after which a job that keeps losing its worker is given up."""
    drain_seconds: Annotated[float, Field(ge=0, le=3_600)] = 60
    """Workers: how long a stopping worker lets its jobs finish before handing them back."""
    task_timeout: Annotated[int, Field(ge=10)] = 3_600
    """Workers: seconds a script host may run before it is killed."""

    @field_validator("api_token")
    @classmethod
    def _strong_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < 16:
            raise ValueError("use at least 16 random characters")
        return value

    @field_validator("trusted_hosts", "labels", mode="before")
    @classmethod
    def _split_lists(cls, value: object) -> object:
        return _split(value)

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, **overrides: Any
    ) -> ClusterSettings:
        source = os.environ if environ is None else environ
        values: dict[str, Any] = {}
        for key, raw in source.items():
            if key.startswith(_PREFIX):
                name = key[len(_PREFIX) :].lower()
                if name in cls.model_fields and raw.strip():
                    values[name] = raw.strip()
        values.update(overrides)
        try:
            return cls.model_validate(values)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in error['loc'])}: {error['msg']}"
                for error in exc.errors(include_url=False)
            )
            raise ConfigError(details) from None


def runner_config(environ: Mapping[str, str] | None = None, **overrides: Any) -> RunnerConfig:
    """Runner settings for cluster jobs: ``NAUTO_*`` variables, private networks blocked
    unless the operator allows them (users supply the URLs), live view at one frame a
    second (frames are only stored while someone watches)."""
    source = os.environ if environ is None else environ
    config = RunnerConfig.from_env(source, **overrides)
    if "NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS" not in source:
        network = config.network.model_copy(update={"block_private_networks": True})
        config = config.model_copy(update={"network": network})
    if "NAUTO_LIVE_VIEW_INTERVAL" not in source and "live_view_interval" not in overrides:
        config = config.model_copy(update={"live_view_interval": SERVICE_LIVE_VIEW_INTERVAL})
    return config
