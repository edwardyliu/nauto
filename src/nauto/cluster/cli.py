"""``nauto serve`` (the gateway) and ``nauto worker``."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import ipaddress
import logging
import signal
import sys

from nauto.cluster.settings import ClusterSettings, runner_config
from nauto.core.errors import ConfigError

__all__ = ["serve", "work"]

logger = logging.getLogger("nauto.cluster")


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def serve(*, host: str, port: int) -> int:
    """Serve the gateway with uvicorn. Scripts are code, so it refuses to listen beyond
    loopback unless an access token protects it (``NAUTO_API_TOKEN``)."""
    import uvicorn

    from nauto.cluster.gateway import create_app

    settings = ClusterSettings.from_env()
    if settings.api_token is None and not _is_loopback(host):
        raise ConfigError(
            f"refusing to listen on {host} without NAUTO_API_TOKEN: anyone who can reach the "
            "gateway could run code on the workers (set a long random token, or use "
            "--host 127.0.0.1)"
        )
    app = create_app(settings)
    logger.warning("nauto gateway listening on http://%s:%d", host, port)
    uvicorn.run(
        app, host=host, port=port, log_level="warning", proxy_headers=False, server_header=False
    )
    return 0


def _not_dumpable() -> None:
    """Linux: forbid same-user processes (a script host) from reading this process's
    memory and ``/proc/<pid>/environ``, which hold the Redis credentials. Reset by exec in
    the script host."""
    if sys.platform.startswith("linux"):
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE = 4
                logger.warning(
                    "could not mark the worker non-dumpable (errno %d)", ctypes.get_errno()
                )
        except (OSError, AttributeError) as exc:
            logger.warning("could not mark the worker non-dumpable: %s", exc)


def work() -> int:
    """Run a worker until SIGINT/SIGTERM, then drain (see :mod:`nauto.cluster.worker`)."""
    from redis.asyncio import Redis

    from nauto.cluster.store import RunStore
    from nauto.cluster.worker import Worker

    _not_dumpable()
    settings = ClusterSettings.from_env()
    config = runner_config()

    async def main() -> None:
        redis = Redis.from_url(settings.redis_url.get_secret_value())
        try:
            store = RunStore(redis, settings.queue, result_ttl=settings.result_ttl)
            worker = Worker(store, settings, config)
            loop = asyncio.get_running_loop()
            for signum in (signal.SIGINT, signal.SIGTERM):
                with contextlib.suppress(NotImplementedError, ValueError):  # Windows
                    loop.add_signal_handler(signum, lambda: asyncio.ensure_future(worker.stop()))
            try:
                await worker.run()
            except asyncio.CancelledError:  # Ctrl+C on Windows
                await worker.stop()
        finally:
            await redis.aclose()

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
    return 0
