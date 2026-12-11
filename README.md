# nauto

**Parallel browser automation you can import or run.** Describe a workflow once, as a
Python-like script or as JSON, XML or CSV, and nauto compiles it to one typed,
validated representation, then runs many of them at the same time in isolated browser
contexts hosted by a pool of browser processes ("pods"). Use it as a **library** from
your own Python code, as a **CLI** that produces JSON and JUnit reports, or as a small
**job service** (HTTP API, web UI, Redis-backed workers).

```bash
nauto run examples/*.nauto examples/*.json -j 8 --junit report.xml
```

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Installation](#installation)
- [Concepts](#concepts)
- [Writing workflows](#writing-workflows): [script](#python-like-script-nauto) ·
  [JSON](#json) · [XML](#xml) · [CSV](#csv) · [variables](#variables-and-templates) ·
  [selectors](#selectors)
- [The scripting language guide](docs/SCRIPTING.md) (separate page)
- [Parallel and data-driven runs](#parallel-and-data-driven-runs)
- [Using nauto as a library](#using-nauto-as-a-library)
- [Using nauto as a framework (CLI)](#using-nauto-as-a-framework-cli)
- [Action reference](#action-reference)
- [Configuration reference](#configuration-reference)
- [The job service](#the-job-service)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Migrating from nauto 1](#migrating-from-nauto-1)

## Features

- **Four input formats, one IR.** A Python-like scripting language (`.nauto`), JSON, XML
  and CSV all compile to the same validated steps; `nauto compile` shows the result.
  v1 journal files still load.
- **Complete browser action suite.** 40 actions: navigation and history, left/right/middle
  and double clicks with modifiers, hover, press-and-hold, drag by offset, HTML5
  drag-and-drop, scrolling, typing, filling, key chords, select/check, DOM and custom
  events, explicit and condition-based waits (element states, URL, network idle),
  auto-retrying assertions, extraction, logging, HTML snapshots and screenshots.
- **Built for parallelism.** Jobs run concurrently; browser pods launch lazily, host
  several isolated contexts each, are recycled to bound memory and are replaced after
  crashes, with jobs retried automatically.
- **Resilient by design.** Playwright's auto-waiting, retrying assertions, per-step
  `retries` and `optional` steps, per-step and per-job timeouts, and failure screenshots.
- **Secure with untrusted input.** The script language is compiled without ever being
  executed; XML is parsed with DTDs and entities disabled; every parser has resource
  limits. A network policy, enforced by an egress proxy, can block private networks and
  restrict hosts, including on redirects. Secrets are redacted from all output. See
  [Security](#security).
- **Watch runs as they happen.** Run events stream step results, script logs and live
  screenshots to your code (`on_event`). The job service's web UI uses them to show each
  job's browser live, stream logs, and tell you when a task passed or failed.
- **Scripts from the browser.** Write, validate, save and run scripts in the web UI, once
  or once per data row in parallel.
- **Library and framework separated.** `import nauto` has no framework overhead; the CLI
  and the service are thin layers on top.

## Quick start

```bash
git clone https://github.com/edwardyliu/browser-automation.git && cd browser-automation
pip install .                     # or: uv sync
playwright install chromium       # browser binaries (or use --channel chrome)

# serve the demo site that the examples use (keep it running)
python -m http.server 8000 --directory examples/site

# in another terminal: run all four example workflows in parallel
nauto run examples/signup.nauto examples/mouse.json examples/waits.xml examples/events.csv
```

```text
PASS  signup    2.01s
      > Welcome, Ada Lovelace! (Japan)
PASS  mouse     2.14s
PASS  waits     3.05s
      > items: alpha, beta, gamma
PASS  events    2.43s
      > events done
4 passed, 0 failed, 0 skipped in 3.70s (concurrency 4, 1 pod(s))
```

With `uv sync`, prefix the commands with `uv run` (or activate `.venv`).

## Installation

| Requirement | Version |
|---|---|
| Python | 3.11 or later |
| A browser | Playwright's Chromium/Firefox/WebKit builds, or an installed Chrome/Edge |
| Node.js (web UI only) | 22.12 or later |
| Redis (service only) | 6 or later |

nauto is not published on PyPI; install it from this repository:

```bash
pip install "nauto @ git+https://github.com/edwardyliu/browser-automation.git"          # library + CLI
pip install "nauto[server] @ git+https://github.com/edwardyliu/browser-automation.git"  # + job service
pip install ".[server]"                      # or, from a clone
playwright install chromium                  # or firefox / webkit
playwright install --with-deps chromium      # Linux: also installs system libraries
```

Do not `pip install nauto` from PyPI: that name does not belong to this project.

Instead of downloading a browser you can drive an installed one:
`nauto run ... --channel chrome` (or `msedge`), or `RunnerConfig(channel="chrome")`.

**Docker.** The image bundles the browsers, the CLI, the service and the web UI:

```bash
docker build -t nauto:2 .
docker run --rm -v "$PWD/examples:/work:ro" nauto:2 validate /work/signup.nauto
# run against the demo site served on the host (python -m http.server 8000 ...)
docker run --rm --init --shm-size=1g --add-host=host.docker.internal:host-gateway \
  -v "$PWD/examples:/work:ro" nauto:2 run /work/signup.nauto \
  --var base_url=http://host.docker.internal:8000 --artifacts /tmp/artifacts --no-sandbox
```

`--no-sandbox` is needed because Docker's default seccomp profile blocks the user
namespaces Chromium's sandbox uses. The container (non-root, see
[Running untrusted content](#running-untrusted-content)) is the boundary instead.
The full service runs with `docker compose` ([The job service](#the-job-service)).

## Concepts

| Term | Meaning |
|---|---|
| **Step** | One action, such as `click("#submit")`. Every step accepts `label`, `timeout` (seconds), `optional` and `retries`. |
| **Workflow** | A named, ordered list of steps with default variables. |
| **Job** | One or more workflows run in order in **one fresh, isolated browser context**: they share cookies and storage, and nothing is shared with other jobs. |
| **Pod** | One browser process hosting up to `contexts_per_pod` jobs at once. |
| **Runner** | Schedules jobs onto pods with bounded `concurrency` and collects results. |

A failing step stops its workflow: later steps are `skipped` and the job is `failed`.
An `optional` step that fails is recorded as `ignored` and the workflow continues.

## Writing workflows

The four examples below use the demo site in `examples/site`. They are the actual files
in [`examples/`](examples), which the test suite runs, so they are known to work. Override
`base_url` with `--var base_url=...` to point them elsewhere.

### Python-like script (`.nauto`)

Python syntax, interpreted by nauto (never executed by Python) to produce steps.
Positional arguments follow each action's signature (`nauto actions <name>`), and keyword
arguments set any field. The full guide is [docs/SCRIPTING.md](docs/SCRIPTING.md).

<!-- example: examples/signup.nauto -->
```python
"""Fill in and submit the demo sign-up form (nauto script / Python-like DSL)."""
workflow(
    "signup",
    env="DEMO",
    variables={"base_url": "http://127.0.0.1:8000", "name": "Ada Lovelace", "country": "Japan"},
)

goto("${base_url}/form.html")

# Text input: fill() replaces the value at once, type() sends real key events.
fill("#name", "${name}")
type("#email", "ada@example.com", delay=0.01)
fill("#password", "${name}-secret")
select("#country", text="${country}")
check("#agree")

# Keyboard: a chord, then a held modifier observed by the page.
press("#bio", "Shift+KeyH")
type("#bio", "ello from nauto")
key_down("Shift")
assert_text("#shift", "yes")
key_up("Shift")

click("#submit")
wait_for("#result", "visible", timeout=5)
assert_text("#result", "Welcome, ${name}! (${country})", exact=True)
assert_value("#bio", "Hello from nauto")
extract("#result", "greeting")
log("${greeting}")

# Loops are unrolled at compile time.
for field in ["#name", "#email"]:
    clear(field)
    assert_value(field, "")
```

The language supports:

| Construct | Example |
|---|---|
| Action calls (aliases included) | `right_click("#menu")`, `press("Enter")`, `press("#q", "Tab")` |
| Step options | `click("#x", optional=True, retries=2, timeout=5, label="buy")` |
| Header (optional) | `workflow("name", env="QA", description="...", variables={...})` |
| Several workflows per file | `with workflow("login"):` blocks, also generated in loops |
| Variables and data | numbers, strings, lists, tuples, dicts; `x += 1`; `a, *rest = items` |
| Control flow | `if`/`elif`/`else`, `for`, `while`, `break`, `continue`, `assert` |
| Functions | `def login(user, password="${password}", *, remember=False):` with `return` |
| Expressions | f-strings with format specs, comprehensions, slicing, `in`, `x if c else y` |
| Built-ins and methods | `len`, `range`, `enumerate`, `zip`, `sorted`, `min`, `max`, ...; `str.split()`, `list.append()`, `dict.get()`, ... |
| Logging | `log("text", level="warning")`, `warn(...)`, `print(a, b, sep=", ")` |

The script runs before any browser starts, so actions return nothing: use `${name}`
templates for values that only exist at run time, and waits, `optional=True` and
`retries` for page-dependent behaviour. Imports, classes, `try`/`except`, lambdas and
attribute access (other than string, list and dict methods) are rejected with a line, a
column and a hint. Inside an f-string, write runtime placeholders with doubled braces:
`f"{prefix}-${{user}}"`.

### JSON

The canonical form of the IR (what `nauto compile` prints). One workflow object, a list
of them, or `{"workflows": [...]}`.

<!-- example: examples/mouse.json -->
```json
{
  "name": "mouse",
  "env": "DEMO",
  "description": "Left, right and double clicks, hover, press-and-hold, drag and drag-and-drop.",
  "variables": { "base_url": "http://127.0.0.1:8000" },
  "steps": [
    { "action": "goto", "url": "${base_url}/mouse.html" },
    { "action": "click", "selector": "#click-pad" },
    { "action": "click", "selector": "#click-pad", "modifiers": ["Shift"] },
    { "action": "assert_text", "selector": "#modifiers", "text": "shift" },
    { "action": "right_click", "selector": "#right-pad" },
    { "action": "double_click", "selector": "#double-pad" },
    { "action": "hover", "selector": "#hover-pad" },
    { "action": "assert_text", "selector": "#clicks", "text": "2", "exact": true },
    { "action": "assert_text", "selector": "#right-clicks", "text": "1", "exact": true },
    { "action": "assert_text", "selector": "#double-clicks", "text": "1", "exact": true },
    { "action": "assert_text", "selector": "#hovered", "text": "yes" },

    { "action": "mouse_down", "selector": "#press-pad" },
    { "action": "assert_text", "selector": "#button-state", "text": "down" },
    { "action": "mouse_up" },
    { "action": "assert_text", "selector": "#button-state", "text": "up" },

    { "action": "drag", "selector": "#box", "dx": 120, "dy": 60, "label": "drag the box" },
    { "action": "assert_text", "selector": "#box-pos", "text": "140,80", "exact": true },

    { "action": "drag_and_drop", "source": "#card", "target": "#done" },
    { "action": "assert_text", "selector": "#dropped", "text": "Write tests -> done" },
    { "action": "screenshot", "name": "mouse-final" }
  ]
}
```

### XML

One element per step, named after the action; attributes are fields, and element text
fills the action's main text field (`log`, `type`, `fill`, `assert_text`, ...). Wrap
several `<workflow>` elements in `<workflows>`. DTDs and entities are rejected.

<!-- example: examples/waits.xml -->
```xml
<?xml version="1.0" encoding="utf-8"?>
<!-- Explicit and condition-based waits: element states, network idle and URL changes. -->
<workflow name="waits" env="DEMO">
  <variables>
    <var name="base_url">http://127.0.0.1:8000</var>
  </variables>

  <goto url="${base_url}/waits.html" wait_until="domcontentloaded"/>
  <wait_for selector="#late" state="visible" timeout="5"/>
  <wait_for selector="#spinner" state="detached"/>

  <click selector="#load"/>
  <wait_for_load_state state="networkidle"/>
  <assert_text selector="#data">loaded</assert_text>
  <assert_count selector="li.item" count="3"/>
  <extract selector="li.item" into="items" all="true" separator=", "/>
  <log>items: ${items}</log>

  <click selector="#go"/>
  <wait_for_url url="*?step=2"/>
  <assert_url url="${base_url}/waits.html?step=2"/>

  <refresh/>
  <assert_title>Waiting games</assert_title>
  <sleep seconds="0.2"/>
</workflow>
```

### CSV

One step per row. `target` and `value` fill the action's first two positional parameters,
`options` takes `key=value;key=value`, and any field name can also be a column. Other
conventions:
- `var` rows declare default variables.
- A `workflow` column puts several workflows in one file.
- Rows starting with `#` are comments.
- `.tsv` files use tabs.

<!-- example: examples/events.csv -->
```csv
action,target,value,options
# Browser events, focus, scrolling, navigation history and snapshots, one step per row.
var,base_url,http://127.0.0.1:8000
goto,${base_url}/index.html
click,#to-events
assert_url,*events.html
dispatch,#widget,nauto:ping,"init={""detail"": ""42""}"
assert_text,#custom,ping 42
focus,#field
assert_text,#focused,yes
fill,#field,changed
dispatch,#field,change
assert_text,#changed,yes
scroll,#footer
assert_visible,#footer
back
assert_title,nauto demo
forward
snapshot,events-page
click,#does-not-exist,,timeout=0.5;optional=true
log,events done
```

### Variables and templates

`${name}` in a templated field (URLs, selectors, text, values, messages, keys, artifact
names) is replaced just before the step runs. Values come from, lowest priority first:
- the workflow's `variables`;
- job variables (`--var`, data rows, `Job(variables=...)`) and secrets;
- values set earlier in the same job (`extract`, `set`, `log` with `into`);
- the run's own variables.

`$$` writes a literal `$`. An undefined variable fails the step and lists the defined
names. Substitution is a single pass, so values are never expanded twice.

### Selectors

Selectors are [Playwright selectors](https://playwright.dev/python/docs/locators): CSS
by default (`#id`, `.class > a`), or an explicit engine such as `xpath=//a`,
`text=Sign in` or `role=button[name="Save"]`. Bare XPath starting with `//`, `/`, `(` or
`..` is detected automatically. Actions act on the first element that matches.

## Parallel and data-driven runs

Every workflow file passed to `nauto run` becomes a job, and jobs run in parallel
(`-j/--concurrency`, default 4). With `--data`, each row of a CSV, TSV or JSON file
becomes a job whose variables are the row's values:

<!-- example: examples/users.csv -->
```csv
name,country
Ada Lovelace,Japan
Alan Turing,United Kingdom
Grace Hopper,Canada
Edsger Dijkstra,Japan
Barbara Liskov,Canada
Donald Knuth,United Kingdom
```

```bash
nauto run examples/signup.nauto --data examples/users.csv -j 6
# 6 passed, 0 failed, 0 skipped in 3.57s (concurrency 6, 2 pod(s))
```

With several workflow files, `--chain` runs them in order in one shared browser session
per row (for example a login followed by the workflows that need it). Without it, each
(row, workflow) pair is a separate job. Jobs never share cookies or storage with each
other.

Throughput depends on the workload: network-bound jobs scale well, while CPU-heavy pages
are limited by the machine's ability to run browser renderers. Measured numbers and the
reasoning are in [docs/DESIGN.md](docs/DESIGN.md#scaling).

## Using nauto as a library

Synchronous one-liner (starts and always closes the browsers):

```python
import nauto

workflows = nauto.load("examples/signup.nauto")            # any format; or nauto.loads(text, format="json")
report = nauto.run(workflows, config=nauto.RunnerConfig(concurrency=4))
print(report.passed, report.failed)
for job in report.jobs:
    print(job.name, job.status, job.outputs)
```

Asynchronous use, data-driven jobs and streaming results ([`examples/library_usage.py`](examples/library_usage.py)
is a complete, runnable version):

```python
import asyncio
import nauto
from nauto.ir import AssertText, Check, Click, Fill, Goto, SelectOption

signup = nauto.Workflow(
    name="signup-from-code",
    steps=(
        Goto(url="${base_url}/form.html"),
        Fill(selector="#name", value="${name}"),
        SelectOption(selector="#country", text="${country}"),
        Check(selector="#agree"),
        Click(selector="#submit"),
        AssertText(selector="#result", text="Welcome, ${name}!"),
    ),
)

async def main() -> None:
    rows = nauto.load_rows("examples/users.csv")
    jobs = nauto.Job.matrix([signup], rows, variables={"base_url": "http://127.0.0.1:8000"})
    config = nauto.RunnerConfig(concurrency=3, contexts_per_pod=3)
    async with nauto.Runner(config) as runner:          # browsers are closed on exit
        async for result in runner.stream(jobs):        # completion order
            print(result.status.value, result.name, f"{result.duration_ms:.0f} ms")

asyncio.run(main())
```

Other things you will want:

```python
import os
from pathlib import Path

import nauto
from nauto import Job, NetworkPolicy, ParseError, RunnerConfig

source_text = 'goto("${base_url}/form.html")\nfill("#password", "${password}")'
try:
    workflows = nauto.loads(source_text, format="dsl", source="user-upload.nauto")
except ParseError as error:          # file, line/column or document path, and a hint
    raise SystemExit(str(error))

job = Job.of(
    *workflows,
    variables={"base_url": "http://127.0.0.1:8000"},
    secrets={"password": os.environ.get("PW", "s3cret")},   # redacted from all output
)
config = RunnerConfig(
    concurrency=8,
    artifacts_dir=Path("artifacts"),                     # snapshots/screenshots on disk
    network=NetworkPolicy(allow_hosts=("127.0.0.1",)),   # or block_private_networks=True
)
report = nauto.run([job], config=config, fail_fast=True)
print(report.model_dump_json(indent=2))                  # JSON-serialisable results
```

Follow a run as it happens with `on_event` (`nauto.run` or `nauto.Runner`). Handlers may
be plain functions or coroutines; a failing handler is logged and never affects the run:

```python
from pathlib import Path

import nauto


def show(event: nauto.RunEvent) -> None:
    if event.kind == "step_finished":
        print(event.job, event.data["step"], event.data["action"], event.data["status"])
    elif event.kind == "log":
        print(event.job, event.data["level"], event.data["message"])
    elif event.kind == "frame" and event.frame:
        Path(f"live-{event.job}.jpg").write_bytes(event.frame)  # newest screenshot


config = nauto.RunnerConfig(live_view_interval=1.0)  # live view: off by default
report = nauto.run(nauto.load("examples/signup.nauto"), config=config, on_event=show)
```

Event kinds: `job_started`, `workflow_started`, `step_started`, `step_finished`, `log`,
`artifact`, `job_finished` and `frame` (a JPEG of the page every `live_view_interval`
seconds, plus one when the job ends). Their fields are listed in `nauto.events`, and
`event.to_dict()` gives a JSON-serialisable form with secrets already redacted.

`RunnerConfig.from_env()` reads the same `NAUTO_*` variables as the CLI. The engine
talks to browsers through small protocols (`nauto.engine.Backend`, `Session`,
`PageDriver`), so tests can substitute fakes and other drivers can be added.

## Using nauto as a framework (CLI)

```text
nauto run FILE...        run workflows in parallel and report results
nauto validate FILE...   parse and validate without running anything
nauto compile FILE       print the compiled workflows as canonical JSON
nauto actions [NAME]     list actions, or describe one (fields, defaults, positions)
nauto serve              HTTP API + web UI        (needs nauto[server])
nauto worker             queue worker             (needs nauto[server])
```

Common `nauto run` options:

| Option | Meaning |
|---|---|
| `-f/--format {dsl,json,xml,csv,tsv}` | Force the input format (default: by extension) |
| `--var NAME=VALUE` | Set a variable (repeatable) |
| `--secret NAME` | Read variable `NAME` from the environment and redact it from all output |
| `--data FILE` | One job per row of a CSV/TSV/JSON data file |
| `--chain` | Run all given workflows in one shared session per row |
| `-j/--concurrency N`, `--pods N`, `--contexts-per-pod N` | Parallelism |
| `--retries N` | Re-run a job after a browser crash or launch failure |
| `--timeout S`, `--navigation-timeout S`, `--job-timeout S` | Timeouts in seconds |
| `--browser`, `--channel chrome`, `--headed`, `--no-sandbox` | Browser selection |
| `--allow-host P`, `--deny-host P`, `--block-private-networks`, `--block-resources image,font` | Network policy and speed |
| `--artifacts DIR`, `--report FILE.json`, `--junit FILE.xml`, `-q` | Output (`--junit` integrates with CI systems) |
| `--fail-fast` | Stop starting jobs after the first failure |
| `--log-level`, `--log-format json` | Structured logs on stderr |

Exit codes: `0` all jobs passed, `1` a job failed, `2` invalid input or configuration,
`130` interrupted. Settings come from defaults, then `NAUTO_*` environment variables,
then flags.

```bash
nauto validate flows/*.nauto                 # CI gate for workflow files
nauto compile legacy/journal.json > v2.json  # convert any format (incl. v1) to JSON
nauto run flows/ -j 8 --report out.json --junit junit.xml --log-format json
```

## Action reference

Positional parameters apply to the script language and to CSV's `target`/`value` columns;
a trailing `?` marks an optional leading parameter (`press("Enter")` or
`press("#q", "Enter")`). Every action also accepts `label`, `timeout`, `optional` and
`retries`. Run `nauto actions NAME` for types, defaults and which fields accept `${...}`.

| Action | Positional | Other fields | Purpose |
|---|---|---|---|
| `goto` | `url` | `wait_until` | Navigate to a URL (subject to the network policy). |
| `reload` | - | `wait_until` | Reload (refresh) the current page. |
| `back` | - | `wait_until` | Go back one entry in the session history. |
| `forward` | - | `wait_until` | Go forward one entry in the session history. |
| `click` | `selector` | `x`, `y`, `button`, `modifiers`, `click_count` | Click an element (left, right or middle button) or a page coordinate. |
| `double_click` | `selector` | `x`, `y`, `button`, `modifiers` | Double-click an element or a page coordinate. |
| `hover` | `selector` | `x`, `y`, `modifiers` | Move the mouse over an element. |
| `mouse_move` | `x`, `y` | `steps` | Move the mouse to page (viewport) coordinates. |
| `mouse_down` | `selector` | `button` | Press a mouse button (over an element if given) without releasing it. |
| `mouse_up` | `selector` | `button` | Release a mouse button (over an element if given). |
| `drag` | `selector`, `dx`, `dy` | `steps` | Drag an element by a pixel offset (press, move, release). |
| `drag_and_drop` | `source`, `target` | `steps` | Drag one element onto another (fires HTML5 drag-and-drop events). |
| `scroll` | `selector` | `dx`, `dy` | Scroll an element into view, or scroll the page with the mouse wheel. |
| `type` | `selector?`, `text` | `delay` | Type text key by key (into an element if given, else the focused element). |
| `fill` | `selector`, `value` | - | Replace an input's value in one operation (fires `input`). |
| `clear` | `selector` | - | Clear an input's value. |
| `press` | `selector?`, `key` | - | Press a key or chord such as `Enter` or `Control+A`. |
| `key_down` | `key` | - | Hold a key down (pair with `key_up`). |
| `key_up` | `key` | - | Release a held key. |
| `select` | `selector`, `value` | `text`, `index` | Choose an option of a `<select>` by value, visible text or index. |
| `check` | `selector` | - | Check a checkbox or radio button. |
| `uncheck` | `selector` | - | Uncheck a checkbox. |
| `focus` | `selector` | - | Focus an element. |
| `dispatch` | `selector`, `event` | `init` | Dispatch a DOM event (`change`, `blur`, custom events, ...) on an element. |
| `sleep` | `seconds` | - | Pause for a fixed number of seconds (prefer the condition-based waits). |
| `wait_for` | `selector`, `state` | - | Wait until an element is attached, detached, visible or hidden. |
| `wait_for_url` | `url` | `wait_until` | Wait until the page URL matches a pattern (`*` matches any characters). |
| `wait_for_load_state` | `state` | - | Wait for a load state; `networkidle` waits for 500 ms without network traffic. |
| `assert_visible` | `selector` | - | Assert that an element becomes visible. |
| `assert_hidden` | `selector` | - | Assert that an element is hidden or absent. |
| `assert_text` | `selector`, `text` | `exact` | Assert an element's text (substring by default). |
| `assert_value` | `selector`, `value` | - | Assert an input's current value. |
| `assert_url` | `url` | - | Assert the page URL (`*` matches any characters). |
| `assert_title` | `title` | `exact` | Assert the page title (substring by default). |
| `assert_count` | `selector`, `count` | - | Assert how many elements match a selector. |
| `extract` | `selector`, `into` | `attribute`, `all`, `separator` | Read an element's text (or attribute) into a variable. |
| `log` | `message` | `into` | Append a message to the job's outputs (and optionally store it). |
| `set` | `name`, `value` | - | Set a variable for later steps. |
| `snapshot` | `name` | - | Save the page's HTML as an artifact. |
| `screenshot` | `name` | `selector`, `full_page` | Save a PNG screenshot of the page or one element as an artifact. |

Aliases: `navigate` → `goto`, `refresh` → `reload`, `right_click` and `context_click` →
`click(button="right")`, `pause` → `sleep`, `wait_for_selector` → `wait_for`,
`select_option` → `select`, `print` and `echo` → `log`, `warn` → `log(level="warning")`.

Waits: `sleep` pauses for a fixed time. `wait_for` waits for an element state
(`attached`, `detached`, `visible`, `hidden`). `wait_for_url` waits for a URL pattern.
`wait_for_load_state` waits for `load`, `domcontentloaded` or `networkidle`. Element
actions and `assert_*` steps also wait automatically, up to their timeout.

## Configuration reference

### Runner (library, CLI, workers)

`RunnerConfig(...)` in code, or environment variables (read by the CLI, the workers and
`RunnerConfig.from_env()`):

| Setting | Environment variable | Default | Description |
|---|---|---|---|
| `browser` | `NAUTO_BROWSER` | `chromium` | Browser engine: chromium, firefox or webkit. |
| `channel` | `NAUTO_CHANNEL` | none | Installed Chromium-based browser to use instead of the bundled one: `chrome`, `msedge`. |
| `headless` | `NAUTO_HEADLESS` | `true` | Run without a visible window. |
| `chromium_sandbox` | `NAUTO_CHROMIUM_SANDBOX` | `true` | Keep Chromium's OS-level renderer sandbox on. Only disable inside an isolated container. |
| `scrub_browser_env` | `NAUTO_SCRUB_BROWSER_ENV` | `true` | Launch browsers with a minimal environment so secrets in env vars do not reach them. |
| `concurrency` | `NAUTO_CONCURRENCY` | `4` | Jobs running at the same time. |
| `contexts_per_pod` | `NAUTO_CONTEXTS_PER_POD` | `4` | Isolated browser contexts (jobs) one browser process hosts concurrently. |
| `pods` | `NAUTO_PODS` | derived | Browser processes to use; default `ceil(concurrency / contexts_per_pod)`. |
| `recycle_after` | `NAUTO_RECYCLE_AFTER` | `50` | Restart a browser after it has served this many jobs (bounds memory growth). |
| `step_timeout` | `NAUTO_STEP_TIMEOUT` | `10` | Default timeout for element actions, waits and assertions (seconds). |
| `navigation_timeout` | `NAUTO_NAVIGATION_TIMEOUT` | `30` | Default timeout for navigations and load-state waits (seconds). |
| `job_timeout` | `NAUTO_JOB_TIMEOUT` | `600` | Hard limit for one job (all of its workflows); `none` disables it. |
| `job_retries` | `NAUTO_JOB_RETRIES` | `1` | Times to re-run a job after an infrastructure failure (crash or launch failure). |
| `viewport` | `NAUTO_VIEWPORT` | `1280x720` | Viewport width and height in CSS pixels. |
| `locale` | `NAUTO_LOCALE` | none | Browser locale, e.g. `en-GB`. |
| `timezone_id` | `NAUTO_TIMEZONE_ID` | none | IANA time zone, e.g. `Europe/London`. |
| `user_agent` | `NAUTO_USER_AGENT` | none | Override the user agent string. |
| `ignore_https_errors` | `NAUTO_IGNORE_HTTPS_ERRORS` | `false` | Accept invalid TLS certificates (test environments only). |
| `block_resources` | `NAUTO_BLOCK_RESOURCES` | none | Resource types to skip loading for speed: image, media, font, stylesheet. |
| `artifacts_dir` | `NAUTO_ARTIFACTS_DIR` | none | Where snapshots and screenshots are written; none keeps them in memory (the CLI defaults to `./nauto-artifacts`). |
| `screenshot_on_failure` | `NAUTO_SCREENSHOT_ON_FAILURE` | `true` | Capture a screenshot when a step fails. |
| `live_view_interval` | `NAUTO_LIVE_VIEW_INTERVAL` | none | Seconds between live-view frames (JPEG screenshots sent as `frame` run events); none disables live view. |
| `live_view_quality` | `NAUTO_LIVE_VIEW_QUALITY` | `50` | JPEG quality of live-view frames (10–95). |

Network policy (`RunnerConfig(network=NetworkPolicy(...))`):

| Setting | Environment variable | Default | Description |
|---|---|---|---|
| `allowed_schemes` | `NAUTO_NETWORK__ALLOWED_SCHEMES` | `http,https` | URL schemes pages may open; `file:`, `chrome:`, `javascript:` and others never are. |
| `allow_hosts` | `NAUTO_NETWORK__ALLOW_HOSTS` | none | If non-empty, only these host patterns are reachable (`*.example.com`). |
| `deny_hosts` | `NAUTO_NETWORK__DENY_HOSTS` | none | Host patterns that are always blocked. |
| `block_private_networks` | `NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS` | `false` (`true` for the service) | Refuse hosts that resolve to non-public IP addresses (SSRF protection). |

Logging: `NAUTO_LOG_LEVEL` (`warning`) and `NAUTO_LOG_FORMAT` (`text` or `json`). JSON
logs carry `job`, `workflow`, `step`, `action`, `status` and `duration_ms` fields.

### Service (`nauto serve`, `nauto worker`)

| Setting | Environment variable | Default | Description |
|---|---|---|---|
| `redis_url` | `NAUTO_REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis connection URL (may contain a password). |
| `queue` | `NAUTO_QUEUE` | `nauto` | Redis queue name shared by the API and workers. |
| `catalog_dir` | `NAUTO_CATALOG_DIR` | bundled | Workflow catalog directory; defaults to the bundled catalog. |
| `scripts_dir` | `NAUTO_SCRIPTS_DIR` | none | Writable directory for scripts created in the web UI; unset makes the service read-only (no script editing, no unsaved-script runs). |
| `ui_dir` | `NAUTO_UI_DIR` | none | Built web UI (`client/dist`) to serve at `/`; omit to serve the API only. |
| `internal_envs` | `NAUTO_INTERNAL_ENVS` | `DELTA` | Catalog envs used by the service itself and hidden from `/api/keys`. |
| `trusted_hosts` | `NAUTO_TRUSTED_HOSTS` | `localhost,127.0.0.1,::1` | Accepted `Host` header values (DNS-rebinding protection). |
| `allowed_recipient_domains` | `NAUTO_ALLOWED_RECIPIENT_DOMAINS` | none | If set, reports may only be emailed to these domains. |
| `max_rows` | `NAUTO_MAX_ROWS` | `500` | Most rows one request may contain. |
| `max_request_bytes` | `NAUTO_MAX_REQUEST_BYTES` | `1048576` | Largest accepted request body. |
| `task_timeout` | `NAUTO_TASK_TIMEOUT` | `3600` | Seconds a queued task may run before the worker stops it. |
| `result_ttl` | `NAUTO_RESULT_TTL` | `86400` | Seconds task results (and their logs) are kept in Redis. |
| `frame_ttl` | `NAUTO_FRAME_TTL` | `3600` | Seconds the latest live-view frame of each job is kept in Redis. |
| `smtp.host` | `NAUTO_SMTP_HOST` | none | SMTP server; unset disables email. |
| `smtp.port` | `NAUTO_SMTP_PORT` | `587` | SMTP port. |
| `smtp.username` / `smtp.password` | `NAUTO_SMTP_USERNAME` / `NAUTO_SMTP_PASSWORD` | none | Login, if the server requires authentication. |
| `smtp.starttls` / `smtp.ssl` | `NAUTO_SMTP_STARTTLS` / `NAUTO_SMTP_SSL` | `true` / `false` | STARTTLS, or implicit TLS (port 465). |
| `smtp.sender` | `NAUTO_SMTP_SENDER` | `nauto@localhost` | From address of report emails. |
| `smtp.timeout` | `NAUTO_SMTP_TIMEOUT` | `30` | Seconds to wait for the SMTP server. |

Workers also read every runner setting above.

## The job service

The service puts nauto behind a web UI and an HTTP API; Redis-backed workers do the
browsing. The web UI has three pages, reached from its sidebar:

- **Run**: nauto 1's table of user IDs, order IDs and catalog workflows. Queue it, and
  optionally receive an emailed CSV/HTML report. Each user's rows run as one isolated
  session (a `SWAP USER` login followed by their workflows), and users run in parallel.
- **Scripts**: write, validate and save scripts in any format (Python-like by default, see
  [docs/SCRIPTING.md](docs/SCRIPTING.md)), with line numbers, problems reported as you
  type, and an action reference. Run a script once, or once per data row in parallel,
  with variables, saved or not. Catalog scripts are read-only; **Duplicate** one to edit it.
- **Tasks**: every task with its status (`queued`, `running`, `passed`, `failed` or
  `error`) and progress, and which worker is running what. Open a task to see:
  - its jobs and their current step;
  - the **live view**: the selected job's browser, refreshed every second;
  - the **log**: step results, the script's `log()` messages, and worker messages,
    filterable by job and level;
  - the results, downloadable as CSV.

When a task finishes, the UI says so, with a link to the task (and, if you allow it, a
desktop notification). The browser tab's title counts running tasks. The sidebar shows how
many workers are online, and switches between light, dark and system colour modes.

```mermaid
flowchart LR
    UI["Web UI / API client"] -->|"POST /api/run, /api/job"| API["nauto serve<br/>(Flask + waitress)"]
    API -->|"JSON task"| R[("Redis: queue<br/>+ task store")]
    R --> W1["nauto worker"] & W2["nauto worker"]
    W1 & W2 -->|"Runner + pods"| B["browsers"]
    W1 & W2 -->|"progress, logs,<br/>live frames"| R
    API -->|"GET /api/tasks/..."| R
    W1 & W2 -->|"report (optional)"| M["SMTP"]
```

**Run it with Docker Compose:**

```bash
cp .env.example .env        # set NAUTO_REDIS_PASSWORD; optionally SMTP settings
docker compose up -d --build
docker compose up -d --scale worker=4      # more parallel capacity
```

The UI is at <http://127.0.0.1:5000>; the port is published on loopback only.

The stack runs:
- **Redis**, password-protected, on an internal network the host cannot reach;
- **the API**, which also serves the UI, with a health check. It stores scripts saved in
  the UI in the `scripts` volume;
- **workers**: non-root, read-only filesystem, no capabilities, `init` as PID 1, with the
  `scripts` volume mounted read-only.

Pages opened by workers cannot reach private networks unless you set
`NAUTO_BLOCK_PRIVATE_NETWORKS=false` in `.env` (for example, to test an internal staging
site). For a relay without TLS, set `NAUTO_SMTP_STARTTLS=false`. Logs are JSON at
`NAUTO_LOG_LEVEL` (default `info`).

This setup was verified end to end with Docker Desktop 29.10:
- **tasks:** submitted from the UI and the API, queued in Redis and run by two workers in
  parallel, with reports delivered to an SMTP sink;
- **scripts:** created, checked, saved and run from the UI, once and once per data row;
- **monitoring:** live frames refreshed every second during runs, logs by job and level,
  failures shown with their errors and final screenshot, and completion notifications;
- **dead workers:** a worker container killed mid-task was reported as `error` after 60
  seconds;
- **network policy:** attempts to reach Redis, the cloud metadata address and `file://`
  were refused, while public HTTPS went through the egress proxy;
- **teardown:** `docker compose down` completes cleanly.

**Run it locally:**

```bash
pip install ".[server]"                         # from a clone
redis-server &                                  # or any Redis 6+
(cd client && npm ci && npm run build)          # optional web UI
export NAUTO_SCRIPTS_DIR=./scripts              # optional: allow scripts from the UI
NAUTO_UI_DIR=client/dist nauto serve            # http://127.0.0.1:5000
nauto worker                                    # one or more, anywhere that reaches Redis
```

**Task status.** A task is `passed` when every workflow it ran passed and `failed` when
at least one failed (the log and results say which, and why). It is `error` when it could
not finish:
- its script or catalog entry was invalid;
- it exceeded `NAUTO_TASK_TIMEOUT`;
- its worker died. A running task's worker sends a heartbeat every 5 seconds, so a killed
  container or crashed host is reported after 60 seconds of silence.

Records, job states and logs (the newest 5,000 events per task) are kept for
`NAUTO_RESULT_TTL` (24 hours).

**Live view.** Workers capture a JPEG of each running job's page every
`NAUTO_LIVE_VIEW_INTERVAL` seconds (1 by default for the service; `none` turns it off).
Only the newest frame of each job is kept, for `NAUTO_FRAME_TTL` (1 hour). Frames are
typically 20 to 60 kB. Capturing never changes the page: no styles are injected and no
animations are skipped. Frames show whatever the page shows, so treat them like
screenshots.

**API:**

| Endpoint | Description |
|---|---|
| `POST /api/run` | Run a catalog workflow, `{"workflow": {"env": "...", "name": "..."}}`, or a script, `{"script": {"source": "...", "format": "dsl", "name": "..."}}` (needs `NAUTO_SCRIPTS_DIR`). Optional: `variables` (an object or `name=value` lines), `rows` (one parallel job per row) and `receipt`. Returns `202` with `{"data": {"task_id": "..."}}` |
| `POST /api/job` | Body `{"receipt": "ops@example.com", "data": [{"usrId", "env", "name", "lut"}]}`; `receipt` is optional. Returns `202` with `{"data": {"job_id": "..."}}` |
| `POST /api/scan` | Rows with `orderId` are looked up; rows without need `usrId` and `name` |
| `GET /api/tasks` | Newest tasks first (`?limit=`, up to 200): `id`, `kind`, `title`, `status`, `created`, `started`, `finished`, `jobs_total`, `jobs_done`, `jobs_passed`, `jobs_failed`, `error` |
| `GET /api/tasks/<id>` | One task, with `jobs` (status, current step, progress, error) and, once done, `result` rows |
| `GET /api/tasks/<id>/events` | Step results and log lines after `?after=<cursor>`, with the `next` cursor |
| `GET /api/tasks/<id>/frames/<job id>` | A job's latest live-view screenshot (`image/jpeg`); `404` if none |
| `GET /api/workers` | Running workers: `name`, `hostname`, `pid`, `state` and, while busy, `task_id` |
| `GET /api/scripts` | Catalog and library scripts with their workflows (and problems, for broken library scripts) |
| `GET /api/scripts/<id>` | One script, with its `source` |
| `POST /api/scripts/validate` | `{"source", "format", "name"}`: the workflows it defines, or `400` with `message`, `line` and `column` |
| `PUT /api/scripts/<id>` | Create (`201`) or replace (`200`) a library script: `{"source", "format"}` |
| `DELETE /api/scripts/<id>` | Delete a library script |
| `GET /api/actions` | Actions, aliases, built-in functions and methods (the editor's reference) |
| `GET /api/keys` | Catalog workflows users may request: `[{"env": "TEST", "name": "TEST LUT"}, ...]` |
| `GET /api/config` | What this service allows: `editable`, `email`, `formats`, `max_rows` |
| `GET /api/job/<id>` | RQ's view of a task: `{"job_status": ..., "job_result": {...}}` (kept for nauto 1 clients) |
| `GET /api/health` | `200 {"status": "ok"}`, or `503` when Redis is unreachable |

`lut` ("Dictionary" in the UI) adds variables: a JSON object or text such as
`url=https://example.com; ref=42`. Errors are `{"status": "error", "message": "..."}`
with status 400 (validation), 403 (script editing disabled), 404, 409 (workflow name
already taken), 413 (too large), 415 (not JSON) or 503 (queue unavailable).

```bash
curl -s -X POST http://127.0.0.1:5000/api/run -H 'Content-Type: application/json' \
  -d '{"workflow": {"env": "TEST", "name": "TEST LUT"}, "rows": [{"usrId": "ann"}, {"usrId": "bob"}]}'
curl -s http://127.0.0.1:5000/api/tasks/<task id>           # status, jobs, results
curl -s -X POST http://127.0.0.1:5000/api/job -H 'Content-Type: application/json' \
  -d '{"data": [{"usrId": "ann", "env": "TEST", "name": "TEST LUT", "lut": ""}]}'
```

**Scripts and the catalog.** Workflows come from two places:
- **The operator catalog**, `NAUTO_CATALOG_DIR` (the bundled catalog by default). It is
  read-only, in any format, and each workflow needs an `env`.
- **The script library**, `NAUTO_SCRIPTS_DIR`: scripts saved from the UI, one file each.
  Workflows without an `env` get `CUSTOM`, and the service's internal envs are reserved.
  Workflow names must be unique across both places. A library script that is broken or
  reuses a name is listed in the UI with its problem and left out of the catalog.

Without `NAUTO_SCRIPTS_DIR` the service is read-only: nothing can be edited, and only
catalog workflows can be run.

Changes are picked up without a restart: workers read the catalog for every task,
and the API reloads it within seconds of a file changing. It keeps the previous catalog
if a changed file is invalid, and logs the error. Mount your own directory, for example
`./catalog:/catalog:ro` with `NAUTO_CATALOG_DIR=/catalog`. The bundled catalog in
`src/nauto/server/catalog` contains nauto 1's workflows, converted by the v1 importer. They target public third-party sites (Google, YouTube,
Bing) with v1's selectors and may need updating for those sites today. The `DELTA` env
holds the service's internal workflows (`SWAP USER`, `FIND ORDER`, `GET ORDER BY ID`,
`GET SNAP`).

## Security

- **Workflow documents never execute code.** The script language is interpreted from its
  syntax tree with an allow-list; nothing reaches `eval`, `exec` or `compile`. XML is
  parsed with DTDs, entities and external references forbidden. JSON rejects duplicate
  keys and `NaN`. Every format has size, depth, step and loop limits; scripts also have
  operation, recursion and value-size limits ([details](docs/SCRIPTING.md#15-security)).
- **Network policy.** `file:`, `chrome:` and `javascript:` URLs are never opened. With
  host filtering or private-network blocking on, every browser connection passes a local
  egress proxy. It checks each redirect hop, connects only to an address it has validated,
  and keeps WebRTC and QUIC from bypassing it.
- **Isolation.** A fresh incognito-like context per job, downloads off, no permissions,
  Chromium sandbox on by default, and browser processes started without your environment
  variables.
- **Secrets** (`--secret`, `Job(secrets=...)`) are redacted from outputs, errors and
  logs, and excluded from reports.
- **Service hardening.** JSON-only API, size limits, `Host` allow-list, no CORS, CSP and
  other security headers, JSON (not pickle) queue serialisation, escaped HTML email,
  formula-safe CSV reports, an optional recipient allow-list, a production WSGI server.
  **The service has no user accounts.** Keep it on loopback or behind an authenticating
  reverse proxy, and set `NAUTO_ALLOWED_RECIPIENT_DOMAINS`.
- **Scripts from the UI.** Anyone who can reach the API can create and run scripts:
  that is the feature. Scripts cannot run code on the server, but they drive browsers from
  your network. Keep the network policy on, and set `NAUTO_SCRIPTS_DIR` only where the
  service's users may run their own automation (unset, the service is read-only). Script
  ids are restricted to `[a-z0-9_-]`, files are written atomically, and workers mount the
  library read-only.
- **Live view frames** are screenshots of the pages being automated, kept in Redis for
  `NAUTO_FRAME_TTL`. Like failure screenshots, they show whatever the page shows,
  including text typed into visible fields. Turn them off with
  `NAUTO_LIVE_VIEW_INTERVAL=none` if pages show data viewers should not see.

The full threat model is in [docs/DESIGN.md](docs/DESIGN.md#6-security-model).

### Running untrusted content

The provided `compose.yaml` hardens the worker containers:
- non-root user, read-only filesystem, no capabilities;
- private networks blocked for pages;
- Redis on an internal network.

It disables Chromium's own sandbox, because Docker's default seccomp profile blocks the
user namespaces that sandbox needs. If workers browse hostile sites, keep both layers with
the included [`compose.sandbox.yaml`](compose.sandbox.yaml). It needs Playwright's seccomp
profile (Docker's default plus the namespace syscalls), pinned here to a known version:

```bash
mkdir -p docker
curl -fsSL -o docker/seccomp_profile.json \
  https://raw.githubusercontent.com/microsoft/playwright/ae935a43d9e376e4759548f6b3c6905c7b282333/utils/docker/seccomp_profile.json
sha256sum docker/seccomp_profile.json
# cc3e61cabda6bbc1e53e54d27ba4d55a9d3be829b6dd1a596f4a7b31b1cc7849
docker compose -f compose.yaml -f compose.sandbox.yaml up -d
```

The override also keeps `SYS_CHROOT` in the workers' capability *bounding* set, which
Chromium uses inside the user namespace it creates for renderers. The worker itself still
runs as a non-root user with `no-new-privileges`, so it holds no effective capabilities.

This setup was verified on Docker Desktop 29.10:
- renderers ran in nested PID namespaces with an extra seccomp-bpf filter;
- queued jobs passed, including with the egress proxy active;
- dropping `SYS_CHROOT`, or omitting the profile, makes Chromium fail to launch.

Hosts that restrict unprivileged user namespaces (for example Ubuntu 23.10+ with
AppArmor) may need host configuration too.

Also restrict egress at the network layer (firewall or Kubernetes `NetworkPolicy`), because
in-process controls cannot contain a fully compromised browser.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `could not launch chromium: Executable doesn't exist` | `playwright install chromium`, or use `--channel chrome` / `msedge` |
| Launch fails on Linux with a sandbox / namespace error | Ubuntu 23.10+ restricts unprivileged user namespaces: `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`, or install Chrome's AppArmor profile. Inside an isolated container, `--no-sandbox` / `NAUTO_CHROMIUM_SANDBOX=false`. |
| Browsers crash in Docker | Give them shared memory: `--shm-size=1g` (compose sets it) |
| `net::ERR_CONNECTION_REFUSED` with many parallel jobs against `python -m http.server` | Its listen backlog is 5 connections. Use a real web server, or lower `-j` |
| `undefined variable 'x' (defined: ...)` | Pass `--var x=...`, add it to the workflow's `variables`, or set it with `extract`/`set` first |
| A step fails with `Timeout ... exceeded` | The element never became actionable: check the selector with `--headed`, raise `timeout=`, add a `wait_for`, or mark the step `optional=True` |
| `host '...' is a private or local network address (blocked)` / `resolves to a private or local network address` | Expected when `block_private_networks` is on (the service default; `NAUTO_BLOCK_PRIVATE_NETWORKS=false` in `.env` turns it off for compose) |
| `host '...' could not be resolved (private-network blocking fails closed)` | DNS inside the container did not answer for that name, so the host is refused rather than guessed. Check the resolver: some host DNS filters drop names, which `docker run --dns 1.1.1.1 ...` or a fixed `dns:` entry in compose works around |
| Service answers 400 for every request | The `Host` header is not trusted: set `NAUTO_TRUSTED_HOSTS` to the name you use |
| A task stays `queued` | No worker is running for that queue: the Tasks page warns about this. Start `nauto worker` (same `NAUTO_REDIS_URL` and `NAUTO_QUEUE`) |
| A task ends in `error: the worker stopped responding` | The worker process died mid-task (out of memory, container killed): check the worker's logs, `mem_limit` and `shm_size` |
| The Scripts page is read-only | Set `NAUTO_SCRIPTS_DIR` to a directory writable by the API (and readable by workers) |
| `nauto worker` on Windows | Runs RQ's in-process worker with timer-based timeouts (no `fork`); prefer Linux or Docker for production |
| Typed text is lower-case although `Shift` is held | `type()` sends characters, not key presses; use `press("Shift+KeyA")` or type the capital letter |
| Failure screenshots and snapshots | In `./nauto-artifacts/<job id>/` for the CLI (`--artifacts DIR`), or `JobResult.artifacts` in code |

## Development

```bash
uv sync --all-extras                       # Python 3.11+ environment with dev tools
uv run playwright install chromium         # or set NAUTO_TEST_CHANNEL=chrome
uv run ruff format && uv run ruff check    # format + lint
uv run mypy                                # strict type checking (src and tests)
uv run pytest                              # unit, server and integration tests
uv run pytest tests/unit                   # fast tests, no browser needed

cd client && npm ci && npm test && npm run build    # web UI
```

Integration tests start a local copy of `examples/site` and drive a real browser
(`NAUTO_TEST_BROWSER`, `NAUTO_TEST_CHANNEL`). They are skipped when no browser can be
launched, unless `NAUTO_REQUIRE_BROWSER=1` (set in CI). The architecture and design
decisions are described in [docs/DESIGN.md](docs/DESIGN.md).

## Migrating from nauto 1

- **Workflows:** v1 journal files (`{"name", "env", "commands": [...]}`) load unchanged
  and convert to v2 steps; `nauto compile old.json` prints the v2 JSON. Inline element
  look-ups (`${//xpath}`) become explicit `extract` steps. `MOVE_BY_OFFSET`, `${@}`,
  `${@#}` and a few `WAIT` conditions have no equivalent and fail with a hint.
- **Code:** `project.server.tasks.ina` (`Job`, `Task`, `Command`, `Driver`) is replaced by
  `nauto.Workflow`, the step classes in `nauto.ir`, `nauto.Job` and `nauto.Runner`.
- **Running:** `python -m project.server` / `manage.py run_worker` become `nauto serve` /
  `nauto worker`; `nauto.sh` and the geckodriver download become `playwright install`.
- **Behaviour changes:**
  - Undefined variables fail the step instead of printing `N/F`.
  - Failed steps fail the job instead of being silently skipped.
  - Each user runs in an isolated session, and users run in parallel.
  - Reports gain `status` and `error` columns.

## Credits

Created by Edward Y. Liu. Built on [Playwright](https://playwright.dev),
[pydantic](https://docs.pydantic.dev), [defusedxml](https://github.com/tiran/defusedxml),
[Flask](https://flask.palletsprojects.com), [RQ](https://python-rq.org) and
[MUI](https://mui.com).
