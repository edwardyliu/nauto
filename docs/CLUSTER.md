# The nauto cluster

The cluster runs scripts, workflows and browser sessions on many machines. It has three
parts that share one Redis:

- **the gateway**, `nauto serve`: the HTTP API, a live event stream, the web UI and the
  script library. It never runs a script, it only parses it.
- **workers**, `nauto worker`: each serves some browsers (`NAUTO_LABELS`), keeps them
  warm, and runs as many jobs and sessions at once as its `NAUTO_CAPACITY`.
- **Redis** (6.2 or later): job queues (Redis Streams), run records, logs, live frames,
  worker heartbeats and session routes.

```mermaid
flowchart LR
    C["Web UI · nauto submit · API clients · agents"] -->|"HTTP + SSE"| G["nauto serve<br/>(Starlette + uvicorn)"]
    G -->|"jobs by browser:<br/>nauto:q:jobs:chromium, …:firefox"| R[("Redis")]
    R -->|"XREADGROUP when free"| W1["nauto worker<br/>chromium, firefox"] & W2["nauto worker<br/>webkit"]
    W1 & W2 -->|"status, logs, results,<br/>frames when watched"| R
    W1 & W2 --> B["warm browsers<br/>(one Runner per worker)"]
    W1 & W2 -->|"Python jobs"| H["script host process"]
    G -->|"artifacts"| V[("shared volume")]
    W1 & W2 --> V
```

## Running it

With Docker Compose (the image has Chromium, Firefox and WebKit):

```bash
cp .env.example .env        # set NAUTO_REDIS_PASSWORD and NAUTO_API_TOKEN (long random values)
docker compose up -d --build
docker compose up -d --scale worker=4          # more capacity
```

Open <http://127.0.0.1:5000> and sign in with the token. From a terminal:

```bash
export NAUTO_API_TOKEN=...   # the value from .env
nauto submit examples/library/page_report.py --var url=https://example.com --browser chromium --browser firefox
```

Without Docker:

```bash
pip install "nauto[cluster]"                    # from a clone: pip install ".[cluster]"
redis-server &                                  # any Redis 6.2+
(cd client && npm ci && npm run build)          # optional web UI
NAUTO_SCRIPTS_DIR=./scripts NAUTO_UI_DIR=client/dist nauto serve   # loopback: no token needed
NAUTO_LABELS=chromium,firefox nauto worker      # one or more, anywhere that reaches Redis
```

`nauto serve` refuses to listen beyond loopback without `NAUTO_API_TOKEN`.

## How work flows

A **run** is what a client asks for: a Python script's task, or workflows, once per data
row and per browser. The gateway checks it (a Python task's inputs are checked against
its parameters before anything is queued), splits it into **jobs** and appends each job
to the stream of its browser (`nauto:<queue>:jobs:<browser>`).

- **Workers pull.** A worker reads new jobs only for the browsers it serves and only
  while it has free capacity, so work spreads over the workers and none is overloaded.
  Scaling out is starting more workers; there is nothing to configure.
- **Warm browsers.** Each worker keeps one runner whose browser pods outlive jobs.
  Workflow jobs run in it directly; each job gets a fresh, isolated browser context.
- **Python jobs** run in a separate script host process (`python -I -m
  nauto.scripting.host`) with a scrubbed environment: no Redis URL, no API token, only
  `NAUTO_SECRET_*` values. Jobs of one run claimed together share one host process.
- **At least once, counted once.** A job is acknowledged after its result is stored, and
  results are written with `HSETNX`, so a job that runs twice is counted once.
- **Leases.** Workers renew the claims of their running jobs every 5 seconds. A job whose
  worker stopped renewing it for `NAUTO_LEASE_SECONDS` (60) is taken over by another
  worker; after `NAUTO_MAX_DELIVERIES` (3) deliveries it is given up (failed, and kept in
  `nauto:<queue>:dead`).
- **Draining.** On SIGTERM a worker stops taking jobs, lets running ones finish for
  `NAUTO_DRAIN_SECONDS` (60), then leaves the rest claimed for other workers to take
  over. Compose gives workers 90 seconds to stop.
- **Cancelling** a run skips its queued jobs and stops its running ones (workflow jobs at
  once, script hosts within a second).
- **Live view on demand.** Workers capture frames every `NAUTO_LIVE_VIEW_INTERVAL`
  seconds but store them only while someone watches the job (the web UI, or any client
  polling `/frames/<job>`), so an unwatched cluster sends no images through Redis.

A run is `queued`, `running`, then `passed` (every job passed), `failed` (at least one
failed), `cancelled` or `error` (it could not go on). Records, job states, results and
the newest 5,000 log events of a run are kept for `NAUTO_RESULT_TTL` (7 days).

**Autoscaling.** `GET /api/queues` gives, per browser, the jobs `waiting` for a worker and
those `running`. Scale workers of a browser on `waiting` (with KEDA's Redis Streams
scaler on the stream's consumer group `workers`, or any metric collector).

## Remote browser sessions

Agents and tools can drive a browser on the cluster through the same tools as
`nauto mcp` ([MCP.md](MCP.md)):

```bash
curl -s -X POST $GATEWAY/api/sessions -H "Authorization: Bearer $NAUTO_API_TOKEN" \
  -H 'Content-Type: application/json' -d '{"browser": "firefox"}'
# {"status": "success", "data": {"id": "6f1c...", "worker": "...", "browser": "firefox", ...}}
curl -s -X POST $GATEWAY/api/sessions/6f1c.../tools/navigate -H "Authorization: Bearer $NAUTO_API_TOKEN" \
  -H 'Content-Type: application/json' -d '{"url": "https://example.com"}'
curl -s -X POST $GATEWAY/api/sessions/6f1c.../tools/page_snapshot -H "Authorization: Bearer $NAUTO_API_TOKEN" \
  -H 'Content-Type: application/json' -d '{}'
curl -s -X DELETE $GATEWAY/api/sessions/6f1c... -H "Authorization: Bearer $NAUTO_API_TOKEN"
```

A session lives on the worker that opened it and counts against its capacity; the
gateway relays each call there. Sessions idle for 15 minutes are closed. `run_script`,
`evaluate` and `upload_file` are not available on the cluster.

## API

With `NAUTO_API_TOKEN` set, every endpoint except `/api/health` and `/api/session` needs
`Authorization: Bearer <token>` (or the web UI's signed, expiring session cookie).
Successes are `{"status": "success", "data": ...}`; errors are `{"status": "error",
"message": "...", "code": "...", "hint": "..."}` with 400 (invalid; parse errors add
`line` and `column`), 401, 403 (editing disabled), 404, 409, 413, 415 (not JSON), 503
(Redis unavailable) or 504 (no worker answered).

| Endpoint | Description |
|---|---|
| `POST /api/runs` | Queue a run (`202`): `{"script": {"id": "page_report"}}` or `{"script": {"source": "...", "filename": "shop.py"}, "task": "buy"}`, or `{"workflows": {"id": "smoke"}}` / `{"workflows": {"source": "...", "format": "xml", "chain": false}}`. Optional: `inputs` (task inputs or workflow variables), `rows` (one job per row), `browsers` (`["chromium", "firefox@webdriver"]`; default `NAUTO_BROWSER`), `title`. Returns `run_id`, `jobs`, `browsers` and a `warning` when no worker serves a browser yet. Unsaved sources need `NAUTO_SCRIPTS_DIR` |
| `GET /api/runs` | Newest runs first (`?limit=`, up to 500): `id`, `kind`, `title`, `status`, `created`, `started`, `finished`, `browsers`, `jobs_total`, `jobs_done`, `jobs_passed`, `jobs_failed`, `jobs_skipped` |
| `GET /api/runs/<id>` | One run, with `jobs` (status, browser, worker, current step, progress, error) and, once done, `result` (`passed`, `failed`, `rows` with each job's `value` or `error`) |
| `GET /api/runs/<id>/results` | Every job's full result: steps, outputs, artifacts (with `url` when the gateway serves them), timings |
| `POST /api/runs/<id>/cancel` | Cancel a queued or running run |
| `GET /api/runs/<id>/events` | Step results and log lines after `?after=<cursor>`; returns `events` and the next `cursor` |
| `GET /api/runs/<id>/stream` | The same live, as Server-Sent Events: `log` events (their `id` resumes with `Last-Event-ID`), `run` (the record with its jobs, when it changes) and `end` |
| `GET /api/runs/<id>/frames/<job>` | The job's newest screenshot (`image/jpeg`), or `204` before the first one |
| `GET /api/artifacts/<path>` | Screenshots, traces and downloads under `NAUTO_ARTIFACTS_DIR` |
| `POST /api/sessions` | Open a remote session: `{"browser": "firefox", "name": "..."}` (`201`) |
| `GET /api/sessions` | The open sessions, with their worker and browser |
| `POST /api/sessions/<id>/tools/<tool>` | Call a tool with its arguments as the body; returns `content` (text and images) and `structured` |
| `DELETE /api/sessions/<id>` | Close a session |
| `GET /api/workers` | Live workers: `id`, `labels`, `capacity`, `inflight`, `sessions`, `host`, `draining` |
| `GET /api/queues` | Per browser: jobs `waiting` and `running` |
| `GET /api/scripts`, `GET /api/scripts/<id>` | The script library (tasks, workflows, problems; one with its `source`) |
| `POST /api/scripts/validate` | `{"source", "format", "name"}`: the tasks or workflows it defines, or `400` with `line` and `column` |
| `PUT /api/scripts/<id>`, `DELETE /api/scripts/<id>` | Create (`201`) or replace (`200`) a library script, `{"source", "format"}`; delete one |
| `GET /api/reference` | The Python API and the workflow actions (the editor's reference) |
| `GET /api/config` | `editable`, `formats`, `max_rows`, `auth`, `default_browser`, `artifacts` |
| `GET/POST/DELETE /api/session` | Sign-in state; sign in with `{"token": "..."}`; sign out |
| `GET /api/health` | `200`, or `503` when Redis is unreachable |

## Settings

The gateway and workers read these `NAUTO_*` variables; workers also read every runner
setting (README, "Configuration reference").

| Setting | Environment variable | Default | Description |
|---|---|---|---|
| `redis_url` | `NAUTO_REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis connection URL (may contain a password). |
| `queue` | `NAUTO_QUEUE` | `nauto` | Namespace of every Redis key, so several clusters can share one Redis. |
| `api_token` | `NAUTO_API_TOKEN` | none | The gateway's access token (16+ characters). Required to listen beyond loopback. |
| `session_ttl` | `NAUTO_SESSION_TTL` | `604800` | Seconds a web UI sign-in lasts. |
| `trusted_hosts` | `NAUTO_TRUSTED_HOSTS` | `localhost,127.0.0.1,::1` | Accepted `Host` header values (DNS-rebinding protection); empty accepts any. |
| `scripts_dir` | `NAUTO_SCRIPTS_DIR` | none | The script library; unset makes the gateway read-only (no editing, no unsaved runs). |
| `ui_dir` | `NAUTO_UI_DIR` | none | Built web UI (`client/dist`) to serve at `/`. |
| `artifacts_dir` | `NAUTO_ARTIFACTS_DIR` | none | Where workers save artifacts and the gateway serves them from (a shared volume). |
| `max_rows` | `NAUTO_MAX_ROWS` | `1000` | Most data rows one run may have. |
| `max_request_bytes` | `NAUTO_MAX_REQUEST_BYTES` | `1048576` | Largest accepted request body. |
| `result_ttl` | `NAUTO_RESULT_TTL` | `604800` | Seconds a finished run is kept. |
| `labels` | `NAUTO_LABELS` | `NAUTO_BROWSER` | Workers: the browsers served, e.g. `chromium,firefox@webdriver`. |
| `capacity` | `NAUTO_CAPACITY` | `4` | Workers: jobs and sessions at once. |
| `lease_seconds` | `NAUTO_LEASE_SECONDS` | `60` | Workers: a job unrenewed for this long is taken over. |
| `max_deliveries` | `NAUTO_MAX_DELIVERIES` | `3` | Workers: deliveries after which a job is given up. |
| `drain_seconds` | `NAUTO_DRAIN_SECONDS` | `60` | Workers: how long a stopping worker lets jobs finish. |
| `task_timeout` | `NAUTO_TASK_TIMEOUT` | `3600` | Workers: seconds a script host may run. |

Workers block private networks for pages unless `NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS`
is set (users supply the URLs), and pass only `NAUTO_SECRET_*` variables to scripts.

## Not yet in the cluster

These are planned, not built: a remote driver so `pytest --browser` can use the cluster
as a grid, the MCP server over HTTP on the gateway, an S3 artifact store, an OpenAPI
document, Helm charts with KEDA scaling, and Prometheus metrics.
