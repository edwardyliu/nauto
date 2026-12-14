"""``nauto serve`` and ``nauto worker``."""

from __future__ import annotations

import ctypes
import ipaddress
import logging
import os
import sys

from redis import Redis
from rq import SimpleWorker, Worker
from rq.serializers import JSONSerializer
from rq.timeouts import TimerDeathPenalty
from rq.worker import BaseWorker
from waitress import serve as waitress_serve

from nauto.core.errors import ConfigError
from nauto.server.app import create_app
from nauto.server.settings import ServerSettings

__all__ = ["serve", "work"]

logger = logging.getLogger("nauto.server")


def _is_loopback(host: str) -> bool:
    if host in {"localhost", ""}:
        return host == "localhost"
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def serve(*, host: str, port: int) -> int:
    """Serve the API with waitress (a production WSGI server; no debug mode exists).

    Python scripts are code, so the API refuses to listen beyond loopback unless an access
    token protects it (``NAUTO_API_TOKEN``)."""
    settings = ServerSettings.from_env()
    if settings.api_token is None and not _is_loopback(host):
        raise ConfigError(
            f"refusing to listen on {host} without NAUTO_API_TOKEN: anyone who can reach the "
            "API could run code on the workers (set a long random token, or use --host 127.0.0.1)"
        )
    app = create_app(settings)
    logger.warning("nauto service listening on http://%s:%d", host, port)
    waitress_serve(app, host=host, port=port, threads=8, ident="nauto")
    return 0


class _WindowsWorker(SimpleWorker):
    """Windows has neither fork() nor SIGALRM: run in-process with timer-based timeouts."""

    death_penalty_class = TimerDeathPenalty


def _not_dumpable() -> None:
    """Linux: forbid same-user processes (a script host) from reading this process's
    memory and ``/proc/<pid>/environ``, which hold the Redis and SMTP credentials. The
    flag is inherited by RQ's forked work horses and reset by exec in the script host."""
    if sys.platform.startswith("linux"):
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE = 4
                logger.warning(
                    "could not mark the worker non-dumpable (errno %d)", ctypes.get_errno()
                )
        except (OSError, AttributeError) as exc:
            logger.warning("could not mark the worker non-dumpable: %s", exc)


def work(*, burst: bool = False) -> int:
    """Consume tasks. On POSIX each task runs in a forked child process, so browsers and
    memory from one task can never outlive it; Python scripts run in a further, separate
    script host process."""
    _not_dumpable()
    settings = ServerSettings.from_env()
    connection = Redis.from_url(settings.redis_url.get_secret_value())
    worker_class: type[BaseWorker] = _WindowsWorker if os.name == "nt" else Worker
    worker = worker_class([settings.queue], connection=connection, serializer=JSONSerializer)
    worker.work(burst=burst, with_scheduler=False)
    return 0
