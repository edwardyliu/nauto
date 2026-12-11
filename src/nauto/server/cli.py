"""``nauto serve`` and ``nauto worker``."""

from __future__ import annotations

import logging
import os

from redis import Redis
from rq import SimpleWorker, Worker
from rq.serializers import JSONSerializer
from rq.timeouts import TimerDeathPenalty
from rq.worker import BaseWorker
from waitress import serve as waitress_serve

from nauto.server.app import create_app
from nauto.server.settings import ServerSettings

__all__ = ["serve", "work"]

logger = logging.getLogger("nauto.server")


def serve(*, host: str, port: int) -> int:
    """Serve the API with waitress (a production WSGI server; no debug mode exists)."""
    app = create_app()
    logger.warning("nauto service listening on http://%s:%d", host, port)
    waitress_serve(app, host=host, port=port, threads=8, ident="nauto")
    return 0


class _WindowsWorker(SimpleWorker):
    """Windows has neither fork() nor SIGALRM: run in-process with timer-based timeouts."""

    death_penalty_class = TimerDeathPenalty


def work(*, burst: bool = False) -> int:
    """Consume tasks. On POSIX each task runs in a forked child process, so browsers and
    memory from one task can never outlive it."""
    settings = ServerSettings.from_env()
    connection = Redis.from_url(settings.redis_url.get_secret_value())
    worker_class: type[BaseWorker] = _WindowsWorker if os.name == "nt" else Worker
    worker = worker_class([settings.queue], connection=connection, serializer=JSONSerializer)
    worker.work(burst=burst, with_scheduler=False)
    return 0
