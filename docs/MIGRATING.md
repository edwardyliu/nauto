# Migrating to nauto 3

nauto 3 keeps nauto 2's scripts working: a `@nauto.task` that ran on nauto 2 runs on
nauto 3 unchanged, unless one of its selectors matches several elements (see
[strict selectors](#strict-selectors)). The rest of this page lists what moved, what
was removed and what to do instead.

nauto 3 needs **Python 3.12 or later** (3.12 to 3.15 are tested); nauto 2 ran on 3.11.

- [What is new](#what-is-new)
- [Scripts and the library](#scripts-and-the-library)
- [The command line](#the-command-line)
- [The job service is now the cluster](#the-job-service-is-now-the-cluster)
- [Removed](#removed)
- [From `.nauto` scripts and nauto 1](#from-nauto-scripts-and-nauto-1)

## What is new

- **Browsers.** Chrome, Edge, Firefox, Safari/WebKit and Chromium-based browsers such as
  Opera, through Playwright or through WebDriver BiDi (`firefox@webdriver`,
  `chrome@webdriver`, `safari`). `--browser` (repeatable), `browsers=[...]`,
  `NAUTO_DRIVER`. See [BROWSERS.md](BROWSERS.md).
- **Tests.** A pytest plugin with a `page` fixture, `nauto.expect` and a browser matrix.
  See [TESTING.md](TESTING.md).
- **Agents.** `nauto mcp` (an MCP server), `page.snapshot()` with refs, recording and
  `browser.export("python" | "pytest" | "json")`, `nauto.SessionManager`,
  `nauto.connect(endpoint)`. See [MCP.md](MCP.md). Agent skills ship with the package:
  `nauto skills install`; references for agents: `nauto docs`.
- **Errors** carry a stable `code`, a `hint` and `details` (`error.to_dict()`); list:
  `nauto docs errors`.
- **The cluster** spreads one run over many workers and browsers. See
  [CLUSTER.md](CLUSTER.md).

## Scripts and the library

Everything exported by `nauto` (`nauto.task`, `nauto.Page`, `nauto.run`,
`nauto.RunnerConfig` ...) keeps its name. Code that imported from nauto's modules moves:

| nauto 2 | nauto 3 |
|---|---|
| `nauto.automation.aio`, `.sync`, `.bridge`, `.context` | `nauto.api.aio`, `.sync`, `.bridge`, `.context` |
| `nauto.automation.standalone` | `nauto.engine.standalone` (`nauto.browser`, `nauto.async_browser`) |
| `nauto.config` | `nauto.core.config` |
| `nauto.errors`, `nauto.events`, `nauto.results` | `nauto.core.errors`, `nauto.core.events`, `nauto.core.results` |
| `nauto.ir`, `nauto.template`, `nauto.parsers` | `nauto.workflows.ir`, `nauto.workflows.template`, `nauto.workflows.parsers` |
| `nauto.jobs` | `nauto.engine.jobs` |
| `nauto.engine.network`, `.egress`, `.redact`, `.artifacts`, `.matching` | `nauto.core.network`, `.egress`, `.redact`, `.artifacts`, `.matching` |
| `nauto.engine.backend`, `nauto.engine.playwright_backend` | the driver port, `nauto.drivers.base`, and `nauto.drivers.playwright` |
| `nauto.server.*` | `nauto.cluster.*` (see below) |
| `python -m nauto.automation._generate` | `python -m nauto.api._generate` |

Behaviour and API changes:

- <a id="strict-selectors"></a>**Strict selectors.** In scripts and tests an action, or a
  read of a single value, whose selector matches several elements now fails with
  `AMBIGUOUS_LOCATOR` (listing the matches) instead of using the first. Make the
  selector specific, or pick one: `page.find(".item").first.click()`, `.nth(2)`,
  `.filter(has_text="Mug")`. To restore nauto 2's behaviour everywhere, set
  `NAUTO_STRICT_SELECTORS=false` (or `strict_selectors=False`). Workflows still use the
  first match.
- **Playwright objects.** `page.playwright_page` and `browser.playwright_context` are
  gone. Async code can reach the driver's own object with `native`
  (`AsyncPage.native`), which is a Playwright page only with the Playwright driver.
  `Element.locator` is now nauto's `nauto.Locator`, not Playwright's.
- **Errors.** Exception classes are unchanged; each error now has `code`, `hint` and
  `details`. Code that parsed messages should test `error.code` instead.
- **Unsupported features fail clearly.** Using something the browser's driver cannot do
  (a PDF in Firefox, downloads over WebDriver) raises `UnsupportedError` (`UNSUPPORTED`).
- **Reports.** `JobResult.browser` says which browser ran a job; with several browsers,
  job names end in `@<browser>` and JUnit class names carry the browser.

## The command line

- New: `--browser NAME` (repeatable) on `nauto run` and `nauto submit`, and the
  commands `nauto mcp`, `nauto docs` and `nauto skills`.
- `nauto worker --burst` is gone: workers run until stopped and drain on SIGTERM.
- `nauto serve` and `nauto worker` need the `cluster` extra (`server` still works as an
  alias): `pip install "nauto[cluster]"`.

## The job service is now the cluster

The RQ/Flask job service (`nauto.server`) is replaced by `nauto.cluster`: a Starlette
gateway and workers that pull jobs from Redis Streams, one stream per browser.

| nauto 2 | nauto 3 |
|---|---|
| `POST /api/run`, `GET /api/tasks`, `GET /api/tasks/<id>` | `POST /api/runs`, `GET /api/runs`, `GET /api/runs/<id>` |
| request `variables` | `inputs` (task inputs or workflow variables), plus `rows` and `browsers` |
| one RQ task per request, run by one worker | one job per row and browser, spread over every worker |
| `NAUTO_CATALOG_DIR`, the bundled `DELTA`/`TEST` catalog | the script library, `NAUTO_SCRIPTS_DIR` (workflows and scripts) |
| `NAUTO_SMTP_*`, `NAUTO_ALLOWED_RECIPIENT_DOMAINS`, emailed reports | removed: read results from `GET /api/runs/<id>/results` or `nauto submit` |
| `NAUTO_INTERNAL_ENVS`, `NAUTO_FRAME_TTL` | removed (frames are kept only while someone watches a job) |
| `NAUTO_RESULT_TTL` default 1 day, `NAUTO_MAX_ROWS` 500 | 7 days, 1000 |
| — | `NAUTO_LABELS`, `NAUTO_CAPACITY`, `NAUTO_LEASE_SECONDS`, `NAUTO_MAX_DELIVERIES`, `NAUTO_DRAIN_SECONDS`, `NAUTO_ARTIFACTS_DIR` |

Unchanged: `NAUTO_REDIS_URL`, `NAUTO_QUEUE`, `NAUTO_API_TOKEN` (and the web UI's
sign-in), `NAUTO_TRUSTED_HOSTS`, `NAUTO_SCRIPTS_DIR`, `NAUTO_UI_DIR`,
`NAUTO_TASK_TIMEOUT`, `NAUTO_SESSION_TTL`, `NAUTO_SECRET_*`. In `compose.yaml` the
`api` service is now `gateway`; `worker` scales with `docker compose up --scale
worker=N`. Runs queued by nauto 2 are not migrated: let them finish before upgrading.

## Removed

- The orders and users endpoints and the orders screens of the web UI, `/api/job`,
  `/api/scan`, `/api/keys`, and the `DELTA`/`TEST` catalog. The catalog's example script
  is `examples/library/page_report.py`.
- Emailed reports (SMTP settings).
- Reading nauto 1 journal files (below).

## From `.nauto` scripts and nauto 1

**`.nauto` scripts** (the Python-like language of nauto 2.0's preview) are real Python
now. Rewrite one as a `@nauto.task` function: `goto(url)` becomes `page.goto(url)`,
`extract(...)` plus `${name}` becomes `value = page.text(...)`, and `log(...)` becomes
`nauto.log(...)`. The guide has a
[translation table](SCRIPTING.md#19-moving-from-nauto-scripts).

**nauto 1 journals** (`{"name", "env", "commands": [...]}`) are no longer read: loading
one fails with a hint. Convert them once with nauto 2 (install this repository at commit
`e33d18f`, then `nauto compile old.json > new.json`).

**nauto 1 code**: `project.server.tasks.ina` (`Job`, `Task`, `Command`, `Driver`) becomes
Python tasks (`nauto.task`, `nauto.Page`), or `nauto.Workflow` with the step classes in
`nauto.workflows.ir`, `nauto.Job` and `nauto.Runner`. `python -m project.server` and
`manage.py run_worker` become `nauto serve` and `nauto worker`; `nauto.sh` and the
geckodriver download become `playwright install` or an installed browser. Undefined
variables fail the step instead of printing `N/F`; failed steps fail the job; each row
runs in an isolated session, in parallel.
