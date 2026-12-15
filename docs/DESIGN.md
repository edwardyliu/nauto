# nauto design

This document describes how nauto 3 is built and why. For usage, see the
[README](../README.md); for the plan and history of the nauto 3 rewrite,
[V3-ARCHITECTURE.md](V3-ARCHITECTURE.md).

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
   `python script.py`, with `nauto run`, and on the cluster, unchanged.
2. **Library first.** Everything is importable (`import nauto`) with no framework
   overhead: no server, no queue, no global state, no logging configuration.
3. **One engine.** Python tasks and declarative workflows (JSON, XML, CSV, compiled to a
   typed intermediate representation) run on the same runner, pods, network policy,
   events, live view and results.
4. **Parallel by default.** Jobs run concurrently in isolated browser contexts hosted by a
   pool of browser processes ("pods"); the cluster adds workers for scale.
5. **Honest about code.** Scripts are code: the cluster treats them as trusted code
   from authenticated users, never runs them to inspect them, and runs them in a separate,
   minimal process. Declarative documents never execute code.
6. **Honest results.** Every action produces a recorded outcome; nothing is swallowed.

## 2. Architecture

```mermaid
flowchart LR
    subgraph inputs[Inputs]
        PY[".py scripts<br/>@nauto.task functions"]
        DOCS[".json / .xml / .csv"]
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
        API["nauto serve (cluster gateway)<br/>Starlette API, SSE, web UI"]
        Q[("Redis<br/>job streams + run state")]
        W["nauto worker<br/>warm Runner · sessions"]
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
    W -. "progress" .-> Q -. "SSE /api/runs/.../stream" .-> API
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
| Cluster | `nauto.cluster` (extra) | library, Starlette, uvicorn, Redis | Gateway (HTTP API, SSE, web UI), workers, script host driver, remote sessions |

Dependencies only point downwards: the library never imports the CLI or the cluster, the
API reaches browsers only through the driver port, and only `nauto.drivers.playwright`
imports Playwright. `tests/unit/test_architecture.py` checks every import. The cluster is
an optional extra (`pip install 'nauto[cluster]'`).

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
| `workflows/parsers/` | Limits, alias resolution, positional binding, JSON/XML/CSV readers, data rows |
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
| `docgen.py`, `skills.py` | References generated from the code (`nauto docs`), the agent skills shipped in the package (`nauto skills`) |
| `cluster/` | Settings, request and job models (`protocol.py`), Redis Streams queues and run state (`store.py`), workers (`worker.py`), script host driver (`hosting.py`), script library (`library.py`), editor reference, Starlette gateway with token access (`gateway.py`), `serve`/`worker` commands |


### The cluster

The cluster (`nauto.cluster`, extra `cluster`) is a gateway and workers sharing Redis;
[CLUSTER.md](CLUSTER.md) documents its behaviour and API.

```mermaid
sequenceDiagram
    participant C as Client (web UI, nauto submit, agent)
    participant G as Gateway (Starlette)
    participant R as Redis
    participant W as Worker
    C->>G: POST /api/runs
    G->>G: validate; parse the script (static analysis), check inputs
    G->>R: run record + one job per row × browser on jobs:<browser>
    W->>R: XREADGROUP (only with free capacity)
    W->>W: validate the job again
    loop while jobs run (warm Runner, or a script host for Python)
        W->>R: job states, capped event stream, renew claims (XCLAIM), heartbeat
        W->>R: frames, only for watched jobs
    end
    W->>R: HSETNX result; count; close the run after its last job; XACK
    C->>G: GET /api/runs/{id}/stream (SSE) or …/events?after=
    G->>R: XREAD events, read record
```

- **Queues** (`cluster/store.py`). One Redis stream per browser label, one consumer group
  (`workers`). Workers read with `XREADGROUP` only while they have free capacity, so load
  follows capacity with no coordinator. A claimed job is acknowledged after its result is
  stored; workers renew their claims (`XCLAIM … JUSTID`) every 5 seconds, take over
  claims idle for `lease_seconds` (`XAUTOCLAIM`) and give up on a job after
  `max_deliveries` (`XPENDING` delivery counts), moving it to a dead-letter stream.
- **Run state.** Per run, under `nauto:<queue>:`: a record hash, a hash of job states, a
  hash of results written with `HSETNX` (so a job delivered twice is counted once) and a
  capped event stream. The worker that stores a run's last result closes the run; all of
  it then expires after `result_ttl`. A sorted set lists the newest 1,000 runs.
- **Workers** (`cluster/worker.py`) keep one long-lived `Runner` (warm pods) for workflow
  jobs and start a script host per batch of Python jobs from one run. Events from both are
  buffered and flushed every 300 ms in pipelined writes, so Redis never stalls browser
  work. Cancellation is a flag on the run record, checked every second. On SIGTERM a
  worker drains: it stops reading, waits up to `drain_seconds`, and leaves unfinished jobs
  claimed for others to take over.
- **Live view on demand.** Capturing is cheap; shipping frames is not. The gateway marks
  a job as watched (a 10-second key) whenever a client asks for its frame, and workers
  store frames only for watched jobs.
- **Sessions.** `POST /api/sessions` queues a session job; the worker that takes it opens
  a session in its MCP tool server (`build_server(manager=…)`, the same tools as `nauto
  mcp`) and records a route. Tool calls go to that worker's command stream and come back
  through a one-shot reply list.
- **Python runs** (`cluster/hosting.py`, `scripting/host.py`). The worker writes the
  script to a private scratch directory and starts `python -I -m nauto.scripting.host`
  with a scrubbed environment, sends the specification (script, task, runner settings,
  one job per row with its browser) on stdin and reads JSON lines back: events, frames,
  log lines, then the report. Every message is validated as untrusted. On POSIX the host
  leads its own process group, which is killed when its jobs end, are cancelled or time
  out.
- **Access** (`cluster/gateway.py`). With `NAUTO_API_TOKEN` set, every `/api/*` call
  except health and sign-in needs `Authorization: Bearer <token>` or the session cookie:
  an expiry and an HMAC of it keyed with the token (HttpOnly, SameSite=Strict; rotating
  the token signs every browser out). Comparisons are constant-time and a wrong token
  costs a one-second delay. `nauto serve` refuses non-loopback addresses without a token.
- **Web UI** (`client/`). React with MUI, themed in `theme.jsx`. The run list polls every
  2 s (10 s when idle); an open run polls its record and its events (with a cursor) every
  second, and the selected job's frame is an `<img>` refreshed every second, which is
  also what tells workers the job is watched. API clients can follow a run live with
  the SSE stream instead.

### Documentation for agents

Agents learn nauto from four skills in `skills/` (writing scripts, cross-browser tests,
driving browsers through MCP, operating the cluster) and one for changing nauto itself.
They are short and task-oriented; the detail lives in references generated from the
code by `nauto.docgen`: the API with signatures, workflow actions, error codes with what
to do, settings, the command line, browsers and capabilities, and the MCP tools. The
same pages are `nauto docs NAME`, MCP resources (`nauto://reference/*`,
`nauto://skills/*`) and `llms.txt`. Skills ship inside the wheel (`nauto/_skills`);
`nauto skills install` copies them to `.claude/skills/`, and `.claude-plugin/` makes the
repository a plugin bundling them with the MCP server. Tests keep all of it honest:
generated files must be current, links must resolve, and every Python example in the
skills and guides may call only methods that exist, with keyword arguments they accept
(`tests/unit/apicheck.py`).

## 3. Input pipeline

nauto takes two kinds of input. **Python scripts** are code: they are run, either
locally (`nauto run`, `python script.py`, `nauto.load_script`) or in a worker's script
host, and inspected without running only by static analysis. **Declarative documents**
(JSON, XML, CSV) are data: they are parsed into the IR and never execute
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
- **Static analysis** (`scripting/analyze.py`). For the cluster, `analyze()` reads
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
    D -- json --> J1["json.loads<br/>no duplicates · no NaN · depth limit"] --> J3["workflow objects"]
    D -- xml --> X1["defusedxml<br/>no DTD · no entities · no external refs"] --> X2["elements → fields"]
    D -- csv --> C1["csv.reader strict"] --> C2["generic + named columns"]
    J3 & X2 & C2 --> S["build_step()<br/>alias · positional binding · pydantic validation"]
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
   abandoned as a daemon thread, which is why the cluster runs scripts in a process it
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
| Processes / machines | run more `nauto worker` containers | Each reads the streams of the browsers it serves, only with free capacity; `docker compose up --scale worker=N`; scale on `GET /api/queues` |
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
runner (cluster workers, or one `Runner` reused across batches) avoids paying for pod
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
| Untrusted cluster users | SSRF via URLs in inputs, request floods | Input validation, private networks blocked by default, size and row limits |
| Library writers | Overwriting files | Script ids `[a-z0-9_-]`, atomic writes, read-only mounts for workers, `NAUTO_SCRIPTS_DIR` unset means read-only |
| Compromised queue | Malicious payloads in Redis | JSON (no pickle), worker-side re-validation with pydantic; malformed entries are dropped, never run |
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
  and a scrubbed environment: no Redis URL or API token reach it, only
  `NAUTO_SECRET_*` values meant for scripts. On Linux the worker sets
  `PR_SET_DUMPABLE=0`, so a same-user process
  cannot read the worker's memory or `/proc/<pid>/environ`; exec resets the flag for the
  host itself. Redis requires a password the host does not know.
- **Narrow channel back.** The host speaks JSON lines on a duplicate of its original
  stdout while file descriptor 1 points at stderr. The worker never unpickles anything,
  bounds line and frame sizes, accepts events only for the jobs it created, accepts only
  JPEG frames and validates the report with pydantic.
- **Bounded lifetime.** The host leads its own process group (POSIX), killed with its
  browsers when its jobs end, are cancelled or exceed `NAUTO_TASK_TIMEOUT`.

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

**Gateway.**

- JSON bodies only (415 otherwise, which also prevents cross-site form posts), body size
  limit, `Host` allow-list (DNS rebinding against a local service), no CORS, and security
  headers (CSP, `X-Frame-Options`, `nosniff`, `no-referrer`).
- Strict request models, a row limit, and private networks blocked for jobs unless the
  operator opts out.
- Jobs travel as JSON through Redis Streams (no pickle) and are re-validated by workers.
- Served by uvicorn without debug mode (v1 ran Flask with `debug=True`, which allows
  remote code execution through the Werkzeug debugger).
- Script editing and unsaved runs exist only when `NAUTO_SCRIPTS_DIR` is set. The gateway
  validates a script before writing it (statically for Python).
- Run records hold titles, counts, job names and results, not request payloads.
- Artifacts are served only from inside `NAUTO_ARTIFACTS_DIR` (resolved paths checked).
- Remote sessions cannot use `run_script`, `evaluate` or `upload_file`.
- Live-view frames are screenshots, with the same exposure as failure screenshots. They
  are stored (for a minute) only while someone watches, and
  `NAUTO_LIVE_VIEW_INTERVAL=none` turns them off.
- The UI's `index.html` is served `no-cache` and its content-hashed assets as immutable,
  so deployments take effect on the next page load.
- **Access token.** `NAUTO_API_TOKEN` (at least 16 characters) protects the API: bearer
  tokens for clients such as `nauto submit`, an expiring, HMAC-signed HttpOnly,
  SameSite=Strict cookie for the web UI, constant-time comparison, a delay after a wrong token. There are
  no per-user accounts: everyone with the token is trusted with code on the workers.

**Containers.**

- Non-root `pwuser`, read-only root filesystem, `tmpfs` for `/tmp`, all capabilities
  dropped, `no-new-privileges`, memory and PID limits, `init`.
- Redis requires a password (read from stdin, not argv) and sits on an internal network.
- The gateway port is published on `127.0.0.1` only.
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

**Verified deployment.** The container hardening above was verified on Docker Desktop
29.10 with the nauto 2 job service (same image base, users and compose hardening). The
nauto 3 cluster's own behaviour (leases, take-over, draining, cancellation, sessions) is
covered by `tests/cluster` against Redis semantics; a container run of the cluster is
still to be recorded here.

## 7. Failure handling and recovery

| Failure | Behaviour |
|---|---|
| Invalid document | `ParseError` with file, line/column or document path, and a suggestion for typos; nothing runs |
| Python syntax error or invalid task | `ParseError` with line and column from static analysis; the API refuses to save or run it |
| Bad task inputs | `InputError` before any browser starts (locally, and in the gateway before a run is queued) |
| Exception in a task | Job `failed` with `Type: message (script.py:line)`, the script's traceback, an error log line and a failure screenshot |
| Script fails to load on a worker | Its jobs fail with the script's line |
| Script host crashes or hangs | Its jobs fail (exit code and the end of stderr, or the timeout); the process group is killed |
| Step error / timeout / failed assertion | Step `failed`, later steps `skipped`, failure screenshot, job `failed`; other jobs unaffected |
| `optional` step fails | Step `ignored`, workflow continues |
| Flaky step | `retries` with backoff |
| Undefined variable / policy violation | Step `failed` immediately (no retry), message names the problem |
| Job exceeds `job_timeout` | Running step `failed` ("job timed out"), rest `skipped`, context closed |
| Browser crash mid-job | Pod retired, job retried on a healthy pod up to `job_retries`, then `failed` with the reason |
| Browser launch failure | Every waiting job gets `BrowserLaunchError`; retried per `job_retries`; slot relaunchable |
| `fail_fast` | No new jobs start after the first failure; unstarted jobs `skipped` |
| Ctrl+C / cancellation | In-flight jobs cancelled, all contexts and pods closed, exit code 130 |
| Redis down | The gateway answers 503 JSON; health reports `degraded`; workers retry every second |
| Library file edited | Read again on the next request whose files changed |
| Earlier workflow in a chained job fails | Later workflows of that job are `skipped` |
| Script host exceeds `task_timeout` | The host and its browsers are killed; its jobs fail with the reason |
| Invalid job on a stream | Dropped (acknowledged and deleted), never run |
| Worker dies mid-job (killed, out of memory, host lost) | Its claims stop being renewed; another worker takes the jobs over after `lease_seconds`; a job delivered `max_deliveries` times fails and goes to the dead-letter stream |
| Worker stopped (scale-in, deploy) | Drains: finishes running jobs for up to `drain_seconds`, leaves the rest for others |
| Run cancelled | Queued jobs `skipped`; running workflow jobs cancelled at once, script hosts killed within a second |
| Job redelivered after it finished | Its result is not stored or counted again (`HSETNX`) |
| Redis unavailable while a job runs | Progress writes fail and are logged; the run continues |
| Event handler raises | Logged; the run continues |
| Broken library script | Listed with its problem in the UI and `/api/scripts`; cannot run |

## 8. Decisions and trade-offs

| Decision | Alternatives | Why |
|---|---|---|
| **Playwright** replaces Selenium 3 | Selenium 4 | Async API fits the scheduler; contexts give cheap isolation; auto-waiting; network-idle waits; managed browser builds; one API for three engines. Cost: browser binaries come from Playwright (`playwright install`) or an installed Chrome/Edge (`channel`). |
| **pydantic IR** | Hand-written dataclass validation | Strict, fast validation with precise errors and discriminated unions; field docs drive `nauto actions` and the reference tables. Cost: one dependency. |
| **Real Python scripts** | The earlier interpreted Python-like language, restricted `exec` | Scripts that run locally with `python script.py` and on the cluster unchanged, with the whole language and ecosystem, and actions that return values. Cost: the cluster runs code, so it needs authentication and a separate process (below), and cannot sandbox hostile authors. |
| **Tasks as decorated functions** | Top-level scripts | A function gives the cluster the unit of work (one run per data row), typed inputs it can check statically, and a return value; `nauto.main()` keeps `python script.py` working. |
| **Static analysis in the gateway** | Importing scripts to list tasks | Importing runs top-level code in the gateway process. Cost: tasks must be top-level decorated functions to be visible to the cluster. |
| **Script host process** | Running scripts in the worker | Keeps worker credentials, memory and the queue connection away from scripts, and allows killing stuck code. Cost: one process start per batch of jobs (about a second) and a small protocol. |
| **Sync API over the async engine** | A separate sync engine, async-only scripts | One implementation of every action; scripts read as plain code; parallel runs share one loop and the pods. Cost: a thread per running sync task and a thread hop per call (microseconds against milliseconds of browser IPC). |
| **Generated sync API** | Hand-written twins, dynamic proxies | Signatures and docs identical by construction, visible to IDEs and type checkers; a test enforces freshness. |
| **Linear IR, `optional` steps** | Runtime branching | Declarative and identical across formats; deterministic; analysable. Branching belongs in Python scripts. |
| **Fresh context per job; pods reused** | Reusing contexts across jobs | Playwright cannot fully reset a context (storage of every origin, cache, service workers), so reuse would leak state between jobs. Measured: reusing *browsers* halves sequential time, and closing contexts in the background brought no gain. |
| **Single asyncio process** | Thread or process per browser | The work is IPC-bound; Python used under 10 % CPU at 16 concurrent jobs. Horizontal scale comes from more worker processes. |
| **Egress proxy for host policy** | `route()` interception only | `route()` misses redirect hops and cannot pin DNS answers. Cost: traffic passes through a local Python proxy when host filtering is on (off by default for library use). |
| **Redis Streams, per-browser streams, pull by capacity** | RQ (nauto 2), Celery, a broker per browser | Consumer groups give at-least-once delivery, claim renewal and take-over with no extra service; workers pulling only with free capacity balance load without a scheduler; per-browser streams route jobs to workers that have that browser. Cost: our own lease and dead-letter logic (small, tested). |
| **Starlette + uvicorn gateway** | Flask + waitress (nauto 2) | An async gateway can hold Server-Sent Event streams and wait for session replies without a thread each. |
| **SSE stream for API clients; the web UI polls** | WebSockets | SSE is plain HTTP (proxies, auth headers, cookies work), resumable with `Last-Event-ID`, and one-way is all a follower needs. The web UI keeps its one-second cursor polling, which needs no long-lived connection through proxies. |
| **Periodic JPEG screenshots for live view, stored only when watched** | CDP screencast, video recording, always storing frames | Works with every engine and driver, needs no per-viewer session, and the newest frame is all a monitor needs; an unwatched cluster sends no images through Redis. Cost: about 20-60 kB per frame while watched. |
| **Buffered event flushing** | Writing to Redis per event | Keeps Redis latency off the browser loop: events are batched every 300 ms in pipelined writes. |
| **Strict selectors in scripts, first match in workflows** | First match everywhere (nauto 2) | An action on an ambiguous selector is usually a bug in a test, and the error lists the candidates (`AMBIGUOUS_LOCATOR`); workflows keep v1/Selenium semantics for existing XPath-heavy journals. `strict_selectors=False` restores first-match actions in scripts. |
| **v1 importer and business logic removed (nauto 3)** | Keep them | The orders screens, catalog and email reports served one deployment; journals can be converted once with nauto 2. Less code to secure. |
| **Skills over generated references** | Hand-written API docs for agents; docs only in the MCP server | Agents hallucinate APIs they half-remember: references generated from signatures and docstrings cannot drift, and a test checks every example call against the real signatures. Short skills keep an agent's context for the task. |
| **Dropped** | | The `rq-dashboard` container, wildcard CORS, the Flask debug server, v1's hard-coded "GET google.com" step after every task, the `setup.py` shell script and the geckodriver download. |

## 9. Testing strategy

| Suite | What it covers | Browser |
|---|---|---|
| `tests/unit` | IR rules, templates, every parser (including a cross-format equivalence test), config and local defaults, network checks, egress proxy, artifacts, executor semantics, tasks and input conversion, static analysis (including that it never runs code), script loading, the sync bridge, the generated sync API (fresh and identical signatures), Python tasks in the runner (threads, results, tracebacks, retries, timeouts, secrets), run events and live view, pool behaviour, runner scheduling, CLI, the MCP server's tools and gates, recording and export, the architecture's import rules, and docs and skills kept in sync (examples parse and call only existing API with accepted keywords; generated references current; links resolve) | The fake driver |
| `tests/conformance` | One suite over every available browser and driver: locators, actionability, frames, dialogs, network interception, snapshots and refs, export; skips by capability | Whatever `NAUTO_CONFORMANCE_BROWSERS` names (Chrome and Firefox over WebDriver here) |
| `tests/integration` | The Python API against the demo site (navigation, forms, extraction, waits, mouse and keyboard, frames, tabs, dialogs, files, network capture and mocking, sessions, artifacts, errors, standalone sessions), the script host in a real process, workflow action groups, cookie isolation, parallel speed-up, crash recovery, network policy incl. redirect blocking, live-view frames, every example (also with `python script.py`), the CLI end to end | Real Chromium (or `NAUTO_TEST_CHANNEL=chrome`), headless, against `examples/site` |
| `tests/cluster` | Streams, leases, take-over, dead letters, idempotent results, run closing, cancellation, draining, fan-out over rows and browsers, Python runs through a real script host, remote sessions, SSE, frames on demand, the gateway's access control and hardening, the script library, artifacts | fakeredis, fake driver |
| `client` (Vitest) | UI: sign-in, run list and detail, results, live view, logs and filters, completion notices, workers, cancelling, the script editor (Python template, tasks as you type, saving, running tasks with inputs and browsers, duplicating, deleting, the Python and workflow references) | happy-dom |

CI (`.github/workflows/ci.yml`) runs ruff, `mypy --strict`, the reference freshness
check and the full suite on Python 3.11 to 3.13 with Chromium's sandbox enabled; runs the
example tests and the conformance suite on Linux (Chromium, Firefox, WebKit, Firefox and
Chrome over WebDriver) and Windows (Chrome, Edge); and builds and tests the UI.
`.github/workflows/macos.yml` runs the same on macOS (WebKit, and Safari where
`safaridriver` speaks BiDi) on demand, since macOS runners may never start a job.
