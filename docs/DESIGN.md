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

1. **Library first.** Everything is importable (`import nauto`) with no framework
   overhead: no server, no queue, no global state, no logging configuration.
2. **One representation, many formats.** A Python-like scripting language, JSON, XML and
   CSV all compile to the same typed intermediate representation (IR); the engine only
   ever sees the IR.
3. **Parallel by default.** Jobs run concurrently in isolated browser contexts hosted by a
   pool of browser processes ("pods").
4. **Safe with untrusted input.** Workflow documents never execute code, parsers are
   hardened, pages cannot reach forbidden networks, and failures are contained.
5. **Honest results.** Every step produces a recorded outcome; nothing is swallowed.

## 2. Architecture

```mermaid
flowchart LR
    subgraph inputs[Workflow documents]
        DSL[".nauto script"]
        JSON[".json (and v1 journals)"]
        XML[".xml"]
        CSV[".csv / .tsv"]
    end

    subgraph library["nauto (library)"]
        P["parsers<br/>dsl · json · xml · csv · legacy"]
        IR["IR<br/>Workflow + 40 typed steps"]
        J["Job / WorkflowRun<br/>variables, secrets"]
        R["Runner<br/>scheduler"]
        X["Executor<br/>templates · policy · retries · timeouts"]
        POOL["BrowserPool<br/>pods · capacity · recycling"]
        PB["PlaywrightBackend<br/>contexts · driver"]
        EP["EgressProxy<br/>network policy"]
        RES["Results<br/>JobResult · RunReport"]
    end

    subgraph framework["Framework layers"]
        CLI["nauto CLI<br/>run · validate · compile · actions"]
        API["nauto.server<br/>Flask API + web UI"]
        Q[("Redis<br/>queue (JSON)")]
        W["nauto worker<br/>RQ"]
    end

    B["Chromium / Firefox / WebKit"]

    inputs --> P --> IR --> J --> R
    R --> POOL --> PB --> B
    R --> X --> PB
    PB -. "pods launched behind" .-> EP -. "every connection" .-> B
    R --> RES
    CLI --> P
    CLI --> R
    API --> Q --> W --> R
```

### Layers and dependency rule

| Layer | Package | Depends on | Purpose |
|---|---|---|---|
| IR | `nauto.ir`, `nauto.template` | pydantic | Immutable, validated workflow model; `${var}` rendering |
| Parsers | `nauto.parsers` | IR, defusedxml | Formats → IR, with resource limits |
| Engine | `nauto.engine` | IR, Playwright | Scheduling, pods, execution, network policy |
| Library API | `nauto` | all of the above | `load`, `loads`, `Job`, `Runner`, `run`, results |
| Framework | `nauto.cli` | library | Opinionated command line, reports (JSON, JUnit) |
| Service | `nauto.server` (extra) | library, Flask, RQ, Redis | HTTP API, queue workers, email reports, web UI |

Dependencies only point downwards: the library never imports the CLI or the service, and
`import nauto` does not import Playwright until a runner starts. The service is an
optional extra (`pip install 'nauto[server]'`).

### Module map

| Module | Responsibility |
|---|---|
| `ir.py` | Step classes (`Goto`, `Click`, `DragAndDrop`, ...), `Workflow`, action registry and aliases, templated-field metadata |
| `template.py` | Single-pass `${name}` substitution and per-step rendering with re-validation |
| `parsers/common.py` | Limits, alias resolution, positional binding, validation errors with locations |
| `parsers/dsl.py` | Script compiler: `ast.parse` + allow-listed interpretation (no execution) |
| `parsers/json_format.py`, `xml_format.py`, `csv_format.py` | Format readers |
| `parsers/legacy.py` | v1 journal importer (explicit command table) |
| `parsers/data.py` | Data rows for data-driven runs |
| `jobs.py` | `Job`, `WorkflowRun`, `Job.matrix` |
| `engine/runner.py` | Worker coroutines, job attempts, retries, timeouts, fail-fast |
| `engine/pool.py` | Pods: lazy launch, capacity, recycling, crash retirement, shutdown |
| `engine/executor.py` | Step lifecycle and result recording |
| `engine/backend.py` | Ports (`Backend`, `Session`, `PageDriver`) |
| `engine/playwright_backend.py` | Playwright adapter: launch options, contexts, step → API mapping |
| `engine/network.py`, `engine/egress.py` | Network policy checks and the enforcing proxy |
| `engine/artifacts.py`, `engine/redact.py` | Safe artifact files, secret redaction |
| `results.py` | Result models (JSON-serialisable) |
| `config.py` | `RunnerConfig`, `NetworkPolicy`, `NAUTO_*` loading |
| `cli.py`, `log.py` | CLI and structured logging |
| `server/` | Settings, catalog, request validation, planning, tasks, report/email, Flask app |

## 3. Input pipeline

```mermaid
flowchart TD
    F["file or string"] --> L{"size ≤ max_bytes?<br/>UTF-8?"}
    L -- no --> E1["ParseError"]
    L -- yes --> D{"format"}
    D -- dsl --> A1["ast.parse (parse only)"] --> A2["allow-listed interpreter<br/>constants · loops unrolled · f-strings"]
    D -- json --> J1["json.loads<br/>no duplicates · no NaN · depth limit"] --> J2{"has 'commands'?"}
    J2 -- yes --> LG["legacy importer"]
    J2 -- no --> J3["workflow objects"]
    D -- xml --> X1["defusedxml<br/>no DTD · no entities · no external refs"] --> X2["elements → fields"]
    D -- csv --> C1["csv.reader strict"] --> C2["generic + named columns"]
    A2 & J3 & X2 & C2 & LG --> S["build_step()<br/>alias · positional binding · pydantic validation"]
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
declarative across all four formats, makes them statically analysable (step counts,
templated fields) and keeps execution deterministic. Compile-time loops in the DSL are
unrolled into plain steps.

### Formats

| Format | Shape | Notes |
|---|---|---|
| DSL | Python syntax: action calls, constants, `for` loops, f-strings, `with workflow(...)` blocks | Compiled, never executed (below) |
| JSON | `{"name", "steps": [{"action": ..., field: ...}]}`, a list, or `{"workflows": [...]}` | Canonical IR serialisation; `nauto compile` prints it |
| XML | `<workflow>` with one element per step; attributes are fields; text fills the action's body field | `<variables><var name="x">v</var></variables>` |
| CSV | One step per row; `target`/`value` bind the first two positional parameters; `options` takes `k=v;k=v`; any field can be a column; `workflow` column groups rows; `var` rows declare defaults | Cells are trimmed; `#` rows are comments |
| v1 journal | `{"name", "env", "commands": [[LABEL, target-or-{target, argv}], ...]}` | Translated by an explicit command table (see `parsers/legacy.py`) |

All formats share alias resolution (`right_click` → `click(button="right")`,
`refresh` → `reload`, ...) and positional binding. Positional specs may mark an optional
leading parameter (`press("Enter")` vs `press("#q", "Enter")`).

### The scripting language (DSL)

The DSL is Python syntax compiled by an **interpreter over the syntax tree**:

1. `ast.parse` builds a tree. It never executes code. Syntax warnings are silenced,
   `SyntaxError`, `RecursionError` and `MemoryError` become `ParseError`.
2. The compiler walks the tree and handles only allow-listed nodes: action calls as
   statements, `workflow(...)` headers or `with workflow(...)` blocks, assignments to plain
   names, `+=`, `for` over `range(...)`/lists/tuples (with tuple unpacking), literals,
   `+ - *` on numbers, `+` on strings and lists, unary minus and simple f-strings.
3. Names resolve only against the compiler's own symbol table. There is no access to
   builtins, attributes, subscripts, imports, functions, classes, lambdas,
   comprehensions, `if`/`while`/`try`, walrus or starred expressions; each produces a
   `ParseError` with a line, a column and a hint.
4. Loops are unrolled at compile time. Limits cap source size, total steps, loop
   iterations, string length, numeric magnitude and nesting depth, so hostile input
   cannot exhaust CPU or memory.

Because nothing from the script is ever handed to `eval`, `exec` or `compile`, there is no
sandbox to escape. This is safer than a "restricted `exec`", which historically has been
escapable.

`${name}` placeholders are runtime templates and are left untouched by the compiler (in
an f-string, double the braces: `f"...${{name}}"`).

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
    participant B as PlaywrightBackend
    participant E as Executor
    participant D as PlaywrightDriver
    R->>P: acquire lease (wait for capacity / launch pod)
    R->>B: open_session(pod) → new context + page
    loop each workflow, each step
        R->>E: run step
        E->>E: render ${vars} → re-validate
        E->>E: network policy (goto)
        E->>D: driver.run(step, timeout) within a safety-net timeout
        D-->>E: output (value / HTML / PNG) or error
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
- **Selectors.** Playwright selectors (CSS by default, `xpath=`, `text=`, `role=` ...).
  Bare XPath (`//`, `/`, `(`, `..`) is detected. Actions use the first match, as Selenium
  did.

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
site served locally (`examples/signup.nauto`, 21 steps). These numbers depend heavily on
the machine and workload:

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
| Untrusted workflow documents | DSL with `__import__`, XML bombs, huge JSON, CSV formulas | No-exec DSL compiler, defusedxml, size/depth/step limits, strict schemas |
| Hostile web content | Pages redirecting to `169.254.169.254`, renderer exploits, tracking via WebRTC | Network policy + egress proxy, Chromium sandbox, isolated contexts, no downloads/permissions |
| Untrusted service users | SSRF via `${url}`, email spam/injection, request floods | Input validation, private networks blocked by default, recipient allow-list, size limits |
| Compromised queue | Malicious payloads in Redis | JSON serialisation (no pickle), worker-side re-validation |
| Secret leakage | Passwords typed into forms, env vars | Redaction, `--secret` from env, scrubbed browser environment, `SecretStr` settings |

### Controls

**Parsing.** See section 3. Every parser enforces `Limits` (bytes, steps, workflows, rows,
depth, loop iterations, string length). JSON rejects duplicate keys and `NaN`/`Infinity`.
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
storage, cache or service workers); downloads disabled; no permissions granted; dialogs
auto-dismissed by Playwright. Chromium's OS sandbox is **on by default**
(`chromium_sandbox=True`; Playwright's own default is off). Browsers start with a scrubbed
environment (`PATH`, locale, temp and platform essentials only), so tokens in the
worker's environment are not inherited by browser processes.

**Secrets.** `Job.secrets` / `--secret NAME` (read from the environment, never from argv)
behave like variables but their values are replaced by `***` in outputs, step errors,
extracted values and logs, and are excluded from result variables. Steps never log typed
text. Service settings hold credentials as `SecretStr`.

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
- The service has **no user authentication**. Bind it to loopback (the default) or put it
  behind an authenticating reverse proxy.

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

## 7. Failure handling and recovery

| Failure | Behaviour |
|---|---|
| Invalid document | `ParseError` with file, line/column or document path, and a suggestion for typos; nothing runs |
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
| Worker task exceeds `task_timeout` | RQ stops the task (in a forked work horse on POSIX, with a timer-based timeout on Windows) |

## 8. Decisions and trade-offs

| Decision | Alternatives | Why |
|---|---|---|
| **Playwright** replaces Selenium 3 | Selenium 4 | Async API fits the scheduler; contexts give cheap isolation; auto-waiting; network-idle waits; managed browser builds; one API for three engines. Cost: browser binaries come from Playwright (`playwright install`) or an installed Chrome/Edge (`channel`). |
| **pydantic IR** | Hand-written dataclass validation | Strict, fast validation with precise errors and discriminated unions; field docs drive `nauto actions` and the reference tables. Cost: one dependency. |
| **Interpreted AST DSL** | Restricted `exec`, a custom grammar | Python syntax that editors highlight, with no execution path at all; a custom grammar would need its own parser and docs. Cost: deliberately small language (no runtime conditionals). |
| **Linear IR, `optional` steps** | Runtime branching | Declarative and identical across four formats; deterministic; analysable. Cost: complex branching belongs in Python code using the library. |
| **Fresh context per job; pods reused** | Reusing contexts across jobs | Playwright cannot fully reset a context (storage of every origin, cache, service workers), so reuse would leak state between jobs. Measured: reusing *browsers* halves sequential time, and closing contexts in the background brought no gain. |
| **Single asyncio process** | Thread or process per browser | The work is IPC-bound; Python used under 10 % CPU at 16 concurrent jobs. Horizontal scale comes from more worker processes. |
| **Egress proxy for host policy** | `route()` interception only | `route()` misses redirect hops and cannot pin DNS answers. Cost: traffic passes through a local Python proxy when host filtering is on (off by default for library use). |
| **RQ with JSON serialisation** | Celery, RQ with pickle | Keeps v1's stack and UI contract with less machinery; JSON removes deserialisation risk. |
| **Actions target the first match** | Playwright strict mode | Matches v1/Selenium semantics for existing XPath-heavy journals. Cost: ambiguous selectors are not flagged. |
| **v1 importer kept** | Drop v1 support | Existing journals keep working; unsupported v1 constructs fail with migration hints. The bundled catalog was converted with it. |
| **Dropped** | | The `rq-dashboard` container (a separate ops UI that would need its own hardening and testing against RQ 3 with JSON serialisation; use `rq info` or `GET /api/job/<id>`), wildcard CORS, the Flask debug server, v1's hard-coded "GET google.com" step after every task, the `setup.py` shell script and the geckodriver download. |

## 9. Testing strategy

| Suite | What it covers | Browser |
|---|---|---|
| `tests/unit` | IR rules, templates, every parser (including a cross-format equivalence test), DSL security corpus and resource limits, v1 importer, config, network checks, egress proxy, artifacts, executor semantics, pool behaviour (packing, recycling, crashes, cancellation), runner scheduling, CLI | Fakes (`tests/support.py`) |
| `tests/integration` | Every action group, failure reporting, cookie isolation between jobs and sharing within a job, parallel speed-up, crash recovery, network policy incl. redirect blocking, every example in `examples/`, the CLI end to end | Real Chromium (or `NAUTO_TEST_CHANNEL=chrome`) against `examples/site` |
| `tests/server` | API contract and hardening, planning, report escaping, task execution, API → Redis → worker round trip | Fake Redis, faked browser layer |
| `client` (Vitest) | UI: catalog loading, submitting, error display, filtering and deletion | happy-dom |

CI (`.github/workflows/ci.yml`) runs ruff, `mypy --strict` and the full suite on Python
3.11 to 3.13 with Chromium's sandbox enabled, and builds and tests the UI. Firefox and
WebKit are supported through Playwright but are not exercised by the suite.
