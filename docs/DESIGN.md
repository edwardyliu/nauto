# nauto design

This document describes how nauto 2 is built and why. For usage, see the
[README](../README.md).

- [1. Goals](#1-goals)
- [2. Architecture](#2-architecture)
- [3. Input pipeline](#3-input-pipeline)
- [4. Execution model](#4-execution-model)
- [5. Concurrency, pods and scaling](#5-concurrency-pods-and-scaling)
- [6. Security model](#6-security-model)
- [7. Failure handling and recovery](#7-failure-handling-and-recovery)
- [8. Decisions and trade-offs](#8-decisions-and-trade-offs)
- [9. Testing strategy](#9-testing-strategy)

## 1. Goals

1. **Scripts are plain Python.** Automation is written as ordinary Python functions
   (`@nauto.task`) against a complete browser API (`nauto.Page`). The same file runs with
   `python script.py`, with `nauto run`, and on the job service, unchanged.
2. **Library first.** Everything is importable (`import nauto`) with no framework
   overhead: no server, no queue, no global state, no logging configuration.
3. **One engine.** Python tasks and declarative workflows (JSON, XML, CSV, compiled to a
   typed intermediate representation) run on the same runner, pods, network policy,
   events, live view and results.
4. **Parallel by default.** Jobs run concurrently in isolated browser contexts hosted by a
   pool of browser processes ("pods"); the job service adds workers for scale.
5. **Honest about code.** Scripts are code: the job service treats them as trusted code
   from authenticated users, never runs them to inspect them, and runs them in a separate,
   minimal process. Declarative documents never execute code.
6. **Honest results.** Every action produces a recorded outcome; nothing is swallowed.

## 2. Architecture

```mermaid
flowchart LR
    subgraph inputs[Inputs]
        PY[".py scripts<br/>@nauto.task functions"]
        DOCS[".json / .xml / .csv<br/>(and v1 journals)"]
    end

    subgraph library["nauto (library)"]
        T["scripting<br/>task · loader · analyze · log · secret"]
        P["parsers → IR<br/>Workflow + 40 typed steps"]
        J["Job<br/>TaskRun · WorkflowRun"]
        R["Runner<br/>scheduler · run events · live view"]
        TX["TaskExecutor<br/>threads + sync bridge"]
        X["Executor<br/>templates · policy · retries"]
        A["automation API<br/>Page · Element · Frame · Browser<br/>(async core, generated sync)"]
        POOL["BrowserPool<br/>pods · capacity · recycling"]
        PB["Driver port → PlaywrightDriver<br/>sessions · contexts · tracing"]
        EP["EgressProxy<br/>network policy"]
        RES["Results<br/>JobResult · RunReport"]
    end

    subgraph framework["Framework layers"]
        CLI["nauto CLI / nauto.main()<br/>run · validate · new · submit"]
        API["nauto.server<br/>Flask API + web UI"]
        Q[("Redis<br/>queue (JSON) + task store")]
        W["nauto worker<br/>RQ + TaskPublisher"]
        H["script host process<br/>(Python tasks)"]
    end

    B["Chromium / Firefox / WebKit"]

    PY --> T --> J
    DOCS --> P --> J
    J --> R
    R --> TX --> A
    R --> X --> A
    A --> PB
    R --> POOL --> PB --> B
    PB -. "pods launched behind" .-> EP -. "every connection" .-> B
    R --> RES
    CLI --> T & P & R
    API -->|"static analysis only"| T
    API --> Q --> W
    W -->|"workflows"| R
    W -->|"Python: JSON-lines pipe"| H --> R
    W -. "progress" .-> Q -. "GET /api/tasks/..." .-> API
```

### Layers and dependency rule

nauto 3 reorganised the library around a driver port; see
[V3-ARCHITECTURE.md](V3-ARCHITECTURE.md) for the target design and the phases still to come.

| Layer | Package | Depends on | Purpose |
|---|---|---|---|
| Core | `nauto.core` | pydantic | Errors with codes, configuration and option groups, results, run events, locators, browser specs, capabilities, network policy and egress proxy, artifacts, redaction |
| Drivers | `nauto.drivers` | core (+ the backend library) | The driver port (`drivers/base.py`) and its adapters: `playwright` (the only module importing Playwright), `webdriver` (WebDriver BiDi) and `fake` (in memory) |
| Workflows | `nauto.workflows` | core, defusedxml | The typed step model (IR), `${var}` templates, JSON/XML/CSV parsers, the v1 importer |
| API | `nauto.api` | core, the driver port | `AsyncPage` ... and the generated sync `Page` ..., run context, sync bridge |
| Engine | `nauto.engine` | all of the above | Sessions, pool, runner, workflow and task executors, jobs, standalone sessions |
| Scripting | `nauto.scripting` | core, API, engine | Tasks, input conversion, static analysis, script loading, `log`, `secret`, local runs, the script host |
| Library API | `nauto` | all of the above | `task`, `Page`, `run`, `main`, `browser`, `load`, `Job`, `Runner`, `Locator`, results |
| Testing | `nauto.testing` | library, pytest | The pytest plugin (registered as a `pytest11` entry point) |
| Agents | `nauto.mcp` (extra) | library, the MCP SDK | The MCP server |
| Framework | `nauto.cli`, `nauto.client` | library | Command line, reports (JSON, JUnit), `nauto submit` |
| Service | `nauto.server` (extra) | library, Flask, RQ, Redis | HTTP API, queue workers, script host driver, email reports, web UI |

Dependencies only point downwards: the library never imports the CLI or the service, the
API reaches browsers only through the driver port, and only `nauto.drivers.playwright`
imports Playwright. `tests/unit/test_architecture.py` checks every import. The service is
an optional extra (`pip install 'nauto[server]'`).

### Module map

| Module | Responsibility |
|---|---|
| `core/errors.py` | Exception hierarchy with stable `code`, `hint`, `details` and `to_dict()` |
| `core/config.py`, `core/options.py` | `RunnerConfig`, `NetworkPolicy`, `NAUTO_*` loading; the `LaunchOptions` and `ContextOptions` drivers receive |
| `core/locators.py` | `Locator`: typed selector parts, the selector-string parser |
| `core/specs.py`, `core/capabilities.py` | `BrowserSpec` (`chrome`, `firefox@webdriver` ...), `Capability`/`Capabilities` |
| `core/results.py`, `core/events.py` | Result models (JSON-serialisable); `RunEvent`, `EventEmitter` |
| `core/network.py`, `core/egress.py` | Network policy checks and the enforcing proxy |
| `core/artifacts.py`, `core/redact.py`, `core/environment.py` | Safe artifact files, secret redaction, the scrubbed browser environment |
| `drivers/base.py` | The port: `Driver`, `BrowserHandle`, `ContextHandle`, `PageHandle`, conditions, events |
| `drivers/playwright/` | Playwright adapter: launch arguments, contexts, pages, locator compilation, error translation with codes |
| `drivers/webdriver/` | WebDriver BiDi driver: connection, launchers (Firefox directly; chromedriver, msedgedriver, safaridriver), the in-page engine (`injected.js`) and the handles |
| `drivers/fake.py` | In-memory driver that records every call (unit tests, users' tests) |
| `workflows/ir.py` | Step classes (`Goto`, `Click`, `DragAndDrop`, ...), `Workflow`, action registry and aliases, templated-field metadata |
| `workflows/template.py` | Single-pass `${name}` substitution and per-step rendering with re-validation |
| `workflows/parsers/` | Limits, alias resolution, positional binding, JSON/XML/CSV readers, v1 importer, data rows |
| `api/aio.py` | `AsyncBrowser`, `AsyncPage`, `AsyncFrame`, `AsyncElement`, `Response`, `each` |
| `api/sync.py`, `api/_generate.py` | The synchronous classes, generated from `aio.py` |
| `api/snapshot.js`, `api/recording.py` | Page snapshots with refs; recorded actions and their export as scripts, tests and workflows |
| `engine/manager.py` | `SessionManager`: named, long-lived sessions (agents, MCP) |
| `mcp/server.py` | The MCP server (`nauto mcp`): tools, resources, safety gates, stdio and HTTP |
| `api/expect.py` | `nauto.expect`: web-first assertions over the `assert_*` methods |
| `testing/plugin.py` | The pytest plugin: `page`/`browser` fixtures per `--browser`, marks, failure screenshots and traces |
| `api/bridge.py` | `Bridge` (coroutines on the browser loop for other threads), `LoopThread` |
| `api/context.py` | `RunContext`: step recording, error location, logs, artifacts, secrets, cancellation, strictness |
| `engine/sessions.py` | `Browsers` (driver + egress proxy, pod launches) and `Session` (one context per job) |
| `engine/runner.py` | Worker coroutines, job attempts, retries, timeouts, fail-fast, live view, traces |
| `engine/pool.py` | Pods: lazy launch, capacity, recycling, crash retirement, shutdown |
| `engine/executor.py` | Workflow steps performed through the API, step lifecycle and result recording |
| `engine/tasks.py` | `TaskExecutor`: inputs, threads, results, tracebacks for Python tasks |
| `engine/jobs.py` | `Job`, `WorkflowRun`, `TaskRun`, `Job.matrix`, `Job.task_matrix` |
| `engine/standalone.py` | `nauto.browser()`, `nauto.async_browser()` |
| `scripting/task.py` | `@task`, `Task`, parameters and text-to-type input conversion |
| `scripting/analyze.py` | Static analysis: tasks, inputs and syntax errors from the syntax tree (never runs code) |
| `scripting/loader.py` | Loading (executing) a script file and finding its tasks |
| `scripting/log.py`, `scripting/secrets.py` | `nauto.log`, `nauto.secret` |
| `scripting/local.py` | `nauto.run()` for tasks |
| `scripting/host.py` | The script host process (JSON-lines protocol) |
| `cli.py`, `client.py`, `logconfig.py` | CLI, `nauto submit`, structured logging |
| `server/` | Settings, catalog and script library, request validation, planning, tasks, script host driver (`hosting.py`), task store and publisher (`store.py`), editor reference, report/email, Flask app with token access |


### The job service

```mermaid
sequenceDiagram
    participant U as Web UI
    participant A as API (Flask)
    participant R as Redis
    participant W as Worker (RQ)
    participant P as TaskPublisher thread
    U->>A: POST /api/run (or /api/job, /api/scan)
    A->>A: validate, plan (fail fast on bad input)
    A->>R: task record "queued" + RQ job (JSON)
    W->>R: take job
    W->>W: validate payload again, load catalog, plan
    W->>P: start: record "running", list jobs "queued"
    loop while the runner (or, for Python, the script host) runs
        W-->>P: RunEvent (on_event: enqueue only)
        P->>R: job states, capped event stream, latest frame per job, heartbeat
    end
    W->>P: finish: passed / failed / error + result rows
    P->>R: final record (expires after result_ttl)
    loop every 1-2 s while the task is open
        U->>A: GET /api/tasks/{id}, …/events?after={cursor}, …/frames/{job}
        A->>R: read (and reconcile dead workers)
    end
```

- **Task store** (`server/store.py`). Per task, under `nauto:<queue>:`, Redis holds:
  - a hash with the record: status, counts, times, title and the result rows (never the
    request payload or its email address);
  - a hash of job states: status, current step, progress, error;
  - a stream of events, capped at 5,000;
  - the newest JPEG of each job, with its own TTL.

  A sorted set lists the newest 1,000 tasks. Everything expires.
- **Publisher.** The runner's `on_event` handler only enqueues. A background thread
  batches events into pipelined Redis writes and keeps only the newest frame of each job.
  It also refreshes a heartbeat every 5 seconds, even while nothing happens. A slow or
  unavailable Redis therefore never stalls browser work, and its errors are logged, not
  raised.
- **Task-level log.** While a task runs, a logging handler copies the worker's warnings
  (retries, crashes, email failures) into the task's event stream. Start and finish notes
  are added there whatever the log level.
- **Reconciliation.** The API checks active tasks against RQ and the heartbeat. A task
  whose RQ job failed, was stopped or vanished, or whose heartbeat is more than 60 seconds
  old, is closed as `error`, and so are its unfinished jobs. A worker that dies mid-task
  is therefore reported within a minute. RQ's own cleanup can take much longer.
- **Script library** (`server/catalog.py`). The catalog combines two sources:
  - The operator catalog, loaded strictly: a broken file is an error.
  - The library in `NAUTO_SCRIPTS_DIR`, one file per script, with ids restricted to
    `[a-z0-9_-]{1,64}` and atomic writes. Broken or conflicting library scripts are
    reported and skipped. Library workflows default to env `CUSTOM` and cannot use
    internal envs.

  Python scripts contribute tasks, found by static analysis (section 3); the API never
  imports them. The API writes the library and reloads the catalog at once. Workers mount
  it read-only and load it per task.
- **Python runs** (`server/hosting.py`, `scripting/host.py`). The worker writes the
  script to a private scratch directory and starts `python -I -m nauto.scripting.host`
  with a scrubbed environment, sends the specification (script, task, runner settings,
  one job per row) on stdin and reads JSON lines back: events, frames (base64 JPEG),
  task-level log lines, then the report. Every message is validated as untrusted (sizes,
  known job ids, JPEG frames, a pydantic-validated report) before the publisher sees it.
  The host runs the jobs with an ordinary `Runner`; `print()` and `logging` output becomes
  log events of the job that produced them. On POSIX the host leads its own process group,
  which is killed when the task ends or exceeds its timeout.
- **Access** (`server/app.py`). With `NAUTO_API_TOKEN` set, every `/api/*` call except
  health and session management needs `Authorization: Bearer <token>` or the session
  cookie: an HMAC of a fixed label keyed with the token (HttpOnly, SameSite=Strict, so
  rotating the token signs every browser out). Comparisons are constant-time and a wrong
  token costs a one-second delay. `nauto serve` refuses non-loopback addresses without a
  token.
- **Web UI** (`client/`). React with MUI, themed in `theme.jsx`: light and dark colour
  schemes are each chosen rather than inverted, served as CSS variables, and status colours
  always come with an icon and a label. It polls instead of keeping SSE or WebSocket
  connections, because waitress serves one request per thread: the task list every 2 s
  (10 s when idle), an open task and its events every second (with a cursor), and the
  selected job's frame as an `<img>` refreshed every second. A task seen as active that
  becomes terminal triggers a notification.

## 3. Input pipeline

nauto takes two kinds of input. **Python scripts** are code: they are run, either
locally (`nauto run`, `python script.py`, `nauto.load_script`) or in a worker's script
host, and inspected without running only by static analysis. **Declarative documents**
(JSON, XML, CSV, v1 journals) are data: they are parsed into the IR and never execute
anything.

### Python scripts

- **Tasks** (`scripting/task.py`). `@nauto.task` wraps a function in a `Task` that is
  still callable as the function. Its signature is checked at decoration time (the first
  positional parameter receives the page; no `*args`; positional-only inputs refused) and
  its annotations resolved with `typing.get_type_hints`, falling back to builtin names or
  `Any` when a name exists only for type checkers. `Task.bind()` checks inputs (unknown and
  missing names) and converts text values to the annotated type: numbers, booleans,
  paths, dates and times, sequences (comma-separated or JSON), mappings (JSON), literals,
  enums and optionals. Typed values passed from Python are left alone.
- **Static analysis** (`scripting/analyze.py`). For the job service, `analyze()` reads
  tasks from `ast.parse` output only: top-level functions decorated with `@nauto.task` or
  an imported alias of it, with literal options, plus parameter names, annotation and
  default source text, docstrings, `async`ness and `**kwargs`. Sources over 1 MB, syntax
  errors (with line and column), `RecursionError` and `MemoryError` become `ParseError`.
  Nothing from the script is executed, so the API can list, validate and plan runs of
  untrusted text safely.
- **Loading** (`scripting/loader.py`). `load_script()` executes a file as a module with a
  private name (so `if __name__ == "__main__"` blocks do not run), with the script's
  directory first on `sys.path` locally, or the script library appended in the host.
  Syntax and import errors become `ScriptError` naming the script's line.

### Declarative documents

```mermaid
flowchart TD
    F["file or string"] --> L{"size ≤ max_bytes?<br/>UTF-8?"}
    L -- no --> E1["ParseError"]
    L -- yes --> D{"format"}
    D -- json --> J1["json.loads<br/>no duplicates · no NaN · depth limit"] --> J2{"has 'commands'?"}
    J2 -- yes --> LG["legacy importer"]
    J2 -- no --> J3["workflow objects"]
    D -- xml --> X1["defusedxml<br/>no DTD · no entities · no external refs"] --> X2["elements → fields"]
    D -- csv --> C1["csv.reader strict"] --> C2["generic + named columns"]
    J3 & X2 & C2 & LG --> S["build_step()<br/>alias · positional binding · pydantic validation"]
    S --> W["build_workflow()"] --> LIM{"step & workflow limits"} --> IR["list[Workflow]"]
```

### The IR

A `Workflow` is a name, an optional `env` label, default `variables` and a tuple of
steps. Each step is a frozen pydantic model discriminated by `action`, with strict field
types (`extra="forbid"`), so a typo is an error rather than a silently ignored field.
Every step also has `label`, `timeout` (seconds), `optional` and `retries`.

Forty actions cover navigation (`goto`, `reload`, `back`, `forward`), mouse (`click` with
any button and modifiers, `double_click`, `hover`, `mouse_move`, `mouse_down`/`mouse_up`,
`drag` by offset, `drag_and_drop`, `scroll`), keyboard and forms (`type`, `fill`, `clear`,
`press`, `key_down`/`key_up`, `select`, `check`/`uncheck`, `focus`), DOM events
(`dispatch`), waits (`sleep`, `wait_for`, `wait_for_url`, `wait_for_load_state` including
`networkidle`), auto-retrying assertions (`assert_*`), and data/artifacts (`extract`,
`log`, `set`, `snapshot`, `screenshot`). `ir.ACTIONS` is the registry; `nauto actions`
prints it, and a test asserts that every action is documented and handled.

The IR is deliberately **linear**: no branches or runtime loops. Steps that may fail
(cookie banners, optional pop-ups) are marked `optional`. This keeps workflows
declarative across all formats, makes them statically analysable (step counts, templated
fields) and keeps execution deterministic. Automation that needs to branch on the page is
what Python scripts are for.

### Formats

| Format | Shape | Notes |
|---|---|---|
| JSON | `{"name", "steps": [{"action": ..., field: ...}]}`, a list, or `{"workflows": [...]}` | Canonical IR serialisation; `nauto compile` prints it |
| XML | `<workflow>` with one element per step; attributes are fields; text fills the action's body field | `<variables><var name="x">v</var></variables>` |
| CSV | One step per row; `target`/`value` bind the first two positional parameters; `options` takes `k=v;k=v`; any field can be a column; `workflow` column groups rows; `var` rows declare defaults | Cells are trimmed; `#` rows are comments |
| v1 journal | `{"name", "env", "commands": [[LABEL, target-or-{target, argv}], ...]}` | Translated by an explicit command table (see `parsers/legacy.py`) |

All formats share alias resolution (`right_click` → `click(button="right")`,
`refresh` → `reload`, ...) and positional binding. Positional specs may mark an optional
leading parameter (`press("Enter")` vs `press("#q", "Enter")`).

### Templates

`${name}` is resolved just before a step runs, from (lowest to highest precedence)
workflow defaults, job variables and secrets, values set earlier in the same job, and the
run's own variables. Substitution is a single pass: values are inserted verbatim and never
re-expanded, so scraped or user-supplied data cannot inject further placeholders (v1
re-expanded via repeated `str.replace`). `$$` is a literal `$`. Undefined variables fail
the step with the list of defined names. Only fields marked `TEMPLATED` in the IR are
rendered, and the rendered step is re-validated.

## 4. Execution model

### Jobs

A **job** runs one or more workflows **in order in one fresh, isolated browser context**
(cookies, storage, cache and page shared between those workflows, nothing shared with
other jobs). This models "log in, then do things as that user". `Job.matrix` expands
workflows × data rows into jobs, either one job per (row, workflow) or, with `chain=True`,
one job per row running every workflow.

### Step lifecycle

```mermaid
sequenceDiagram
    participant R as Runner worker
    participant P as BrowserPool
    participant B as Browsers (driver)
    participant E as Executor
    participant D as AsyncPage (API)
    R->>P: acquire lease (wait for capacity / launch pod)
    R->>B: open_session(pod) → new context + page
    loop each workflow, each step
        R->>E: run step
        E->>E: render ${vars} → re-validate
        E->>D: the step's API call (goto → page.goto ...) within a safety-net timeout
        D->>D: network policy (goto), then the driver port
        D-->>E: value, artifact or a nauto error (with a code)
        E->>E: retries · optional → ignored · record StepResult (redacted)
    end
    R->>B: close context (finally, shielded)
    R->>P: release lease (crashed pod → retired)
    R-->>R: JobResult
```

- **Smart waits.** Element actions use Playwright's auto-waiting (attached, visible,
  stable, enabled, receives events) and `assert_*` steps retry until their timeout. This
  is the main defence against timing flakiness; `sleep` exists but is discouraged.
- **Timeouts.** Each step gets `timeout` (or the runner's step/navigation default) passed
  to Playwright plus an `asyncio.timeout` safety net five seconds longer. Each job has a
  hard `job_timeout`.
- **Statuses.** `passed`; `failed` (the workflow stops and later steps become `skipped`);
  `ignored` (an `optional` step failed and the workflow continued).
- **Retries.** `retries` re-attempts a failing step with a short backoff. Template and
  policy errors are deterministic and are not retried.
- **Failure evidence.** With `screenshot_on_failure`, the page is captured when a step
  fails.
- **Selectors.** CSS by default, `xpath=`, `text=`, `role=` and other engines by prefix,
  parsed into a driver-neutral `Locator` (`core/locators.py`). Bare XPath (`//`, `/`, `(`,
  `..`) is detected. Workflow steps use the first match, as Selenium did; Python scripts
  are strict by default (see section 8).

### Python tasks

For a `TaskRun`, the runner opens the job's session as for a workflow and hands it to the
`TaskExecutor` (`engine/tasks.py`):

1. **Inputs** are bound and converted; an `InputError` fails the job before any action.
2. The session is wrapped in the **automation API** (`AsyncBrowser` around the context)
   with the job's **`RunContext`**, which is made current (a context variable) so that
   `nauto.log` and `nauto.secret` find the job.
3. **`async def` tasks** are awaited on the runner's loop with an `AsyncPage`. **Plain
   functions** run in a daemon thread with a synchronous `Page`, whose every call is
   submitted to the loop by the `Bridge` (`asyncio.run_coroutine_threadsafe`) and waited
   for in short slices. One loop therefore still drives every browser while scripts read
   as straight-line code, and parallel runs are threads blocked on I/O.
4. Every public action is recorded as a **step** by the `@action` decorator: run events,
   a `StepResult` (the most recent 2,000 per run), a label taken from the selector or URL
   (never a typed value), and Playwright exceptions translated into `ActionError`,
   `TimeoutError` or `CheckError` with a one-line, redacted message. Nested actions (for
   example `fill_form` filling fields) record only the outer step.
5. The **return value** is converted to JSON-compatible data and redacted. An exception
   records a `Type: message (script.py:line)` error, the script's frames of the traceback
   (nauto's, Playwright's, asyncio's and threading's frames are dropped), an error log line
   and a failure screenshot.
6. **Cancellation** (job timeout, Ctrl+C, fail-fast) sets the context's cancelled flag:
   the bridge raises `TaskCancelledError` (a `BaseException`) at the thread's next call,
   or for the call in flight. A thread busy in pure Python cannot be interrupted; it is
   abandoned as a daemon thread, which is why the job service runs scripts in a process it
   can kill.

A task's `retries` re-runs a failed job from scratch in a fresh session (the job's
`retries`), and its `timeout` replaces the runner's `job_timeout`. Task sessions accept
downloads; workflow sessions do not. With `trace` on, every session records a Playwright
trace that is saved as an artifact (always, or only for failed jobs).

The **synchronous API is generated** (`automation/_generate.py`) from the asynchronous
classes: one method per public member, with the same signature and docstring, unwrapping
async objects in arguments and wrapping them in results. A unit test fails when the
checked-in `sync.py` is stale and compares every signature, so the two APIs cannot drift.
`nauto.browser()` runs the same API outside the runner on an event loop in a background
thread (`LoopThread`).

### Run events and live view

`Runner(on_event=handler)` delivers `RunEvent`s as a run progresses: `job_started`,
`workflow_started`, `step_started`, `step_finished`, `log` (from log steps or
`nauto.log`, with their level), `artifact`, `job_finished` and `frame`. A Python task is
reported as one workflow named after the task, whose steps are its actions (their number
is not known in advance, so `steps` is `null`).

- Events are emitted by the runner and executor at the points shown in the step
  lifecycle above. Their data is already redacted, and `to_dict()` is JSON-ready, with
  the identifying keys always winning over event data.
- Handlers may be functions or coroutines. `EventEmitter` logs and swallows handler
  errors, so observers can never fail a run.
- Log steps are also written to the `nauto.script` logger at their level.
- **Live view.** With `live_view_interval` set and a handler present, each job gets a
  frame task. It sends `session.capture_frame()` (a JPEG, quality `live_view_quality`)
  every interval, and one final frame before the context closes, unless the job is being
  cancelled.
- Capture failures (for example mid-navigation) are skipped silently.
- Frames use `caret="initial"` and `animations="allow"`, so capturing never restyles the
  page or fast-forwards animations. An integration test watches a page with a
  `MutationObserver` while frames are taken.
- Live view is off by default for library use. The service turns it on (1 s) because its
  UI shows it.

## 5. Concurrency, pods and scaling

### Concurrency model

One asyncio event loop drives everything. `concurrency` worker coroutines take jobs from
a shared iterator (memory stays flat for any number of jobs), so at most `concurrency`
jobs run at once. Browser automation is I/O-bound from Python's point of view (each call
is an IPC round trip to the Playwright driver and browser), so a single process can
drive many contexts: in the benchmarks below the Python process used 3 to 7 % of one
core.

### Pods

A **pod** is one browser process hosting up to `contexts_per_pod` concurrent contexts.
The pool has `pods` slots (default `ceil(concurrency / contexts_per_pod)`).

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Launching: acquire() and no pod has capacity
    Launching --> Ready: launch ok (waiting leases granted)
    Launching --> Idle: launch failed (BrowserLaunchError to every waiter)
    Ready --> Ready: lease / release
    Ready --> Retiring: served ≥ recycle_after
    Ready --> Retiring: disconnected or lease returned unhealthy
    Retiring --> Closed: last lease released
    Closed --> [*]
    note right of Retiring: the slot is freed immediately,<br/>a replacement can launch
```

- **Lazy, packed launches.** A pod launches only when no running *or launching* pod has
  spare capacity. Concurrent requests share an in-flight launch, which runs in its own
  task so a cancelled waiter cannot cancel it for others. Cancelled waiters return their
  reservation.
- **Context per job, browser per pod.** Launching and closing a browser for every job
  (the v1 model) added about 0.6 s per job in the benchmarks below, while a fresh context
  in a running browser is cheap. Pods are reused across jobs; contexts never are (see the
  trade-offs in section 8).
- **Recycling.** After `recycle_after` jobs a pod stops taking work and is closed when
  idle, which bounds the memory growth of long-lived browsers.
- **Crash handling.** A disconnected browser is retired on the next acquire or release;
  the affected job raises `BrowserCrashedError` and is retried on a healthy pod (up to
  `job_retries`).

### Resource cleanup (no zombie browsers)

- Contexts are closed in `finally` blocks with a shielded, time-limited close; leases are
  context-managed; `Runner` is an async context manager whose `close()` closes every pod,
  including draining ones, and stops Playwright.
- Cancellation (Ctrl+C, `fail_fast`, job timeout) propagates as `CancelledError`; nothing
  catches `BaseException`.
- If Python is killed outright, Playwright's driver exits when its parent's pipe closes and
  takes the browsers with it. Containers run with `init: true` to reap orphans.
- Queue workers on POSIX fork one child per task, so a task's browsers and memory cannot
  outlive it.

### Scaling

| Dimension | Knob | Notes |
|---|---|---|
| Jobs in one process | `concurrency`, `contexts_per_pod`, `pods` | Bounded by CPU and memory: every busy context runs its own renderer process(es) |
| Processes / machines | run more `nauto worker` containers | All consume the same Redis queue; `docker compose up --scale worker=N` |
| Per-run speed | `block_resources`, condition waits instead of `sleep` | Skipping images/fonts saves bandwidth and CPU |

Measured on Windows 11, 12 logical CPUs, headless Google Chrome (`channel=chrome`), demo
site served locally (the sign-up workflow, 21 steps). These numbers depend heavily on the
machine and workload:

| Scenario | Jobs | Wall time |
|---|---|---|
| v1 model: new browser per job, sequential (`recycle_after=1`) | 24 | 29.6 s |
| Shared browser, sequential | 24 | 15.6 s |
| `concurrency=4` (1 pod × 4 contexts) | 24 | 8.6 s |
| `concurrency=8` (2 pods) | 24 | 7.8 s |
| Network-bound job (1 s server latency), sequential | 24 | 32.3 s |
| Same, `concurrency=24`, pods already running | 24 | 3.8 s |

CPU-heavy local page work scales until the machine runs out of renderer capacity: new
contexts spawn renderer processes, and first navigations slow down as concurrency rises.
Network-bound work, the common case for real sites, scales much further. A long-lived
runner (service workers, or one `Runner` reused across batches) avoids paying for pod
launches on every run.

## 6. Security model

### Threats considered

| Actor / input | Examples | Primary controls |
|---|---|---|
| Untrusted workflow documents | XML bombs, huge JSON, CSV formulas | defusedxml, size/depth/step limits, strict schemas; documents never execute code |
| Hostile web content | Pages redirecting to `169.254.169.254`, renderer exploits, tracking via WebRTC | Network policy + egress proxy, Chromium sandbox, isolated contexts, no permissions |
| Unauthenticated network clients | Submitting scripts, reading tasks, DNS rebinding or cross-site requests against a local service | Access token (required beyond loopback), HttpOnly SameSite=Strict session cookie, JSON-only bodies, `Host` allow-list, no CORS |
| Script authors (authenticated) | Python scripts: code on the workers by design; careless scripts reading worker credentials, tampering with the queue, leaking secrets | Trusted-code model; separate script host with a scrubbed environment, non-dumpable worker, JSON-only protocol with validation, kill on timeout, Redis password unknown to scripts, container hardening, network-layer egress controls (operator) |
| Text sent for checking | Malicious source in validate/save requests | Static analysis only (`ast.parse`, size limit, recursion guards); the API never imports scripts |
| Untrusted service users | SSRF via URLs in inputs, email spam/injection, request floods | Input validation, private networks blocked by default, recipient allow-list, size limits |
| Library writers | Overwriting files, shadowing catalog workflows | Script ids `[a-z0-9_-]`, atomic writes, name-conflict checks, read-only mounts for workers, `NAUTO_SCRIPTS_DIR` unset means read-only |
| Compromised queue | Malicious payloads in Redis | JSON serialisation (no pickle), worker-side re-validation |
| Secret leakage | Passwords typed into forms, env vars | Redaction, `--secret` from env, scrubbed browser environment, `SecretStr` settings |

### Controls

**Python scripts.** A script is code, and nauto does not pretend otherwise: there is no
"safe subset". The controls are about who may run code and what a script can reach:

- **Who.** The API requires `NAUTO_API_TOKEN` for everything but health and session
  management, and `nauto serve` will not listen beyond loopback without it.
- **Never in the API.** Listing, checking, saving and planning use static analysis; only
  workers execute scripts.
- **Not in the worker.** Each Python task runs in a script host started with
  `sys.executable -I` (no `PYTHON*` variables, user site or current directory on the path)
  and a scrubbed environment: no Redis URL, SMTP password or API token reach it, only
  `NAUTO_SECRET_*` values meant for scripts. On Linux the worker sets
  `PR_SET_DUMPABLE=0`, which RQ's forked work horses inherit, so a same-user process
  cannot read the worker's memory or `/proc/<pid>/environ`; exec resets the flag for the
  host itself. Redis requires a password the host does not know.
- **Narrow channel back.** The host speaks JSON lines on a duplicate of its original
  stdout while file descriptor 1 points at stderr. The worker never unpickles anything,
  bounds line and frame sizes, accepts events only for the jobs it created, accepts only
  JPEG frames and validates the report with pydantic.
- **Bounded lifetime.** The host leads its own process group (POSIX), killed with its
  browsers when the task ends or exceeds `NAUTO_TASK_TIMEOUT`.

What this is not: a sandbox for hostile code. A script can use the network the worker can
reach (the browser network policy does not apply to Python sockets), read files the
worker's user can read, and use the CPU and memory the container allows. Operators who
accept scripts from several people should restrict worker egress at the network layer and
rely on the container limits; the access token decides who is trusted.

**Parsing.** See section 3. Every parser enforces `Limits` (bytes, steps, workflows, rows,
depth). JSON rejects duplicate keys and `NaN`/`Infinity`.
XML is parsed by defusedxml with DTDs, entity declarations and external references
forbidden, which blocks XXE, billion laughs and quadratic blow-up. CSV uses a strict reader
and never evaluates content. The v1 importer dispatches through an explicit table, not
`getattr` (v1's `getattr(driver, label)` let a journal call any driver method).

**Network policy.** `NetworkPolicy` restricts schemes (always only `http`/`https` for
navigation, so `file://`, `chrome://` and `javascript:` are refused), host allow and deny
patterns, and private networks (anything not globally routable: loopback, RFC 1918,
link-local incl. cloud metadata, CGNAT, multicast, reserved; IPv4-mapped IPv6 handled).
Resolution failures are blocked (fail closed).

- `goto` URLs are checked before navigating.
- When the policy filters hosts, each pod is launched behind **`EgressProxy`**, a local
  forward proxy that checks every `CONNECT` tunnel and plain-HTTP request. Browser-level
  interception (`route()`) only sees the first URL of a redirect chain, so a page on an
  allowed host could otherwise 302 the browser anywhere. The integration suite contains
  exactly this test.
- The proxy resolves hosts itself and connects to an address it has just validated (no
  DNS-rebinding window), allows one request per plain-HTTP connection, routes loopback
  through itself (`<-loopback>`), and Chromium is told to send no WebRTC UDP outside the
  proxy and not to use QUIC.
- Residual risk: a full browser compromise could bypass the proxy. Deployments that browse
  untrusted URLs should also restrict egress at the network layer; the compose file puts
  Redis on an internal network.

**Browser isolation.** One fresh incognito-like context per job (no shared cookies,
storage, cache or service workers); downloads only for Python tasks (saved under the
job's artifacts directory); no permissions granted unless a script grants them; dialogs
dismissed unless a script says otherwise. Chromium's OS sandbox is **on by default**
(`chromium_sandbox=True`; Playwright's own default is off). Browsers start with a scrubbed
environment (`PATH`, locale, temp and platform essentials only), so tokens in the
worker's environment are not inherited by browser processes.

**Secrets.** `Job.secrets` / `--secret NAME` (read from the environment, never from argv)
and `nauto.secret()` values are replaced by `***` in outputs, task values, step errors and
labels, extracted values and logs, and are excluded from result variables. Actions never
log typed or filled text. Service settings hold credentials as `SecretStr`.

**Artifacts.** Names (which may come from page titles) are reduced to `[A-Za-z0-9._-]`,
prefixed with a sequence number and written under `<artifacts_dir>/<job>/`, with the
resolved path verified to stay inside. v1 wrote `<page title>.html`, a path traversal.

**Service.**

- JSON bodies only (415 otherwise, which also prevents cross-site form posts), body size
  limit, `Host` allow-list (DNS rebinding against a local service), no CORS, and security
  headers (CSP, `X-Frame-Options`, `nosniff`, `no-referrer`).
- Strict request models, a row limit, an optional recipient domain allow-list, and private
  networks blocked for tasks unless the operator opts out.
- Tasks travel as JSON through RQ (no pickle) and are re-validated by the worker.
- Report CSVs neutralise spreadsheet formulas (`'=...`); HTML emails escape every value;
  the `EmailMessage` API rejects header injection.
- SMTP uses TLS by default.
- Served by waitress; there is no debug mode (v1 ran Flask with `debug=True`, which allows
  remote code execution through the Werkzeug debugger).
- Script editing exists only when `NAUTO_SCRIPTS_DIR` is set. The API validates a script
  before writing it (statically for Python), and the worker re-checks that unsaved scripts
  are allowed and analyses the script again (defence in depth).
- Task records hold titles, counts, job names and result rows. Request payloads and
  report email addresses are not stored.
- Live-view frames are screenshots, with the same exposure as failure screenshots. They
  expire after `frame_ttl`, and `NAUTO_LIVE_VIEW_INTERVAL=none` turns them off.
- The UI's `index.html` is served `no-cache` and its content-hashed assets as immutable,
  so deployments take effect on the next page load.
- **Access token.** `NAUTO_API_TOKEN` (at least 16 characters) protects the API: bearer
  tokens for clients such as `nauto submit`, an HMAC-derived HttpOnly, SameSite=Strict
  cookie for the web UI, constant-time comparison, a delay after a wrong token. There are
  no per-user accounts: everyone with the token is trusted with code on the workers.

**Containers.**

- Non-root `pwuser`, read-only root filesystem, `tmpfs` for `/tmp`, all capabilities
  dropped, `no-new-privileges`, memory and PID limits, `init`.
- Redis requires a password (read from stdin, not argv) and sits on an internal network.
- The API port is published on `127.0.0.1` only.
- Chromium's sandbox needs unprivileged user namespaces, which Docker's default seccomp
  profile blocks. The compose file therefore sets `NAUTO_CHROMIUM_SANDBOX=false` and relies
  on the container boundary. For hostile content, `compose.sandbox.yaml` turns the sandbox
  back on, using Playwright's seccomp profile (Docker's default plus the namespace
  syscalls) and `SYS_CHROOT` in the capability *bounding* set only.
- `SYS_CHROOT` is the one capability the sandbox needs: Chromium chroots renderers inside
  the user namespace it creates. The worker is non-root with `no-new-privileges`, so its
  effective and permitted sets stay empty (`CapEff=0`, `CapBnd=0x40000`).
- With that override, renderers ran in nested PID namespaces with an additional seccomp
  filter, and the read-only filesystem and `no-new-privileges` were unaffected.
- Without `SYS_CHROOT`, or without the profile, Chromium refuses to start rather than
  silently running unsandboxed.

**Verified deployment (Docker Desktop 29.10, 12 CPUs).**

- Image build: about 1m20s from cold, 4.2 GB, of which most is Playwright's base image
  shipping all three engines.
- Example workflows: all four pass in a container, with and without Chromium's sandbox.
- Two workers shared the queue: six concurrent tasks with three users each finished in
  6.4 s.
- An idle worker uses about 40 MiB with three processes: task browsers exit with the
  forked task process.
- With private networks blocked, pages could not reach Redis, the metadata address or
  `file://`, but could reach public HTTPS sites through the egress proxy.
- `docker compose down` completes cleanly in about 5 s.
- Python scripts on the stack: `nauto submit examples/scrape.py` (network capture, a
  download and structured extraction) and `examples/signup.py` with six data rows ran on
  the workers and streamed their logs back to the terminal; the six runs ran in parallel
  in one script host.
- From the web UI: after signing in with the access token, a script was written in the
  editor (its task and inputs shown as it was typed), saved, and run with typed inputs
  and two data rows. Both jobs' live views refreshed every second, with step progress,
  `print()` and `nauto.log()` lines per job, screenshots, the returned values in the
  results and a completion notification.
- A script probing its surroundings on a worker found no Redis, SMTP or API variables in
  its environment, could not read the work horse's or the worker's `/proc/<pid>/environ`
  (`PermissionError`: the worker is non-dumpable), reached Redis's port only without the
  password, and ran as the unprivileged user.
- Without the token, or with a wrong one, the API answered 401; the health check stayed
  open for the container healthcheck.
- Three parallel jobs of a two-workflow document ran in 5.9 s. Live frames were 20 to
  24 kB.
- A worker container killed mid-task was reported as `error` (with its job) after 60 s.

## 7. Failure handling and recovery

| Failure | Behaviour |
|---|---|
| Invalid document | `ParseError` with file, line/column or document path, and a suggestion for typos; nothing runs |
| Python syntax error or invalid task | `ParseError` with line and column from static analysis; the API refuses to save or run it |
| Bad task inputs | `InputError` before any browser starts (locally, and in the API for the job service) |
| Exception in a task | Job `failed` with `Type: message (script.py:line)`, the script's traceback, an error log line and a failure screenshot |
| Script fails to load on a worker | The task ends as `error` with the script's line; its jobs are closed |
| Script host crashes or hangs | The task ends as `error` (exit code and the end of stderr, or the timeout); the process group is killed |
| Step error / timeout / failed assertion | Step `failed`, later steps `skipped`, failure screenshot, job `failed`; other jobs unaffected |
| `optional` step fails | Step `ignored`, workflow continues |
| Flaky step | `retries` with backoff |
| Undefined variable / policy violation | Step `failed` immediately (no retry), message names the problem |
| Job exceeds `job_timeout` | Running step `failed` ("job timed out"), rest `skipped`, context closed |
| Browser crash mid-job | Pod retired, job retried on a healthy pod up to `job_retries`, then `failed` with the reason |
| Browser launch failure | Every waiting job gets `BrowserLaunchError`; retried per `job_retries`; slot relaunchable |
| `fail_fast` | No new jobs start after the first failure; unstarted jobs `skipped` |
| Ctrl+C / cancellation | In-flight jobs cancelled, all contexts and pods closed, exit code 130 |
| Redis down | API answers 503 JSON; health endpoint reports `degraded` |
| Catalog file edited | Workers read the catalog per task; the API reloads it within 5 s, keeps the previous catalog if the new one is invalid, and logs why |
| Earlier workflow in a session fails | Later workflows of that user are `skipped`; the report row says which workflow and step failed and why |
| SMTP failure | Task still succeeds; summary says `emailed: false`; error logged |
| Worker task exceeds `task_timeout` | RQ stops the task (in a forked work horse on POSIX, with a timer-based timeout on Windows); the task is closed as `error` with the reason |
| Task cannot start (invalid payload or catalog, unsaved scripts disabled) | The worker records `error` with the reason before RQ marks the job failed |
| Worker dies mid-task (killed, out of memory, host lost) | Heartbeats stop; the API closes the task and its unfinished jobs as `error` after 60 s |
| Redis unavailable while a task runs | Progress updates are dropped and logged; the run continues |
| Event handler raises | Logged; the run continues |
| Broken or conflicting library script | Listed with its problem in the UI and `/api/scripts`; left out of the catalog |

## 8. Decisions and trade-offs

| Decision | Alternatives | Why |
|---|---|---|
| **Playwright** replaces Selenium 3 | Selenium 4 | Async API fits the scheduler; contexts give cheap isolation; auto-waiting; network-idle waits; managed browser builds; one API for three engines. Cost: browser binaries come from Playwright (`playwright install`) or an installed Chrome/Edge (`channel`). |
| **pydantic IR** | Hand-written dataclass validation | Strict, fast validation with precise errors and discriminated unions; field docs drive `nauto actions` and the reference tables. Cost: one dependency. |
| **Real Python scripts** | The earlier interpreted Python-like language, restricted `exec` | Scripts that run locally with `python script.py` and on the service unchanged, with the whole language and ecosystem, and actions that return values. Cost: the service runs code, so it needs authentication and a separate process (below), and cannot sandbox hostile authors. |
| **Tasks as decorated functions** | Top-level scripts | A function gives the service the unit of work (one run per data row), typed inputs it can check statically, and a return value; `nauto.main()` keeps `python script.py` working. |
| **Static analysis in the API** | Importing scripts to list tasks | Importing runs top-level code in the API process. Cost: tasks must be top-level decorated functions to be visible to the service. |
| **Script host process** | Running scripts in the worker | Keeps worker credentials, memory and the queue connection away from scripts, and allows killing stuck code. Cost: one process start per task (about a second) and a small protocol. |
| **Sync API over the async engine** | A separate sync engine, async-only scripts | One implementation of every action; scripts read as plain code; parallel runs share one loop and the pods. Cost: a thread per running sync task and a thread hop per call (microseconds against milliseconds of browser IPC). |
| **Generated sync API** | Hand-written twins, dynamic proxies | Signatures and docs identical by construction, visible to IDEs and type checkers; a test enforces freshness. |
| **Linear IR, `optional` steps** | Runtime branching | Declarative and identical across formats; deterministic; analysable. Branching belongs in Python scripts. |
| **Fresh context per job; pods reused** | Reusing contexts across jobs | Playwright cannot fully reset a context (storage of every origin, cache, service workers), so reuse would leak state between jobs. Measured: reusing *browsers* halves sequential time, and closing contexts in the background brought no gain. |
| **Single asyncio process** | Thread or process per browser | The work is IPC-bound; Python used under 10 % CPU at 16 concurrent jobs. Horizontal scale comes from more worker processes. |
| **Egress proxy for host policy** | `route()` interception only | `route()` misses redirect hops and cannot pin DNS answers. Cost: traffic passes through a local Python proxy when host filtering is on (off by default for library use). |
| **RQ with JSON serialisation** | Celery, RQ with pickle | Keeps v1's stack and UI contract with less machinery; JSON removes deserialisation risk. |
| **Polling UI** | Server-sent events, WebSockets | waitress serves one request per thread, so long-lived streams would exhaust it; polling every 1-2 s with event cursors is cheap, cacheable and proxy-friendly. Cost: up to a second of delay. |
| **Periodic JPEG screenshots for live view** | CDP screencast, video recording | Works with every engine and backend, needs no per-viewer session, and the newest frame is all a monitor needs. Cost: about 20-60 kB per frame and a little renderer time per second. |
| **Publisher thread + heartbeat** | Writing to Redis from the event loop; RQ's abandoned-job cleanup | Keeps Redis latency off the browser loop; detects dead workers in a minute instead of after RQ's maintenance interval. |
| **Strict selectors in scripts, first match in workflows** | First match everywhere (nauto 2) | An action on an ambiguous selector is usually a bug in a test, and the error lists the candidates (`AMBIGUOUS_LOCATOR`); workflows keep v1/Selenium semantics for existing XPath-heavy journals. `strict_selectors=False` restores first-match actions in scripts. |
| **v1 importer kept** | Drop v1 support | Existing journals keep working; unsupported v1 constructs fail with migration hints. The bundled catalog was converted with it. |
| **Dropped** | | The `rq-dashboard` container (a separate ops UI that would need its own hardening and testing against RQ 3 with JSON serialisation; the Tasks page, `GET /api/workers` and `rq info` cover it), wildcard CORS, the Flask debug server, v1's hard-coded "GET google.com" step after every task, the `setup.py` shell script and the geckodriver download. |

## 9. Testing strategy

| Suite | What it covers | Browser |
|---|---|---|
| `tests/unit` | IR rules, templates, every parser (including a cross-format equivalence test), v1 importer, config and local defaults, network checks, egress proxy, artifacts, executor semantics, tasks and input conversion, static analysis (including that it never runs code), script loading, the sync bridge, the generated sync API (fresh and identical signatures), Python tasks in the runner (threads, results, tracebacks, retries, timeouts, secrets), run events and live view, pool behaviour, runner scheduling, CLI, and docs kept in sync (examples parse and use only existing API) | Fakes (`tests/support.py`) |
| `tests/integration` | The Python API against the demo site (navigation, forms, extraction, waits, mouse and keyboard, frames, tabs, dialogs, files, network capture and mocking, sessions, artifacts, errors, standalone sessions), the script host in a real process, workflow action groups, cookie isolation, parallel speed-up, crash recovery, network policy incl. redirect blocking, live-view frames, every example (also with `python script.py`), the CLI end to end | Real Chromium (or `NAUTO_TEST_CHANNEL=chrome`), headless, against `examples/site` |
| `tests/server` | API contract and hardening, access token and session cookie, Python scripts in the library, static validation, input checks, the script host protocol (with a fake host: message validation, environment scrubbing, crashes, timeouts), end-to-end Python runs through Redis, planning, report escaping, the task store and publisher, reconciliation, script library rules | Fake Redis, faked browser layer, fake script host |
| `client` (Vitest) | UI: sign-in, submitting rows, task list and detail, Python results, live view, logs and filters, completion notices, workers, the script editor (Python template, tasks as you type, saving, running tasks with inputs, catalog scripts, duplicating, deleting, the Python and workflow references) | happy-dom |

CI (`.github/workflows/ci.yml`) runs ruff, `mypy --strict` and the full suite on Python
3.11 to 3.13 with Chromium's sandbox enabled, and builds and tests the UI. Firefox and
WebKit are supported through Playwright but are not exercised by the suite.
