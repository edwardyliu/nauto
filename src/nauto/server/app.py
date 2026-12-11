"""The HTTP API (and optional web UI) of the job service.

API (unchanged for the existing UI):

* ``GET  /api/keys``          catalog workflows users may request
* ``POST /api/job``           run catalog workflows per user (202 + task id)
* ``POST /api/scan``          look up / find orders (202 + task id)
* ``GET  /api/job/<task_id>`` task status and summary
* ``GET  /api/health``        liveness (and Redis reachability)

Hardening: JSON bodies only (``application/json``, which also defeats cross-site form
posts), a request size limit, ``Host`` header allow-list (DNS rebinding), no CORS,
security headers on every response, strict input validation, recipient domain
allow-list, and JSON (not pickle) serialisation of queued tasks. The service has no user
accounts: expose it only behind an authenticating reverse proxy (see the README).
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Final

from flask import Blueprint, Flask, Response, current_app, jsonify, request, send_from_directory
from pydantic import ValidationError
from redis import Redis
from redis.exceptions import RedisError
from rq import Queue
from rq.exceptions import NoSuchJobError
from rq.job import Job as QueueJob
from rq.serializers import JSONSerializer
from werkzeug.exceptions import HTTPException

from nauto.errors import ConfigError
from nauto.server.catalog import Catalog, CatalogCache
from nauto.server.planning import plan_jobs, plan_scan
from nauto.server.requests import TaskRequest
from nauto.server.settings import ServerSettings

__all__ = ["create_app"]

logger = logging.getLogger("nauto.server")

_TASK_ID: Final = re.compile(r"^[0-9a-f]{32}$")
_SECURITY_HEADERS: Final = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
}

api = Blueprint("api", __name__, url_prefix="/api")


def _settings() -> ServerSettings:
    settings: ServerSettings = current_app.extensions["nauto.settings"]
    return settings


def _catalog() -> Catalog:
    source: Catalog | CatalogCache = current_app.extensions["nauto.catalog"]
    return source.get() if isinstance(source, CatalogCache) else source


def _queue() -> Queue:
    queue: Queue = current_app.extensions["nauto.queue"]
    return queue


def _error(message: str, status: int) -> tuple[Response, int]:
    return jsonify({"status": "error", "message": message}), status


@api.get("/keys")
def keys() -> Response:
    return jsonify(_catalog().public_keys())


@api.get("/health")
def health() -> tuple[Response, int]:
    try:
        _queue().connection.ping()
    except Exception as exc:  # noqa: BLE001 - report any Redis failure as unhealthy
        return jsonify({"status": "degraded", "redis": str(type(exc).__name__)}), 503
    return jsonify({"status": "ok"}), 200


def _submit(kind: str) -> tuple[Response, int]:
    settings = _settings()
    payload = request.get_json()  # 415 unless Content-Type is application/json
    try:
        task = TaskRequest.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"])
        return _error(f"invalid request: {where}: {first['msg']}", 400)
    if len(task.data) > settings.max_rows:
        return _error(f"too many rows (limit {settings.max_rows})", 400)
    domain = task.receipt.rsplit("@", 1)[1].lower()
    if settings.allowed_recipient_domains and domain not in settings.allowed_recipient_domains:
        return _error("reports cannot be sent to that email domain", 400)
    try:  # plan now so bad requests fail fast; the worker plans again from the payload
        plan = (plan_jobs if kind == "job" else plan_scan)(task, _catalog())
    except ConfigError as exc:
        return _error(str(exc), 400)
    if not plan.jobs:
        return _error("nothing to run: no row matches a catalog workflow", 400)

    task_id = uuid.uuid4().hex
    try:
        _queue().enqueue_call(
            func=f"nauto.server.tasks.run_{kind}_task",
            args=(task.model_dump(mode="json"), task_id),
            job_id=task_id,
            timeout=settings.task_timeout,
            result_ttl=settings.result_ttl,
            failure_ttl=settings.result_ttl,
            description=f"{kind} task with {len(plan.jobs)} job(s)",
        )
    except RedisError:
        logger.exception("could not queue %s task", kind)
        return _error("the job queue is unavailable; try again later", 503)
    logger.info("queued %s task %s (%d jobs)", kind, task_id, len(plan.jobs))
    return jsonify({"status": "success", "data": {"job_id": task_id}}), 202


@api.post("/job")
def run_job() -> tuple[Response, int]:
    return _submit("job")


@api.post("/scan")
def run_scan() -> tuple[Response, int]:
    return _submit("scan")


@api.get("/job/<task_id>")
def task_status(task_id: str) -> tuple[Response, int]:
    if not _TASK_ID.match(task_id):
        return _error("unknown task", 404)
    queue = _queue()
    try:
        job = QueueJob.fetch(task_id, connection=queue.connection, serializer=JSONSerializer)
    except NoSuchJobError:
        return _error("unknown task", 404)
    except RedisError:
        return _error("the job queue is unavailable; try again later", 503)
    status = job.get_status()
    data: dict[str, Any] = {
        "job_id": task_id,
        "job_status": getattr(status, "value", status),
        "job_result": job.return_value(),
    }
    return jsonify({"status": "success", "data": data}), 200


def _register_ui(app: Flask, settings: ServerSettings) -> None:
    ui_dir = settings.ui_dir
    if ui_dir is None:
        return
    root = ui_dir.resolve()
    if not (root / "index.html").is_file():
        raise ConfigError(f"NAUTO_UI_DIR has no index.html: {root}")

    @app.get("/")
    def index() -> Response:
        return send_from_directory(root, "index.html")

    @app.get("/<path:filename>")
    def asset(filename: str) -> Response:
        return send_from_directory(root, filename)  # safe_join rejects traversal


def create_app(
    settings: ServerSettings | None = None,
    *,
    queue: Queue | None = None,
    catalog: Catalog | None = None,
) -> Flask:
    """Build the Flask application (``queue``/``catalog`` are injectable for tests)."""
    settings = settings or ServerSettings.from_env()
    app = Flask("nauto.server", static_folder=None)
    app.config.update(
        MAX_CONTENT_LENGTH=settings.max_request_bytes,
        TRUSTED_HOSTS=list(settings.trusted_hosts) or None,
        JSON_SORT_KEYS=False,
    )
    app.extensions["nauto.settings"] = settings
    app.extensions["nauto.catalog"] = (
        catalog
        if catalog is not None
        else CatalogCache(settings.catalog_dir, internal_envs=settings.internal_envs)
    )
    app.extensions["nauto.queue"] = queue or Queue(
        settings.queue,
        connection=Redis.from_url(settings.redis_url.get_secret_value()),
        serializer=JSONSerializer,
    )
    app.register_blueprint(api)
    _register_ui(app, settings)

    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException) -> tuple[Response, int]:
        return _error(exc.description or exc.name, exc.code or 500)

    @app.errorhandler(Exception)
    def unexpected_error(exc: Exception) -> tuple[Response, int]:
        logger.exception("unhandled error serving %s", request.path)
        return _error("internal server error", 500)  # never leak details to clients

    @app.after_request
    def secure(response: Response) -> Response:
        for header, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
