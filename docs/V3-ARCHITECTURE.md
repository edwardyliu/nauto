# nauto 3: audit, target architecture and implementation plan

Status: **Phases 1 to 6 done** on `refactor/nauto-v3` (each phase says what landed and
how it differs from the plan; Phase 5 leaves a list of follow-ups). This document is
the reference for the nauto 3 work; each phase updates it.

- [1. Goals](#1-goals)
- [2. Audit of nauto 2](#2-audit-of-nauto-2)
- [3. Target architecture](#3-target-architecture)
- [4. Implementation plan](#4-implementation-plan)
- [5. Decisions to confirm](#5-decisions-to-confirm)
- [6. Risks and verification limits](#6-risks-and-verification-limits)

## 1. Goals

1. **Cross-browser automated testing (primary).** Unit-level and end-to-end tests run
   reliably on Chrome, Edge, Firefox, Safari and Opera, plus Chromium and WebKit builds.
   The same test runs on any of them, and one run can cover a browser matrix.
2. **Agentic browser control (secondary).** AI agents drive live browser sessions through
   structured tools (MCP), and turn what they did into durable scripts and tests.
3. **Two deployment footprints, one code base.**
   - **Library:** `import nauto` gives a complete, typed API: navigation, DOM, input,
     network interception, state, artifacts. No server needed.
   - **Cluster:** the same workloads (scripts, tests, workflows, interactive sessions)
     spread across many worker nodes.
4. **Predictable for humans and agents alike.** The API, its types, its error messages and
   its documentation describe themselves. Agent-facing documentation is generated from
   the code and checked by tests, so it cannot drift from the real API.

## 2. Audit of nauto 2

nauto 2 (`refactor/nauto-v2`, 5 commits ahead of `master`) is a solid base: 15.7k lines
of strictly typed Python, 5.8k lines of tests (479 pass in 76 s against installed Chrome),
a React UI and a hardened Docker deployment. The audit separates what to **keep** from the
**constraints** that block the goals above.

### 2.1 Keep

| Asset | Where | Why it stays |
|---|---|---|
| Async core with a generated sync API, plus a freshness test | `automation/_generate.py`, `sync.py` | One implementation, IDE-visible signatures, no drift |
| Loop-thread bridge for sync scripts | `automation/bridge.py` | Lets plain functions share one event loop and the pods |
| Pod pool: lazy packed launches, recycling, crash retirement | `engine/pool.py` | Correct, tested, measured (it halves sequential time) |
| Fresh context per job, shielded cleanup | `engine/runner.py` | The isolation model tests depend on |
| pydantic models with `extra="forbid"` and precise errors | `ir.py`, `config.py` | Becomes the shared action/command schema (see 3.4) |
| Network policy + egress proxy (redirect- and DNS-rebinding-safe) | `engine/network.py`, `engine/egress.py` | Needed even more for agent-driven browsing |
| Redaction, safe artifact names, secrets | `engine/redact.py`, `engine/artifacts.py` | Unchanged requirements |
| Static analysis of scripts, separate script-host process | `scripting/analyze.py`, `scripting/host.py` | The cluster's code-isolation model |
| Run events and live view | `events.py`, `engine/runner.py` | Feed for CLI, UI, pytest reporting and MCP |
| Strict mypy, ruff, docs-in-sync tests, CI | `pyproject.toml`, `tests/unit/test_docs.py` | Raise the bar further, don't lower it |

### 2.2 Constraints and bottlenecks

**A. The public API is Playwright, not a driver abstraction.**
`automation/aio.py` and `automation/context.py` import Playwright directly. `AsyncPage`
wraps `playwright.Page`, selectors *are* Playwright selector strings, error translation
inspects Playwright exceptions, and `playwright_page` / `playwright_context` leak through.
The `Backend` port in `engine/backend.py` looks like a seam but is not one:
`Session.automation()` must return an `AsyncBrowser` built on a Playwright
`BrowserContext`. As a result, any browser Playwright cannot launch is out of reach: real
Safari, stock Firefox (Playwright ships a patched build), Opera, Selenium Grid and cloud
grids (BrowserStack, Sauce Labs, LambdaTest).

**B. Every action is implemented twice.** Declarative steps run through
`PlaywrightDriver.run()`, a 130-line `match` over 40 step types in
`engine/playwright_backend.py`. Python scripts run through `AsyncPage` methods in
`aio.py`. The two paths have separate semantics (for example click modifiers, drag,
scroll), and a second driver would double the work again.

**C. Layering cycle.** `DESIGN.md` says dependencies only point downwards, but
`automation` imports `engine` (`normalize_selector`, `ArtifactStore`, `NetworkGuard`,
`describe_error`, `PlaywrightBackend`) and `engine` imports `automation` (`RunContext`,
`AsyncBrowser`, `Bridge`, `Page`). Neither layer can change on its own.

**D. One browser per runner.** `RunnerConfig.browser` applies to the whole run and
`BrowserPool` holds identical pods. A cross-browser matrix needs one runner and one pool
per browser, results do not record which browser ran a job, and JUnit output cannot
separate them.

**E. `RunnerConfig` is a god object.** About 30 fields mix launch options, context
options, scheduling, timeouts, artifacts, live view and network policy. Per-browser or
per-job overrides, pytest options and MCP tool parameters all need these concerns
separated.

**F. No test-framework integration.** The primary use case has no pytest plugin: no
`page`/`browser` fixtures, no browser parametrisation, no web-first `expect()`
assertions outside the `assert_*` actions, no per-test artifacts or flaky-test reporting.
JUnit output exists only for `nauto run`.

**G. No long-lived or attachable sessions.** `nauto.browser()` starts its own Playwright
and browser for each call and closes them on exit. Nothing can attach to a running
browser (a CDP endpoint, a WebDriver URL) or keep a named session open between calls.
Agents need exactly that.

**H. The service scales by task, not by job.** One RQ task runs all of its jobs on one
worker: a 1,000-row run cannot spread over ten workers. RQ forks a work horse per task,
so browsers are launched again for every task instead of staying warm, and each Python
task also starts a script-host process (about a second). Windows workers run in-process
with timer-based timeouts.

**I. The service has no artifact store.** Workers write artifacts to a temporary
directory that is deleted when the task ends (`server/tasks.py`). Screenshots, traces and
downloads from cluster runs are lost unless they were emailed.

**J. Live view does not scale.** Every running job writes a JPEG to Redis every second
whether or not anyone is watching. At 500 concurrent jobs and about 30 kB per frame,
that is about 15 MB/s into Redis for nothing.

**K. Synchronous HTTP with polling.** Flask on waitress (8 threads) means no streaming
responses: the UI polls every 1 to 2 s, and interactive sessions or MCP over HTTP cannot
be served well.

**L. v1 business logic in the core service.** Orders, users and look-up tables
(`/api/job`, `/api/scan`, `usrId`, `orderId`, `lut`, the `DELTA`/`INA` catalog,
per-order email reports, `OrdersTable`/`AddOrderDialog` in the UI) appear 46 times in
`src/` and `client/src/`. They belong to one past deployment, not to a general
automation framework.

**M. Agent ergonomics are absent.** Errors are free-text strings without codes, hints or
structured details. There is no machine-readable API description beyond `nauto actions`,
no MCP server, no `AGENTS.md`/`CLAUDE.md`, and no agent skills.

## 3. Target architecture

### 3.1 Overview

```mermaid
flowchart TB
    subgraph surfaces["Surfaces"]
        LIB["Python API<br/>nauto.launch · Page · Locator · expect"]
        PYT["pytest plugin<br/>fixtures · browser matrix · artifacts"]
        CLI["CLI<br/>run · test · mcp · serve · worker"]
        MCP["MCP server<br/>stdio · streamable HTTP"]
        UI["Web UI"]
    end

    subgraph core["nauto.core (no browser imports)"]
        ACT["Action registry<br/>typed commands + JSON Schema"]
        LOC["Locator model"]
        CAP["Capabilities"]
        ERR["Structured errors<br/>code · hint · details"]
        SPEC["BrowserSpec + option groups"]
    end

    subgraph engine["nauto.engine"]
        RUN["Runner / scheduler"]
        POOL["Pool keyed by BrowserSpec"]
        SESS["SessionManager<br/>named, long-lived sessions"]
        EXEC["Workflow executor<br/>(calls the API)"]
        POL["Network policy + egress proxy"]
    end

    subgraph drivers["nauto.drivers (one port, several adapters)"]
        PW["playwright<br/>Chromium · Chrome · Edge · Firefox build · WebKit · CDP attach"]
        WD["webdriver<br/>BiDi + Classic: stock Firefox · Chrome · Edge · Opera · Safari · grids"]
        RM["remote<br/>a session on a nauto cluster"]
        FK["fake<br/>in-memory, for tests"]
    end

    subgraph cluster["nauto.cluster"]
        GW["Gateway (ASGI)<br/>REST · SSE · WebSocket · MCP"]
        BR[("Redis<br/>streams · registry · state")]
        WK["Workers<br/>warm pods · script hosts · sessions"]
        AS[("Artifact store<br/>filesystem or S3")]
    end

    LIB & PYT & CLI & MCP --> engine
    engine --> core
    engine --> drivers
    drivers --> core
    UI --> GW
    MCP -. "cluster mode" .-> GW
    PYT -. "grid mode" .-> RM --> GW
    GW --> BR --> WK --> engine
    WK --> AS
```

### 3.2 Package layout and the dependency rule

```text
src/nauto/
  core/         errors (codes), locators, capabilities, actions registry, BrowserSpec,
                option groups, results, events          -> pydantic only
  drivers/
    base.py     the driver port (protocols) + capability declarations
    playwright/ Playwright adapter                     -> playwright
    webdriver/  BiDi + Classic client and adapter      -> websockets, httpx
    remote/     nauto cluster session client           -> httpx, websockets
    fake/       in-memory driver for unit tests
    _inject/    shared JS: actionability, a11y snapshot, extraction
  api/          Browser, Context, Page, Frame, Locator, expect (async core +
                generated sync) -> core, drivers.base   (never a concrete driver)
  engine/       runner, pool, sessions, workflow executor, task executor,
                network policy, egress proxy, artifacts, redaction
  workflows/    declarative IR, templates, JSON/YAML/XML/CSV parsers
  scripting/    @task, static analysis, loader, script host
  testing/      pytest plugin, fixtures, reporters (JUnit, JSON)
  mcp/          MCP server: tools, resources, session binding
  cluster/
    protocol.py wire models (jobs, sessions, events, commands)
    broker/     Broker interface; Redis Streams and in-memory implementations
    gateway/    ASGI app: auth, REST, SSE, WebSocket, OpenAPI, MCP mount
    worker/     job consumer, session host, script-host driver, heartbeats
    store/      run/job/session state, artifact store (filesystem, S3)
  cli/          nauto run · test · mcp · serve · worker · skills · docs
skills/         agent skills (SKILL.md + references), packaged with the wheel
```

Allowed imports point down this list: `core` ← `drivers` ← `api` ← `engine` ←
(`workflows`, `scripting`, `testing`, `mcp`) ← `cluster` ← `cli`. Only
`drivers/playwright` imports Playwright, only `drivers/webdriver` imports the WebDriver
client. A unit test parses every module's imports and fails on a violation, so the rule
is enforced rather than documented.

### 3.3 The driver port

The port is small and engine-neutral. The API layer adds auto-waiting, recording,
redaction, events and errors on top of it, so every driver gets them for free.

```python
class Driver(Protocol):
    name: str  # "playwright", "webdriver", "remote"

    def capabilities(self, spec: BrowserSpec) -> Capabilities: ...
    async def launch(self, spec: BrowserSpec, opts: LaunchOptions) -> BrowserHandle: ...
    async def connect(self, endpoint: str, spec: BrowserSpec) -> BrowserHandle: ...


class BrowserHandle(Protocol):
    def is_connected(self) -> bool: ...
    async def new_context(self, opts: ContextOptions) -> ContextHandle: ...
    async def close(self) -> None: ...


class ContextHandle(Protocol):  # cookies, storage, routes, permissions, pages, tracing
    ...


class PageHandle(Protocol):  # navigate, evaluate, resolve(locator) -> ElementRef,
    ...  # input (mouse, keyboard), screenshot, print, events
```

- **`BrowserSpec`** names what to run: `"chrome"`, `"msedge"`, `"firefox"`,
  `"firefox@webdriver"` (the installed Firefox), `"webkit"`, `"safari"`, `"opera"`,
  `"chrome@remote"`, or a full model (`browser`, `channel`, `executable`, `driver`,
  `version`, `headless`, `args`, `endpoint`). Resolution errors say what to install or
  which spec to use instead.
- **Default drivers:**

  | Browser | Default driver | Alternatives |
  |---|---|---|
  | `chromium`, `chrome`, `msedge` | playwright | webdriver (chromedriver, msedgedriver), CDP attach |
  | `firefox` | playwright (Playwright's Firefox build) | `firefox@webdriver`: stock Firefox over BiDi, no geckodriver needed |
  | `webkit` | playwright | none |
  | `safari` | webdriver (safaridriver, macOS only) | none |
  | `opera` | webdriver (operadriver) | playwright with `executable`, best effort |
  | any | remote (nauto cluster), webdriver to a Selenium/cloud grid | |

- **Capabilities** are declared per driver and browser (isolated contexts, network
  interception, console events, downloads, PDF, tracing, video, egress enforcement,
  CDP). Calling something a driver cannot do raises `UnsupportedError` with code
  `UNSUPPORTED`, the capability, and the specs that do support it. The pytest plugin skips
  tests marked `@pytest.mark.requires("network_intercept")` on drivers without it.
- **Actionability** (attached, visible, stable, enabled, receives events) comes natively
  from Playwright. For WebDriver it comes from a shared injected script in
  `drivers/_inject`, so auto-waiting behaves the same on every browser. A conformance
  suite checks this (see Phase 3).
- **Locators** are a typed model (`css`, `xpath`, `text`, `role` + name, `label`,
  `placeholder`, `test_id`, `ref`, chained with `.find()`, `.nth()`, `.filter()`). The
  string shorthand that nauto 2 scripts use (`"#id"`, `"text=Sign in"`,
  `"role=button[name=Save]"`, bare XPath) parses into the model. Each driver compiles
  locators to its native form; WebDriver BiDi has `browsingContext.locateNodes` with CSS,
  XPath, inner-text and accessibility locators.
- **Strictness.** A locator that matches several elements fails with
  `AMBIGUOUS_LOCATOR`, listing the first matches, unless the caller wrote `.first` or
  `.nth(i)`. Declarative workflows keep nauto 2's first-match behaviour by default.

### 3.4 One action registry

Each action is defined once, as an API method with metadata (`@action(name=...,
read_only=..., capability=...)`). Three things are derived from it:

1. the **declarative IR**: a workflow step is a call to that method, so
   `PlaywrightDriver.run()` disappears and workflows and scripts share semantics;
2. the **JSON Schema** of each action (`nauto actions --json`, `GET /api/schema`, MCP tool
   input schemas);
3. the **reference documentation** for humans and agents (generated Markdown, checked for
   freshness by a test, like `sync.py` today).

### 3.5 Library API sketch

```python
import nauto
from nauto import expect

with nauto.launch("firefox", headless=False) as browser:  # BrowserSpec shorthand
    page = browser.new_page()
    page.goto("https://example.com")
    page.get_by_role("link", name="More information").click()
    expect(page).to_have_url("*iana.org*")

# nauto 2 style keeps working: selector-first methods and @nauto.task
report = nauto.run(signup, rows, browsers=["chrome", "firefox", "webkit"], parallel=8)

# a named session that outlives one call, or one attached to a running browser
session = nauto.sessions.open("chrome", name="checkout")
attached = nauto.connect("http://127.0.0.1:9222")  # CDP or WebDriver endpoint

# the cluster as a browser grid
cluster = nauto.cluster("https://nauto.internal", token=...)
with cluster.launch("safari") as browser:
    ...
```

### 3.6 Errors that explain themselves

Every `NautoError` carries a stable `code`, a one-line `message`, a `hint` and
structured `details`, and serialises with `to_dict()` for HTTP and MCP. Examples:

| Code | Example message and hint |
|---|---|
| `ELEMENT_NOT_FOUND` | No element matches `#submit` after 10 s. Hint: two buttons have the text "Submit": `role=button[name="Submit order"]`, `#order-submit` |
| `ELEMENT_NOT_ACTIONABLE` | `#save` is covered by `<div class="modal-backdrop">`. Hint: close the dialog first |
| `AMBIGUOUS_LOCATOR` | `.item` matches 12 elements. Hint: use `.first`, `.nth(i)` or a narrower locator |
| `UNSUPPORTED` | `route()` needs `network_intercept`, which `safari@webdriver` lacks. Supported by: chrome, msedge, firefox, webkit |
| `BROWSER_NOT_INSTALLED` | Playwright's Firefox build is not installed. Hint: `playwright install firefox`, or use `firefox@webdriver` for the installed Firefox 1xx |
| `POLICY_BLOCKED` | Navigation to `http://169.254.169.254/` is blocked by the network policy (private network) |

Near-miss hints come from a quick DOM probe made only after a failure, so they cost
nothing on success.

### 3.7 Testing framework

- **pytest plugin** (`pytest11` entry point, installed with the package):
  - fixtures `browser`, `context`, `page`, their async variants, and `nauto_config`;
  - options `--browser chrome --browser firefox` (repeatable; each test runs per
    browser), `--driver`, `--headed`, `--slow-mo`, `--trace`, `--base-url`,
    `--nauto-cluster URL` (grid mode);
  - marks `only_browsers(...)`, `skip_browsers(...)` and `requires(capability)`;
  - screenshot, trace and console log attached to failed tests; the browser recorded in
    JUnit properties.
- **`expect()`**: web-first, auto-retrying assertions (`to_have_text`, `to_be_visible`,
  `to_have_url`, `to_have_count`, `to_have_value`, ...) built on the driver port, so they
  behave the same on every browser.
- **Unit-level tests**: `page.set_content()`, request mocking and `expect` let a test
  exercise one component or page in isolation. A later, optional adapter runs JavaScript
  unit-test pages (Mocha, Jasmine, QUnit) in each browser and reports every JS test as a
  pytest item.
- **Distribution**: locally with `pytest -n` (pytest-xdist workers each own a pool);
  across machines in **grid mode**, where tests run in the CI process and browsers come
  from the cluster through the `remote` driver.

### 3.8 Agent surface: sessions and MCP

- **`SessionManager`** (library): named, long-lived sessions with idle timeouts, a
  maximum count, a network policy per session, and attachment to running browsers.
- **Accessibility snapshot with refs**: `page.snapshot()` returns a compact tree of
  roles, names, states and stable refs (`e12`), computed by injected JavaScript so it
  works on every driver. `page.ref("e12")` is a locator.
- **Recorder**: every session keeps its step log. `session.export(format="python" |
  "pytest" | "json")` writes a nauto task, a pytest test or a declarative workflow, which
  is then statically validated. This is how agents produce durable scripts.
- **MCP server** (`nauto mcp`, official `mcp` SDK; stdio for local use, streamable HTTP
  mounted in the gateway for cluster use):

  | Group | Tools |
  |---|---|
  | Sessions | `browser_open`, `browser_close`, `browser_sessions`, `browser_tabs` |
  | Navigation | `navigate`, `navigate_back`, `reload` |
  | Observation (read-only) | `page_snapshot`, `screenshot`, `read_text`, `extract`, `console_messages`, `network_requests` |
  | Interaction | `click`, `type`, `fill_form`, `select_option`, `check`, `hover`, `drag`, `press_key`, `upload_file`, `handle_dialog`, `wait_for` |
  | Verification | `expect` (the `expect()` assertions as a tool) |
  | Automation | `run_steps` (declarative, safe), `export_script`, `validate_script`, `run_script`, `evaluate` |

  - Input schemas come from the action registry; outputs use MCP structured output and
    tool annotations (`readOnlyHint`, `openWorldHint`).
  - Errors are returned as `NautoError.to_dict()`, so an agent can act on `code` and
    `hint`.
  - Page content is returned inside explicit untrusted-content markers, to make prompt
    injection from web pages easier to resist.
  - `run_script` (Python on the host) and `evaluate` (JavaScript in the page) are off
    unless enabled with `--allow-code` / `--allow-evaluate`. `run_steps` is the safe
    default, because declarative workflows never execute code.
  - `upload_file` reads only from directories passed with `--allow-path`, and the network
    policy (for example `--block-private-networks`) applies to every session.
  - Resources: `nauto://reference/api`, `nauto://reference/actions`, `nauto://skills/*`.

### 3.9 Cluster

```mermaid
flowchart LR
    C["Clients<br/>CLI · SDK · pytest grid mode · UI · MCP agents"] -->|"HTTPS: REST, SSE, WebSocket<br/>bearer token or session cookie"| G["Gateway × N<br/>(stateless ASGI)"]
    G <--> R[("Redis, internal network<br/>streams per browser label<br/>worker registry · run state")]
    R <--> W1["Worker<br/>labels: chrome, firefox"]
    R <--> W2["Worker<br/>labels: webkit"]
    R <--> W3["Worker (macOS)<br/>labels: safari"]
    W1 & W2 & W3 --> A[("Artifact store<br/>volume or S3")]
    G --> A
```

- **Work units.** A *run* fans out into *jobs* (one per data row × browser × task or
  workflow). Jobs go on Redis Streams, one stream per browser label. Workers advertise the
  specs they can serve and their free capacity, and pull with `XREADGROUP` only when they
  have room, which gives backpressure for free. One run can therefore spread over every
  worker.
- **Delivery.** At-least-once: a job is acknowledged after its result is stored, results
  are keyed by job attempt (idempotent), and a heartbeat extends the lease. Pending jobs
  of a dead worker are reclaimed with `XAUTOCLAIM`, and jobs that keep failing go to a
  dead-letter stream. Cancellation is published to workers. On `SIGTERM` a worker stops
  claiming, finishes or hands back its jobs, and exits, so autoscaling never loses work.
- **Warm pods.** Workers are long-lived and keep their browser pools between jobs.
  Python scripts still run in a separate script-host process (same isolation as nauto 2),
  but one host serves all of a run's jobs on that worker instead of one host per task.
- **Interactive sessions** (agents, pytest grid mode). `POST /api/sessions` places a
  session request on the label's stream; a worker claims it, opens a context and registers
  `session → worker` with a TTL. The gateway relays commands through the worker's command
  stream and waits for the reply. Workers only make outbound connections to Redis and the
  artifact store, never accept inbound ones. A session on a dead worker ends with
  `SESSION_LOST`, because browser state cannot be migrated.
- **Live view on demand.** Frames are produced only for jobs and sessions with a
  subscribed viewer, and delivered over WebSocket.
- **Artifacts** (screenshots, traces, downloads, videos, reports) go to a pluggable store
  with expiring download links.
- **Gateway**: Starlette on uvicorn. REST with an OpenAPI schema, SSE for run events,
  WebSocket for live frames and session streaming, the MCP HTTP endpoint, and nauto 2's
  token model (bearer token, or an HMAC-derived HttpOnly SameSite=Strict cookie).
- **Operations**: Prometheus `/metrics` (queue lag per label, jobs/s, pod launches, step
  latency) and optional OpenTelemetry traces. Compose for single hosts; a Helm chart with
  a KEDA scaler on stream lag for Kubernetes.
- **Security model unchanged in substance**: scripts are trusted code from authenticated
  users, run only in script hosts with scrubbed environments, never imported by the
  gateway. Declarative workflows and MCP `run_steps` remain the code-free path.

### 3.10 Agent skills and documentation

```text
skills/
  nauto/                 SKILL.md: write scripts with the API; references/api.md (generated)
  nauto-testing/         SKILL.md: write and debug cross-browser pytest tests, flakiness
  nauto-browser-agent/   SKILL.md: drive live sessions through MCP; snapshot → act by ref
                         → verify → export a script
  nauto-cluster/         SKILL.md: deploy, scale and operate the cluster; submit runs
  nauto-contributing/    SKILL.md: architecture map; add an action, a driver or a tool
AGENTS.md, CLAUDE.md     repository conventions, commands, boundaries
llms.txt                 index of generated reference pages
```

- `references/api.md`, `references/actions.md` and the MCP tool list are generated from
  the code (`nauto docs generate`), and a test fails when they are stale.
- A test parses every code block in every skill and checks that each `nauto.*`, `page.*`
  and `expect(...)` call exists with those keyword arguments. This extends the check in
  `tests/unit/test_docs.py` and is the main defence against hallucinated APIs.
- `nauto skills install [--project | --user]` copies the skills to `.claude/skills/`
  (or the user's directory); a plugin manifest bundles the skills with the MCP server
  configuration.

## 4. Implementation plan

Each phase ends with the full suite green (`ruff`, `mypy --strict`, pytest, UI tests),
updated docs and skills, and its own commit series on a `refactor/nauto-v3` branch
cut from `refactor/nauto-v2`. Integration tests are behaviour-level and are kept,
adapted only where an API deliberately changes, so they are the safety net for the
rewrite.

### Phase 1: core and the driver port (internal, size L)

- Create `nauto.core`: error codes and `to_dict()`, locator model and string parser,
  `BrowserSpec`, capabilities, split `RunnerConfig` into `LaunchOptions`,
  `ContextOptions`, `SchedulerOptions`, `Timeouts`, `ArtifactOptions`, with a compatibility
  constructor for the old flat form.
- Define `drivers/base.py`. Move the Playwright code to `drivers/playwright` behind it.
- Rebuild `nauto.api` on the port: no Playwright imports outside the adapter. Keep the
  generator for the sync API.
- Make the workflow executor call API methods; delete `PlaywrightDriver`.
- Add the fake driver; port unit tests from `tests/support.py` fakes to it.
- Import-boundary test.
- **Done when:** the 479 existing tests (adapted) pass on Playwright Chromium and Chrome,
  no module outside `drivers/playwright` imports Playwright, and the import test passes.

**Status: done.** What landed:

- Package layout: `nauto.core` (errors, config, options, results, events, locators,
  specs, capabilities, network, egress, artifacts, redaction, environment),
  `nauto.drivers` (`base`, `playwright`, `fake`), `nauto.workflows` (IR, templates,
  parsers), `nauto.api` (the browser API) and `nauto.engine` (adds `sessions.py`,
  `jobs.py`, `standalone.py`). `engine/backend.py` and `engine/playwright_backend.py` are
  gone.
- The driver port (`drivers/base.py`) takes typed `Locator`s and millisecond timeouts and
  raises only nauto errors. The API (`api/aio.py`) talks only to it; `playwright_page`,
  `playwright_context` and `Element.locator` (Playwright's) gave way to `native` (the
  driver's own object, async only) and `Element.locator` (nauto's `Locator`).
- Workflow steps call API methods (`engine/executor.py`), so workflows and scripts share
  one implementation of every action. `PlaywrightDriver.run()` and its 40-case `match`
  are gone.
- Errors have stable codes, hints and details. The Playwright adapter reads Playwright's
  call log to tell `ELEMENT_NOT_FOUND`, `ELEMENT_NOT_ACTIONABLE` (with the covering
  element) and `AMBIGUOUS_LOCATOR` (with the candidates) apart; step results carry `code`
  and `hint`.
- Strict selectors for scripts (decision 4): actions and single-value reads fail on
  ambiguous selectors; waits and visibility checks use the first match; workflows always
  use the first match; `strict_selectors=False` restores nauto 2 behaviour. New element
  helpers `first`, `last`, `nth`, `filter`, and `drag_by` (the `drag` step's action).
- Capabilities are declared per driver and browser and checked by the API before it calls
  the driver (`UnsupportedError`, code `UNSUPPORTED`).
- `nauto.drivers.fake.FakeDriver` replaces the test-suite's fake backend and is public.
- `tests/unit/test_architecture.py` enforces the dependency rule on every import;
  `mypy --strict` checks that both drivers satisfy the port.
- Verification: ruff and `mypy --strict` clean; the whole suite passes on installed Chrome
  (unit, service and integration tests).

Deviations from the plan:

- `RunnerConfig` stays one flat settings model (so `NAUTO_*` variables and the documented
  settings are unchanged). It *derives* the option groups drivers receive
  (`launch_options()`, `context_options()`, `spec`); scheduler, timeout and artifact
  groups were not needed by any driver and were not split out.
- Near-miss hints from a DOM probe after `ELEMENT_NOT_FOUND` (section 3.6) are not done
  yet; they fit Phase 4 (agent ergonomics).
- `connect()` is on the port's roadmap (section 3.3) but not in Phase 1's port; it comes
  with sessions in Phase 4.

### Phase 2: multi-browser engine and the pytest plugin (size M)

- Pool keyed by `BrowserSpec`; `Job.browser`; per-browser results and JUnit; `browsers=`
  in `nauto.run`, `--browser` (repeatable) in the CLI.
- Playwright matrix: `chromium`, `chrome`, `msedge`, `firefox`, `webkit`; Opera via
  `executable`, best effort.
- `nauto.testing` plugin, `expect()`, failure artifacts, capability marks.
- Example test suite in `examples/tests/`.
- CI matrix: Linux (chromium, firefox, webkit), Windows (msedge, chrome), macOS (webkit).
- **Done when:** the example suite runs on every installed browser from one `pytest`
  command, with per-browser reports.

**Status: done.** What landed:

- Jobs carry a browser (`Job.browser`, `job.on("firefox")`, `Job.across(jobs, browsers)`);
  the runner keeps one pool per browser spec, started on first use and sharing one driver
  per driver name. `JobResult.browser`, `Runner.pools()`, `nauto.run(..., browsers=[...])`
  and a repeatable `--browser` in the CLI; JUnit test cases carry the browser in their
  class name and a `browser` property.
- `nauto.expect(page_or_element)`: retrying assertions for sync and async objects, over
  the `assert_*` methods (plus the new `Element.assert_count`).
- `RunnerConfig.base_url` (`NAUTO_BASE_URL`): relative URLs in `goto` and `fetch`.
- `BrowserSpec` names: `chromium:/path/to/exe` runs another browser of a family by its
  executable (Opera, Brave; best effort, unverified here).
- `nauto.testing.plugin`, registered as a `pytest11` entry point: `page`, `browser`,
  `browser_spec`, `base_url` and `nauto_config` fixtures; each test parametrised per
  `--browser`; one browser per spec for the whole run and a fresh context per test;
  `only_browsers`, `skip_browsers` and `requires(capability)` marks (skipping before any
  launch); a screenshot of every tab on failure, named in the report and in JUnit
  properties; traces with `--nauto-trace`; `--headed`, `--slow-mo`, `--base-url`,
  `--nauto-artifacts`; launch problems fail setup with the install hint.
- `examples/tests/` (7 tests over the demo site) and `docs/TESTING.md`.
- CI: a `browsers` job runs the example suite on Linux (Chromium, Firefox, WebKit),
  Windows (Chrome, Edge) and macOS (WebKit).
- Verification: the example suite passes in Chrome and Edge here (14 runs); plugin tests
  run hermetically on the fake driver (`--browser chromium@fake`) and end to end on Chrome.

Deviations and limits:

- No async fixtures (`async_page`): the plugin drives browsers from its own event loop
  thread, and async tests would need pytest-asyncio's loop; async code can use
  `nauto.async_browser()` meanwhile.
- The full integration suite still runs on Chromium only; Firefox and WebKit are covered
  by the example suite in CI, which has not run yet (Playwright's Firefox and WebKit are
  not installed on this machine).
- Unit tests of JavaScript code in browsers (Mocha/QUnit pages as pytest items) are not
  done; they remain an optional follow-up.

### Phase 3: WebDriver driver (BiDi + Classic) and conformance (size L)

- Async BiDi client over `websockets`; Classic over `httpx` for session creation and as a
  fallback for browsers with partial BiDi (Safari).
- Launchers: Firefox directly over BiDi; chromedriver, msedgedriver, operadriver and
  safaridriver when they are on `PATH` or configured (no automatic downloads by default);
  remote grids by URL.
- Injected actionability and snapshot scripts; locator compilation; network interception
  through `network.addIntercept`; user contexts for isolation; egress-proxy launch
  settings per browser.
- A **conformance suite**: one parametrised integration suite over every available
  driver × browser, skipping by capability. It generates the capability matrix in the
  docs.
- **Done when:** the conformance suite passes on `firefox@webdriver` and
  `chrome@webdriver` locally, and on `safari` on a macOS CI runner.

**Status: done.** What landed:

- `nauto.drivers.webdriver`: an async WebDriver BiDi client (`connection.py`, over the
  `websockets` package), launchers (`launch.py`) and the driver (`driver.py`).
  `firefox@webdriver` starts the installed Firefox with a fresh profile and connects
  to its own BiDi endpoint (no geckodriver); `chrome@webdriver`, `msedge@webdriver` and
  `safari` start `chromedriver`, `msedgedriver` or `safaridriver` from `PATH` and ask for
  a BiDi session. nauto never downloads drivers; missing ones fail with
  `BROWSER_NOT_INSTALLED` and what to install.
- `injected.js`: nauto's in-page engine in an isolated sandbox per frame: locator
  resolution (CSS, XPath, text, role and accessible name, label, placeholder, test id,
  `text=`/`role=`/`id=` engines, chains, `nth`, `has_text`, frames), actionability
  (attached, visible, stable, enabled, editable, hit target), HTML5 drag simulation for
  draggable elements. Python polls it and acts with `input.performActions`, so the
  WebDriver driver auto-waits and reports `ELEMENT_NOT_FOUND`, `ELEMENT_NOT_ACTIONABLE`
  and `AMBIGUOUS_LOCATOR` like the Playwright driver.
- Isolation through BiDi user contexts; request interception, mocking and extra headers
  through one network intercept; response capture; dialogs; init scripts; cookies;
  screenshots, frames for live view and PDFs; egress-proxy preferences for Firefox and
  flags for Chromium-based browsers.
- `RunnerConfig.driver` (`NAUTO_DRIVER`), `safari` as a browser family; the pytest
  plugin's `browsers(...)` mark; `nauto.drivers.capability_matrix()`.
- `tests/conformance`: 14 tests over every behaviour above, run in each browser and
  driver available (`NAUTO_CONFORMANCE_BROWSERS`). Here: Chrome (Playwright) and
  Firefox 162 (WebDriver), 28 runs, all passing. The workflow action suite also passes
  on `firefox@webdriver`.
- `docs/BROWSERS.md` with the capability matrix (kept current by a test); a CI
  `conformance` job for Linux (Chromium, Firefox, WebKit, Firefox and Chrome over
  WebDriver), Windows (Chrome, Edge, and all three over WebDriver) and macOS (WebKit,
  Safari).

Deviations and limits:

- No WebDriver Classic fallback: Safari is driven over BiDi only, with conservative
  capabilities, and is unverified until the macOS CI job runs. `chrome@webdriver` and
  `msedge@webdriver` are unverified here too (no drivers installed locally).
- Not yet with the WebDriver driver: downloads, `fetch`, storage state, permissions,
  geolocation, offline mode, traces, locale/timezone/user-agent emulation. They are
  declared unsupported and fail clearly.
- Remote grids by URL (Selenium Grid, cloud vendors) are not wired yet; the client and
  the driver-server path are the building blocks.

### Phase 4: sessions, snapshot, recorder and the MCP server (size M)

- `SessionManager`, `nauto.connect()` (CDP and WebDriver endpoints).
- Accessibility snapshot with refs, `page.ref()`.
- Recorder and `export` to Python, pytest and JSON; exported scripts validated
  statically.
- `nauto mcp` (stdio and streamable HTTP), tools generated from the registry, gated
  code tools, untrusted-content markers, `.mcp.json` example.
- **Done when:** an MCP client test drives the demo site through stdio (open, snapshot,
  fill the form by ref, verify, export a script), and the exported script passes when run
  with `nauto run`. A snapshot test pins the tool list and schemas.

**Status: done.** What landed:

- `page.snapshot()`: an outline of roles, names and states with stable refs, computed
  by a page script (`api/snapshot.js`) so it works with every driver; refs live in a
  `data-nauto-ref` attribute. `page.ref("e12")` and the `ref=` selector (a `Ref` locator
  part both drivers compile).
- Recording: with `record=True` (or `browser.start_recording()`) each successful
  outermost action is kept with its arguments (secrets masked, defaults dropped); refs
  are replaced by durable locators (role and name, test id, label, id, or a CSS path).
  `browser.export("python" | "pytest" | "json")` (`api/recording.py`).
- `nauto.SessionManager`: named, long-lived sessions with limits (`SESSION_LIMIT`,
  `SESSION_EXISTS`, `SESSION_NOT_FOUND`) and idle timeouts. `Driver.connect()` and
  `nauto.connect(endpoint)`: Playwright over CDP or a Playwright server, WebDriver over a
  BiDi WebSocket; the browser keeps running afterwards.
- `nauto mcp` (`nauto[mcp]`, MCP Python SDK 2.x): 26 tools (sessions, navigation,
  snapshot, screenshot, text, extraction, interaction by ref or selector, dialogs,
  waits, `expect`, `run_steps`, `export_script`, `validate_script`) plus `run_script` and
  `evaluate` behind `--allow-code` and `--allow-evaluate`; tool annotations; nauto's
  error JSON; untrusted-content markers; `--allow-path` for uploads; the network policy
  per session; stdio, or streamable HTTP with a bearer token beyond loopback; three
  reference resources; `docs/MCP.md` and `examples/agents/mcp.json`.
- Tests: the tool list and its gates are pinned (fake driver); recorder code generation;
  sessions; snapshot, refs and export in the conformance suite (Chrome and Firefox over
  WebDriver); an MCP client over stdio fills the demo form by ref, checks it, exports a
  script, and that script passes with `nauto run`.

Deviations and limits:

- Snapshots do not descend into `<iframe>` content yet, and the ref attribute is visible
  to page scripts.
- No console or network-log tools yet (the driver port has no console events).
- `connect()` opens a fresh context in the running browser; it does not take over the
  browser's existing tabs or signed-in profile.
- Near-miss suggestions for `ELEMENT_NOT_FOUND` (section 3.6) are still to do.

### Phase 5: the cluster (size L)

- `cluster/protocol.py`; `Broker` interface with Redis Streams and in-memory
  implementations; job-level fan-out, label routing, leases, reclaim, dead letters,
  cancellation, graceful drain.
- Workers with warm pools, per-run script hosts and the session host.
- Starlette gateway with REST, SSE, WebSocket, OpenAPI, auth, MCP mount, artifact
  store (filesystem and S3), on-demand live view, metrics.
- `remote` driver for the library and pytest grid mode; `nauto submit` on the new API.
- Remove RQ, Flask, waitress and the v1 business endpoints.
- UI: runs, jobs and sessions, with live view over WebSocket; the orders screens removed.
- Compose file updated; Helm chart with KEDA (optional, can be a follow-up).
- **Done when:** on the compose stack with workers for two browser labels, a 100-job
  matrix spreads across workers; killing a worker mid-run gets its jobs reclaimed and
  finished elsewhere; pytest grid mode runs the example suite against the stack; an MCP
  client works over HTTP.

**Status: done, with follow-ups.** What landed:

- `nauto.cluster` replaces `nauto.server`: `protocol.py` (run requests, jobs, session
  commands), `store.py` (Redis Streams per browser label, consumer group `workers`, run
  state, events, frames, workers, session routes), `worker.py`, `gateway.py` (Starlette),
  `library.py` (the script library), `hosting.py` and `reference.py` (moved), `cli.py`
  (`nauto serve` on uvicorn, `nauto worker`). Extra `cluster` (redis, starlette, uvicorn);
  `server` is kept as an alias.
- Runs fan out to one job per row × browser (× workflow, unless `chain`). Workers pull
  only with free capacity, keep one warm `Runner`, run Python jobs of one run claimed
  together in one script host, renew claims, take over idle claims, bury jobs after
  `max_deliveries`, honour cancellation and drain on SIGTERM. Results are written with
  `HSETNX`, so redelivered jobs are counted once.
- Remote sessions: `POST /api/sessions` → a session job → the worker's MCP tool server
  (`build_server(manager=…)`); tool calls relayed through per-worker command streams and
  one-shot reply lists. `run_script`, `evaluate` and `upload_file` stay disabled.
- Gateway: runs, results, cancel, events (cursor), SSE stream, frames on demand,
  artifacts (filesystem, path-checked), workers, queues (waiting/running per label),
  sessions, scripts, reference, config, health; token or signed expiring cookie; JSON
  only, size limits, `Host` allow-list, security headers.
- `RunnerConfig.browser_spec()` resolves labels with the configured driver;
  `dump_workflow` moved to `nauto.workflows.ir`.
- Removed: RQ, Flask, waitress, the orders/users endpoints, the DELTA/TEST catalog,
  email reports, the orders UI and the v1 journal importer (journals now fail with a
  hint to convert them with nauto 2). `examples/library/page_report.py` keeps the old
  catalog's example script.
- Web UI on the new API: Runs (workers with labels and load, cancel, browsers per run,
  results with browser column) and Scripts (browsers and workflow choice in the run
  dialog); `#/runs/<id>` links work. Compose: `gateway` and `worker` services, shared
  `artifacts` volume, `NAUTO_LABELS`/`NAUTO_CAPACITY`/`NAUTO_DRAIN_SECONDS`,
  `stop_grace_period`.
- Tests: `tests/cluster` (21, fakeredis + fake driver + a real script host); the UI
  suite rewritten (26). Docs: `docs/CLUSTER.md`, README, DESIGN, SCRIPTING.

Deviations from the plan:

- No `Broker` interface or in-memory broker: `RunStore` talks to `redis.asyncio`
  directly and tests use fakeredis, which covers the stream semantics we rely on.
- No WebSocket. Run events have an SSE stream for API clients; the web UI keeps
  one-second cursor polling; live view is a polled JPEG whose request marks the job as
  watched (workers store frames only then).
- Results are keyed by job id, not job attempt; a session whose worker dies ends as
  `SESSION_NOT_FOUND` when its route expires (no `SESSION_LOST` code yet).

Verification: full suite 579 passed with Chrome; mypy strict and ruff clean; UI tests
and build pass. On this Windows machine (no Docker running, no Redis server) a real
gateway and two worker processes ran against fakeredis's TCP server: a 24-job matrix
(2 workflows × 6 rows × Chrome and Firefox over WebDriver BiDi) passed, with Chrome jobs
spread over both workers and Firefox only on the worker serving it; `nauto submit` ran
a Python script in both browsers (12/12); a worker killed mid-run had its 3 claimed
jobs taken over by the other (12/12 passed); a remote Firefox session was driven over
HTTP; the web UI showed a live Firefox view. Not verified: the compose stack itself and
a real Redis server.

Follow-ups (not built): the `remote` driver and pytest grid mode, the MCP server over
HTTP on the gateway, an S3 artifact store, OpenAPI, Prometheus metrics, a Helm chart
with KEDA scaling, and a compose-stack run of the done criteria (100-job matrix,
worker kill, grid mode).

### Phase 6: skills, generated reference and packaging (size S)

The skills are written as each phase lands. This phase finishes them: generated
references, the skill code-block test, `AGENTS.md`/`CLAUDE.md`, `llms.txt`, `nauto skills
install`, the plugin manifest, a migration guide from nauto 2, and rewritten
`README.md` and `DESIGN.md`.

- **Done when:** every skill's code blocks pass the API check, generated references are
  fresh, and a fresh agent session can write and run a cross-browser test using only the
  skills.

**Status: done.** What landed:

- `skills/`: `nauto` (scripts), `nauto-testing` (cross-browser pytest tests and flaky
  tests), `nauto-browser-agent` (the MCP loop, errors, safety), `nauto-cluster` (deploy,
  submit, scale, diagnose) and `nauto-contributing` (recipes for changing nauto).
- `nauto.docgen`: seven references generated from the code (API with signatures,
  workflow actions, error codes with what to do, settings, CLI, browsers and
  capabilities, MCP tools) under `skills/*/references/`, plus `llms.txt`. `nauto docs
  NAME` prints one page from an installed copy; `--write` and `--check` refresh and
  verify a checkout (also a CI step and a unit test).
- `nauto.skills` and `nauto skills list | path | install [--project DIR | --user |
  --dest DIR] [--force]`; the skills ship in the wheel as `nauto/_skills`.
- MCP resources `nauto://skills/<name>` and `nauto://reference/errors`; the server's
  instructions point to them, and its reference resources now come from `docgen`.
- `.claude-plugin/plugin.json` and `marketplace.json`: the repository is a Claude Code
  plugin bundling the skills and `nauto mcp`.
- `AGENTS.md` (commands, layout, rules), `CLAUDE.md` (imports it), `docs/MIGRATING.md`;
  README (intro, features, agents and skills, commands, development, migration summary)
  and DESIGN (nauto 3, agent documentation, module map, decisions, testing) revised.
- `tests/unit/apicheck.py`: example code is checked by following types through the
  sync API's return annotations, so `page.find(...).filter(text=...)` or
  `expect(...).to_have_txt` fail; keyword arguments are checked against signatures. It
  covers README, AGENTS.md, the user guides and the skills. `tests/unit/test_skills.py`:
  front matter, links, JSON workflows, freshness, the manifest, install, CLI and MCP
  resources.
- Packaging: version 3.0.0, description, keywords, project URLs; `types-waitress` and
  the obsolete catalog exclude removed.

Verification: a fresh agent (a subagent given only the installed skills and the demo
site, forbidden from reading the repository) wrote a conftest and five tests (form
success and validation, the shop list and table, delayed content and a loaded list on
`waits.html`) and ran them in Chrome and Firefox over WebDriver BiDi from one pytest
command: 10 passed on its first run, re-run here with the same result. Its notes on
gaps (a relative path in the example conftest, headless as the default, how
`to_have_count` counts, no negated assertions, how to tell which browsers are
installed) were fixed in `nauto-testing`. The wheel was built and, unpacked, found its
skills, installed them and served references.

Deviations and limits:

- README and DESIGN were revised rather than rewritten from scratch.
- The skills' failure-diagnosis guidance was not exercised by the fresh agent, because
  nothing failed; the cluster and contributing skills were not tried by a fresh agent.
- The plugin manifest's format is checked for consistency, not loaded by Claude Code in
  a test.

```mermaid
flowchart LR
    P1["1 · core + driver port"] --> P2["2 · multi-browser + pytest"]
    P1 --> P3["3 · WebDriver + conformance"]
    P1 --> P4["4 · sessions + MCP"]
    P2 & P3 & P4 --> P5["5 · cluster"]
    P2 & P3 & P4 & P5 --> P6["6 · skills + docs"]
```

After Phase 1, Phases 2, 3 and 4 touch mostly separate packages (`testing/` + the pool;
`drivers/webdriver/`; `engine/sessions` + `mcp/`) and can proceed in parallel.

## 5. Decisions to confirm

| # | Decision | Recommendation |
|---|---|---|
| 1 | Remove the v1 business logic (orders/users endpoints, `DELTA`/`INA` catalog, per-order email reports, orders UI) and the v1 journal importer | Remove. Git history keeps them; a migration note points there |
| 2 | Replace RQ with a Redis Streams broker, Flask/waitress with Starlette/uvicorn | Yes: job-level fan-out, warm pods and streaming need both |
| 3 | WebDriver support: own async BiDi + Classic client, or depend on Selenium | Own client: async end to end, small, no Selenium Manager downloads; Selenium Grid and cloud grids still work through the protocol |
| 4 | Strict locators (fail on several matches) by default for scripts and tests | Yes; workflows keep first-match by default |
| 5 | Keep XML and CSV workflow formats alongside JSON (and add YAML) | Keep: they already work and are tested |
| 6 | Branching | `refactor/nauto-v3` from `refactor/nauto-v2`; merge v2 into `master` first if it is final |

## 6. Risks and verification limits

- **WebDriver BiDi maturity differs by browser**, Safari most of all. Capabilities and
  the conformance suite make the gaps explicit instead of hiding them.
- **Actionability outside Playwright** is the main flakiness risk. The injected script
  gets its own conformance tests (overlays, animations, detached nodes, disabled
  controls, scrolling containers).
- **Scope.** This is several large changes. Each phase is mergeable on its own, and
  nauto 2's behaviour stays covered by its tests until a phase deliberately changes it.
- **What this machine can verify** (Windows 11): installed Chrome, Edge and Firefox. Not
  installed: Playwright's Firefox and WebKit builds (`playwright install firefox webkit`
  downloads them), Opera, and Safari, which needs macOS and therefore a macOS CI runner.
  Docker Desktop is available for the cluster phase but is off by default.
