<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# The nauto command line

Exit codes: 0 success, 1 a job failed, 2 invalid input or configuration,
130 interrupted. Settings also come from `NAUTO_*` variables (settings.md).

## `nauto run`

run a Python script's task, or workflows

| Argument | Meaning |
|---|---|
| `FILE...` |  |
| `-f, --format FORMAT` | workflow format (default: from extension) |
| `--task NAME` | the task to run (when there are several) |
| `--var NAME=VALUE` | set a task input (or workflow variable); repeatable |
| `--secret NAME` | read secret NAME from the environment and mask it in all output |
| `--data FILE` | CSV/TSV/JSON rows: one run per row, the row's values as inputs |
| `--chain` | workflows: run all of them in one job (one browser session) per row |
| `--fail-fast` | stop starting jobs after a failure |
| `--browser NAME` | chromium, chrome, msedge, firefox, webkit ...; repeat it to run everything in each browser |
| `--channel CHANNEL` | use an installed browser: chrome, msedge, ... |
| `--headed` | show the browser |
| `--headless` | hide the browser |
| `--slow-mo MS` | pause before each browser operation |
| `--no-sandbox` | disable Chromium's sandbox (only inside an isolated container) |
| `--proxy URL` | send browser traffic through a proxy |
| `--storage-state FILE` | start every run with the cookies and storage saved by Browser.save_state() |
| `-j, --concurrency, --parallel CONCURRENCY` | jobs at once (4) |
| `--pods PODS` | browser processes (default: derived) |
| `--contexts-per-pod CONTEXTS_PER_POD` | jobs per browser process (default 4) |
| `--retries JOB_RETRIES` | re-run a job after a browser crash (default 1) |
| `--timeout STEP_TIMEOUT` | per action (default 10) |
| `--navigation-timeout NAVIGATION_TIMEOUT` | per navigation (default 30) |
| `--job-timeout JOB_TIMEOUT` | per job (default 600) |
| `--allow-host PATTERN` |  |
| `--deny-host PATTERN` |  |
| `--block-private-networks` |  |
| `--block-resources TYPES` | skip loading e.g. image,font,media,stylesheet |
| `--artifacts DIR` | screenshots, downloads and traces (default ./nauto-artifacts) |
| `--trace TRACE` | record a Playwright trace per job (open with: playwright show-trace FILE) |
| `--report FILE` | write a JSON report |
| `--junit FILE` | write a JUnit XML report |
| `-q, --quiet` | only print the summary line |
| `-v, --verbose` | also print every step |

## `nauto validate`

check scripts and workflows

| Argument | Meaning |
|---|---|
| `FILE...` |  |
| `-f, --format FORMAT` | one of json, xml, csv, tsv |

## `nauto new`

create a Python script from a template

| Argument | Meaning |
|---|---|
| `FILE.py` |  |
| `--force` | overwrite an existing file |

## `nauto submit`

run a script on a nauto cluster

| Argument | Meaning |
|---|---|
| `FILE.py` |  |
| `--server SERVER` | gateway URL (default: $NAUTO_SERVER or http://127.0.0.1:5000); the access token is read from $NAUTO_API_TOKEN |
| `--task NAME` | the task to run (when there are several) |
| `--var NAME=VALUE` |  |
| `--data FILE` | CSV/TSV/JSON rows |
| `--browser NAME` | run in this browser (repeat for several); default: the cluster's |
| `--detach` | print the run id and return at once |

## `nauto compile`

print a workflow file as canonical JSON

| Argument | Meaning |
|---|---|
| `FILE` |  |
| `-f, --format FORMAT` | one of json, xml, csv, tsv |

## `nauto actions`

list workflow actions or describe one

| Argument | Meaning |
|---|---|
| `ACTION` |  |

## `nauto mcp`

run the MCP server: browser sessions as tools for AI agents (nauto[mcp])

| Argument | Meaning |
|---|---|
| `--transport TRANSPORT` | one of stdio, http |
| `--host HOST` | HTTP transport: address to listen on |
| `--port PORT` | HTTP transport: port |
| `--token TOKEN` | HTTP transport: require 'Authorization: Bearer TOKEN' (default $NAUTO_MCP_TOKEN) |
| `--browser NAME` | default browser |
| `--headed` | show the browser windows |
| `--allow-code` | enable run_script (Python) |
| `--allow-evaluate` | enable evaluate (page JavaScript) |
| `--allow-path DIR` | a directory upload_file may read from; repeatable |
| `--allow-host PATTERN` |  |
| `--deny-host PATTERN` |  |
| `--block-private-networks` | keep pages away from private and local addresses |
| `--max-sessions MAX_SESSIONS` |  |
| `--idle-timeout S` | close idle sessions |
| `--artifacts DIR` | where screenshots go |

## `nauto serve`

run the cluster gateway: API, live view, web UI (nauto[cluster])

| Argument | Meaning |
|---|---|
| `--host HOST` |  |
| `--port PORT` |  |

## `nauto worker`

run a cluster worker (nauto[cluster])

## `nauto docs`

print a reference generated from the code (api, actions, tools ...)

| Argument | Meaning |
|---|---|
| `NAME` | the page to print; without it, list the pages |
| `--write` | source checkout: regenerate skills/ and llms.txt |
| `--check` | source checkout: fail if a generated file is stale |

## `nauto skills`

list or install the agent skills

| Argument | Meaning |
|---|---|
| `ACTION` | one of list, path, install |

## `pytest` options (the nauto plugin)

`--browser NAME` (repeatable), `--headed`, `--slow-mo MS`, `--base-url URL`,
`--nauto-trace {off,on,retain-on-failure}`, `--nauto-artifacts DIR`.
