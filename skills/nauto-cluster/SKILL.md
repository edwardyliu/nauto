---
name: nauto-cluster
description: Deploy, scale, operate and use a nauto cluster (gateway `nauto serve`, workers `nauto worker`, Redis Streams queues per browser): submit scripts and workflows across many browsers and data rows, follow runs, open remote browser sessions, autoscale workers, diagnose stuck or failed runs. Use when the user runs nauto at scale, mentions nauto serve/worker/submit, the gateway API, or a compose deployment of nauto.
---

# The nauto cluster

Three parts share one Redis: the **gateway** (`nauto serve`: HTTP API, live events, web
UI, script library; it parses scripts but never runs them), **workers** (`nauto worker`:
each serves some browsers, `NAUTO_LABELS`, and runs up to `NAUTO_CAPACITY` jobs and
sessions at once in warm browsers), and **Redis** 6.2+ (one job stream per browser,
run state, logs, heartbeats). Full API and behaviour: `docs/CLUSTER.md` in the nauto
repository. Settings: [../nauto/references/settings.md](../nauto/references/settings.md)
(or `nauto docs settings`).

## Start one

With Docker Compose (image with Chromium, Firefox and WebKit):

```bash
cp .env.example .env          # set NAUTO_REDIS_PASSWORD and NAUTO_API_TOKEN to long random values
docker compose up -d --build
docker compose up -d --scale worker=4
```

Without Docker (`pip install "nauto[cluster]"`, a Redis 6.2+ running):

```bash
NAUTO_SCRIPTS_DIR=./scripts nauto serve                  # 127.0.0.1:5000; loopback needs no token
NAUTO_LABELS=chromium,firefox@webdriver NAUTO_CAPACITY=4 nauto worker
```

Rules that matter:

- `nauto serve` refuses to listen beyond loopback without `NAUTO_API_TOKEN` (16+
  characters). Never weaken this; scripts are code.
- A worker serves only its labels; a run for a browser no worker serves waits (the
  response carries a `warning`). Start a worker for that label.
- Workers block private-network URLs unless `NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS` is
  false, and pass scripts only `NAUTO_SECRET_*` variables.

## Submit work

```bash
export NAUTO_API_TOKEN=...            # never paste the token into files you commit
nauto submit shop.py --server https://nauto.example.com --var base_url=https://shop.example.com
nauto submit signup.py --data users.csv --browser chromium --browser firefox
nauto submit signup.py --data users.csv --detach      # print the run id and return
```

`nauto submit` validates the script locally, queues it, follows the log and exits 0
only if every job passed. A run fans out to one job per data row and browser
(and per workflow, unless `chain`). Over HTTP:

```bash
curl -s -X POST "$GATEWAY/api/runs" -H "Authorization: Bearer $NAUTO_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"script": {"id": "page_report"}, "rows": [{"url": "https://example.com"}], "browsers": ["chromium", "firefox"]}'
curl -s "$GATEWAY/api/runs/$RUN" -H "Authorization: Bearer $NAUTO_API_TOKEN"            # status, jobs
curl -sN "$GATEWAY/api/runs/$RUN/stream" -H "Authorization: Bearer $NAUTO_API_TOKEN"     # live SSE
curl -s "$GATEWAY/api/runs/$RUN/results" -H "Authorization: Bearer $NAUTO_API_TOKEN"     # full results
curl -s -X POST "$GATEWAY/api/runs/$RUN/cancel" -H "Authorization: Bearer $NAUTO_API_TOKEN"
```

Responses are `{"status": "success", "data": ...}` or `{"status": "error", "message",
"code", "hint"}`. A run ends `passed`, `failed`, `cancelled` or `error`.

## Remote browser sessions

```bash
curl -s -X POST "$GATEWAY/api/sessions" -H "Authorization: Bearer $NAUTO_API_TOKEN" \
  -H 'Content-Type: application/json' -d '{"browser": "firefox"}'           # -> data.id
curl -s -X POST "$GATEWAY/api/sessions/$ID/tools/navigate" -H "Authorization: Bearer $NAUTO_API_TOKEN" \
  -H 'Content-Type: application/json' -d '{"url": "https://example.com"}'
curl -s -X DELETE "$GATEWAY/api/sessions/$ID" -H "Authorization: Bearer $NAUTO_API_TOKEN"
```

Tools and arguments are those of the MCP server (skill `nauto-browser-agent`), without
`session` in the body; `run_script` and `evaluate` do not exist there and `upload_file`
can read no files. A session
lives on one worker and uses one unit of its capacity; idle sessions close after 15
minutes.

## Scale and operate

- **Scale** by adding workers; there is nothing to register. `GET /api/queues` gives,
  per browser, jobs `waiting` and `running`: scale a browser's workers on `waiting`
  (KEDA's Redis Streams scaler on consumer group `workers`, stream
  `nauto:<queue>:jobs:<browser>`).
- **Stop** workers with SIGTERM: they stop claiming, let running jobs finish for
  `NAUTO_DRAIN_SECONDS`, then leave the rest for other workers. Give containers longer
  than that to stop (compose uses 90 s).
- **Crashes** lose no work: another worker takes over a job whose claim was not renewed
  for `NAUTO_LEASE_SECONDS`; after `NAUTO_MAX_DELIVERIES` the job fails and is kept in
  `nauto:<queue>:dead`. Results are counted once even if a job ran twice.
- **Watch** with `GET /api/workers` (labels, capacity, inflight, draining) and the web UI
  (Runs page: workers, live view of each job, logs, cancel).

## Diagnose

| Symptom | Check |
|---|---|
| Run stays `queued` | `GET /api/workers`: is any live worker serving that browser label? `GET /api/queues` |
| Jobs fail with `BROWSER_NOT_INSTALLED` | The worker image lacks that browser; change its `NAUTO_LABELS` or the image |
| `ModuleNotFoundError` on the cluster only | The package is not installed in the worker image |
| `POLICY_BLOCKED` | Workers block private networks by default |
| 401 / 403 | Token missing or wrong; 403 on script edits means `NAUTO_SCRIPTS_DIR` is unset (read-only) |
| 503 / 504 | Redis unreachable / no worker answered a session call in time |
| Same job ran twice | Expected after a worker crash or lease expiry; the result counts once. Make tasks idempotent |

Not built yet: using the cluster as a pytest grid (`--browser` remote), MCP over HTTP on
the gateway, S3 artifacts, OpenAPI, Prometheus metrics, Helm/KEDA charts.
