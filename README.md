<p align="center"><img src="assets/brand/nauto-mark.svg" alt="" width="96"></p>

# nauto

**Browser automation and cross-browser testing in plain Python, from one script on your
laptop to many browsers on a cluster, and for AI agents.** Write a function, mark it with
`@nauto.task`, and it receives a browser page to drive: go to pages, click, fill in
forms, read tables, wait for things, check results, take screenshots. The same API runs
pytest tests in Chrome, Edge, Firefox, Safari/WebKit and Opera, and an MCP server lets
agents drive browsers and turn what they did into scripts and tests. Run a script three
ways:

- **with Python**: `python script.py` opens a browser window and you watch it work;
- **with the CLI**: `nauto run script.py --data rows.csv -j 8` runs it once per data row,
  eight browsers at a time, with live logs and JSON/JUnit reports;
- **on a nauto cluster**: `nauto submit script.py` (or the web UI) hands it to workers
  that run it at scale, in as many browsers as you ask for, with live screenshots, logs
  and results in the browser.

```python
"""Summarise a web page: its title, main heading and links."""

import nauto


@nauto.task
def summary(page: nauto.Page, url: str = "https://example.com") -> dict[str, object]:
    page.goto(url)
    nauto.log(f"opened {page.title()!r}")
    return {"title": page.title(), "heading": page.text("h1"), "links": page.links()}


if __name__ == "__main__":
    nauto.main()  # python summary.py --var url=https://example.org
```

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Installation](#installation)
- [Writing scripts](#writing-scripts) (the full guide: [docs/SCRIPTING.md](docs/SCRIPTING.md))
- [Browser tests with pytest](#browser-tests-with-pytest)
- [AI agents (MCP and skills)](#ai-agents-mcp-and-skills)
- [Running scripts](#running-scripts): [locally](#on-your-machine) ·
  [on the cluster](#on-the-cluster) · [from your code](#from-your-own-code)
- [JSON, XML and CSV workflows](#json-xml-and-csv-workflows)
- [The command line](#the-command-line)
- [Configuration reference](#configuration-reference)
- [The cluster](#the-cluster)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Migrating](#migrating) (the full guide: [docs/MIGRATING.md](docs/MIGRATING.md))

The documentation site, with the full Python API reference, is at
[edwardyliu.github.io/nauto](https://edwardyliu.github.io/nauto/).

## Features

- **Plain Python.** Scripts are ordinary Python files: variables, loops, functions,
  imports, `try`/`except`, any library you have installed. Actions return values, so a
  script can read the page and decide what to do next.
- **A complete browser API.** Navigation, clicks (left, right, double, with modifiers),
  typing, forms in one call (`fill_form`), selects, uploads and downloads, keyboard and
  mouse, drag and drop, scrolling (including infinite lists), frames, tabs and popups,
  dialogs, waits, auto-retrying checks, structured extraction (`extract`, `table`,
  `links`), JavaScript, network blocking, mocking and capture, HTTP requests with the
  session's cookies, cookies and saved sessions, screenshots, PDFs and traces. Every
  action waits for its element to be ready, which keeps scripts free of sleeps.
- **One script, local or at scale.** The file you debug on your laptop with a visible
  browser is the file the cluster runs headless, once per data row and browser, across
  workers.
  Typed task inputs come from the command line, CSV/JSON rows or the web UI.
- **Built for parallelism.** Runs execute concurrently in isolated browser contexts
  hosted by a pool of browser processes ("pods") that launch lazily, are recycled to bound
  memory and are replaced after crashes, with runs retried automatically.
- **Observable.** Every action is recorded as a step. Logs (`nauto.log`, `print`,
  `logging`) stream live; the cluster shows each running browser as a live
  screenshot; failures come with the failing action, the script's traceback and a
  screenshot; `--trace` records a Playwright trace you can replay.
- **Secure by default.** Secrets are masked everywhere. A network policy, enforced by an
  egress proxy, can block private networks and restrict hosts, including on redirects.
  The cluster runs scripts in a separate process with a minimal environment, never
  runs a script just to inspect it, and requires an access token.
- **Every browser.** Chrome, Edge, Firefox, Safari/WebKit and Chromium-based browsers
  such as Opera, through Playwright or WebDriver BiDi, behind one driver port; a pytest
  plugin runs each test in every browser you name.
- **Made for agents.** An MCP server, page snapshots with element refs, recording and
  export to scripts and tests, structured errors with codes and hints, and agent skills
  whose references are generated from the code.
- **Declarative workflows too.** JSON, XML and CSV workflows still
  compile to the same validated steps and run on the same engine.

## Quick start

```bash
git clone https://github.com/edwardyliu/nauto.git && cd nauto
pip install .                     # or: uv sync
playwright install chromium       # browser binaries (or use your Chrome: --channel chrome)

# serve the demo site that the examples use (keep it running)
python -m http.server 8000 --directory examples/site

# in another terminal: a browser window opens and signs Ada up
python examples/signup.py

# one run per row of a CSV file, three browsers at a time, hidden
nauto run examples/signup.py --data examples/users.csv -j 3 --headless
```

```text
nauto: signup (6 runs, chromium)
  [signup[2]] Welcome, Alan Turing! (United Kingdom)
  [signup[3]] Welcome, Grace Hopper! (Canada)
  [signup[1]] Welcome, Ada Lovelace! (Japan)
  [signup[4]] Welcome, Edsger Dijkstra! (Japan)
  [signup[5]] Welcome, Barbara Liskov! (Canada)
  [signup[6]] Welcome, Donald Knuth! (United Kingdom)
PASS  signup[1]    2.75s  -> "Welcome, Ada Lovelace! (Japan)"
PASS  signup[2]    2.60s  -> "Welcome, Alan Turing! (United Kingdom)"
PASS  signup[3]    2.59s  -> "Welcome, Grace Hopper! (Canada)"
PASS  signup[4]    1.52s  -> "Welcome, Edsger Dijkstra! (Japan)"
PASS  signup[5]    1.50s  -> "Welcome, Barbara Liskov! (Canada)"
PASS  signup[6]    1.42s  -> "Welcome, Donald Knuth! (United Kingdom)"
6 passed, 0 failed, 0 skipped in 4.89s (concurrency 3, 1 pod(s), headless)
```

Start your own script with `nauto new my_script.py`. With `uv sync`, prefix commands with
`uv run` (or activate `.venv`).

## Installation

| Requirement | Version |
|---|---|
| Python | 3.12 to 3.15 |
| A browser | Playwright's Chromium/Firefox/WebKit builds, or an installed Chrome/Edge |
| Node.js (web UI only) | 22.12 or later |
| Redis (cluster only) | 6.2 or later |

nauto is not published on PyPI; install it from this repository:

```bash
pip install "nauto @ git+https://github.com/edwardyliu/nauto.git"          # library + CLI
pip install "nauto[cluster] @ git+https://github.com/edwardyliu/nauto.git" # + cluster
pip install ".[cluster,mcp]"                 # or, from a clone (mcp: the MCP server)
playwright install chromium                  # or firefox / webkit
playwright install --with-deps chromium      # Linux: also installs system libraries
```

Do not `pip install nauto` from PyPI: that name does not belong to this project.

Instead of downloading a browser you can drive an installed one: `--channel chrome` (or
`msedge`), or `channel="chrome"` in code.

**Docker.** The image bundles the browsers, the CLI, the cluster, the MCP server and the
web UI:

```bash
docker build -t nauto:3 .
docker run --rm -v "$PWD/examples:/work:ro" nauto:3 validate /work/signup.py
# run against the demo site served on the host (python -m http.server 8000 ...)
docker run --rm --init --shm-size=1g --add-host=host.docker.internal:host-gateway \
  -v "$PWD/examples:/work:ro" nauto:3 run /work/signup.py \
  --var base_url=http://host.docker.internal:8000 --artifacts /tmp/artifacts --no-sandbox
```

`--no-sandbox` is needed because Docker's default seccomp profile blocks the user
namespaces Chromium's sandbox uses. The container (non-root, see
[Running untrusted content](#running-untrusted-content)) is the boundary instead.
The cluster runs with `docker compose` ([The cluster](#the-cluster)).

## Writing scripts

A **task** is a function decorated with `@nauto.task`. Its first parameter receives the
**page** (each run gets a fresh, isolated browser session); its other parameters are its
**inputs**, converted from text to their annotated types; what it returns is the run's
**result**. This is the demo script the quick start runs; the test suite runs it too:

<!-- example: examples/signup.py -->
```python
"""Sign people up on the demo site: one nauto script that runs anywhere.

Serve the demo site first:     python -m http.server 8000 --directory examples/site
Run it (a browser opens):      python examples/signup.py --var name="Grace Hopper"
One run per row, 3 at a time:  nauto run examples/signup.py --data examples/users.csv -j 3
On a nauto cluster:            nauto submit examples/signup.py --data examples/users.csv
"""

import nauto


@nauto.task
def signup(
    page: nauto.Page,
    name: str = "Ada Lovelace",
    country: str = "Japan",
    base_url: str = "http://127.0.0.1:8000",
) -> str:
    """Fill in and submit the sign-up form; returns the greeting."""
    page.goto(f"{base_url}/form.html")

    # fill() replaces a value at once; type() sends real key events, one by one.
    page.fill("#name", name)
    page.type("#email", "ada@example.com", delay=0.01)
    page.fill("#password", f"{name}-secret")
    page.select("#country", label=country)
    page.check("#agree")

    # The keyboard: a chord, then a modifier held down while the page watches.
    page.press("#bio", "Shift+KeyH")
    page.type("#bio", "ello from nauto")
    page.key_down("Shift")
    page.assert_text("#shift", "yes")
    page.key_up("Shift")

    page.click("#submit")
    page.wait_for("#result", timeout=5)
    page.assert_text("#result", f"Welcome, {name}! ({country})", exact=True)
    page.assert_value("#bio", "Hello from nauto")

    greeting = page.text("#result")
    nauto.log(greeting)

    # It is plain Python: loops, conditions and functions work as usual.
    for field in ["#name", "#email"]:
        page.clear(field)
        page.assert_value(field, "")
    return greeting


if __name__ == "__main__":
    nauto.main()
```

Most page methods take a selector (CSS by default, or `text=...`, `role=...`, `xpath=...`)
and act on the element it matches once it is ready. Selectors are strict: an action fails
with code `AMBIGUOUS_LOCATOR` when its selector matches several elements, unless you pick
one (`page.find(".item").first`). A taste of the rest:

```python
import nauto


@nauto.task
def tour(page: nauto.Page, query: str = "tea") -> dict[str, object]:
    page.goto("https://shop.example.com/")
    if page.exists("#cookies", timeout=2):  # optional things: wait briefly, then decide
        page.click("#cookies .accept")
    page.fill_form({"#q": query, "#in-stock": True}, submit="#search")
    page.wait_for_url("*/results*")
    page.capture_responses("*/api/prices*")  # the JSON the page fetches itself
    page.click("text=Show prices")
    prices = page.wait_for_response("*/api/prices*").json()
    items = page.extract(
        {"products": nauto.each(".product", {"name": "h2", "url": "a::attr(href)"})}
    )
    page.screenshot("results", full_page=True)
    nauto.log(f"{len(items['products'])} products for {query!r}")
    return {"prices": prices, **items}
```

The guide, [docs/SCRIPTING.md](docs/SCRIPTING.md), covers inputs and type conversion,
finding elements, every action, reading and extracting data, waits, checks and errors,
tabs, dialogs, frames, files, the network, sessions, artifacts, logging, secrets,
debugging and the full API reference.

## Browser tests with pytest

nauto ships a pytest plugin (it loads by itself). Ask for the `page` fixture and each test
runs in every browser you name, each time in a fresh, isolated session:

```python
from nauto import Page, expect


def test_sign_up(page: Page) -> None:
    page.goto("/form.html")  # relative to --base-url
    page.fill_form({"#name": "Ada", "#country": "gb", "#agree": True}, submit="#submit")
    expect(page.find("#result")).to_contain_text("Welcome, Ada")
```

```bash
pytest --browser chrome --browser msedge --browser firefox --base-url http://localhost:8000
```

Assertions from `nauto.expect` retry until they hold. Failed tests keep a screenshot (and,
with `--nauto-trace retain-on-failure`, a trace) under `./nauto-artifacts`, named in the
failure report and in JUnit properties. See [docs/TESTING.md](docs/TESTING.md) for the
fixtures, options and marks; `examples/tests/` is a complete example.

## AI agents (MCP and skills)

`nauto mcp` (with `pip install "nauto[mcp]"`) lets AI agents drive browsers through the
Model Context Protocol: open sessions, read pages as snapshots whose elements carry refs,
act on them, check results with `expect`, and export what they did as a nauto script, a
pytest test or a JSON workflow. See [docs/MCP.md](docs/MCP.md).

Agent skills teach coding agents to use nauto: writing scripts (`nauto`), cross-browser
tests (`nauto-testing`), driving browsers through MCP (`nauto-browser-agent`), running
the cluster (`nauto-cluster`) and changing nauto itself (`nauto-contributing`).

```bash
nauto skills install            # copies them to ./.claude/skills (--user: ~/.claude/skills)
nauto docs api                  # references generated from the installed code: api,
                                # actions, errors, settings, cli, browsers, tools
```

The repository is also a Claude Code plugin bundling the skills and the MCP server
(`.claude-plugin/`), and [`llms.txt`](llms.txt) indexes the documentation.
[AGENTS.md](AGENTS.md) is for agents working on this repository.

## Running scripts

### On your machine

```bash
python examples/signup.py --var name="Grace Hopper"         # scripts ending in nauto.main()
nauto run examples/signup.py --var name="Grace Hopper"      # any script
nauto run examples/scrape.py --headless --report out.json   # hidden browser, JSON report
nauto run examples/signup.py --data examples/users.csv -j 6 --junit junit.xml
nauto run examples/signup.py --headed --slow-mo 250         # watch it, slowly
nauto run examples/signup.py --trace retain-on-failure      # replay failures: playwright show-trace
nauto validate examples/signup.py examples/scrape.py        # syntax and tasks, without running them
```

Local runs show the browser, except in CI (`CI` is set) and on Linux without a display;
`--headed`/`--headless` or `NAUTO_HEADLESS` decide explicitly. Logs print as they happen,
then one line per run with its result or failure. With `--data`, each row of a CSV, TSV
or JSON file is one run and its values are the task's inputs (merged over `--var`):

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

Throughput depends on the workload: network-bound runs scale well, while CPU-heavy pages
are limited by the machine's ability to run browser renderers. Measured numbers and the
reasoning are in [docs/DESIGN.md](docs/DESIGN.md#scaling).

### On the cluster

The [cluster](#the-cluster) runs the same files on its workers:

```bash
export NAUTO_API_TOKEN=...                                  # the gateway's access token
nauto submit examples/scrape.py --server https://nauto.example.com --var base_url=https://shop.example.com
nauto submit examples/signup.py --data examples/users.csv --browser chromium --browser firefox
nauto submit examples/signup.py --data examples/users.csv --detach   # print the run id and return
```

`nauto submit` checks the script locally (without running it), sends it, follows the
run's log and prints each job's result. In the web UI, the **Scripts** page does the
same: write or paste a script, see its tasks and inputs as you type, run it once or once
per data row, and watch every browser live on the **Runs** page.

### From your own code

```python
import nauto

sign_up = nauto.load_script("examples/signup.py").task()

greeting = nauto.run(sign_up, {"name": "Ada Lovelace"}, headless=True).value
report = nauto.run(sign_up, nauto.load_rows("examples/users.csv"), parallel=3, headless=True)
print(report.passed, report.failed, report.values)

with nauto.browser(headless=True) as browser:  # a session without a task
    browser.page.goto("http://127.0.0.1:8000/index.html")
    print(browser.page.title())
```

`nauto.run()` and `nauto.browser()` take any [runner setting](#runner) by keyword
(`slow_mo=200`, `trace="on"`). Async code uses `nauto.async_browser()` or the
`nauto.Runner` with `nauto.Job.task_matrix(...)`; tasks may be `async def` and then receive
an `AsyncPage`. [`examples/library_usage.py`](examples/library_usage.py) is a runnable
example mixing tasks and workflows on one runner. `on_event=` receives live
`nauto.RunEvent` objects (`job_started`, `workflow_started`, `step_started`,
`step_finished`, `log`, `artifact`, `job_finished`, and `frame` with a JPEG of the page
every `live_view_interval` seconds); `event.to_dict()` is JSON-serialisable, with secrets
masked.

## JSON, XML and CSV workflows

Declarative workflows describe a fixed list of steps without code, which suits generated
or user-supplied automation. All formats compile to the same validated steps (`nauto
compile` prints them as JSON) and run on the same engine as scripts. The examples below
are the actual files in [`examples/`](examples), run by the test suite.

### JSON

The canonical form: one workflow object, a list of them, or `{"workflows": [...]}`.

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
names. Substitution is a single pass, so values are never expanded twice. Every file
passed to `nauto run` becomes a job; with `--data`, each row becomes a job, and `--chain`
runs several workflows in order in one shared session per row.

### Action reference

Positional parameters apply to CSV's `target`/`value` columns; a trailing `?` marks an
optional leading parameter. Every action also accepts `label`, `timeout`, `optional` and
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

## The command line

```text
nauto run FILE...        run a Python script's task, or JSON/XML/CSV workflows
nauto validate FILE...   check scripts (statically) and workflows without running them
nauto new FILE.py        start a script from a template
nauto submit FILE.py     run a script on a nauto cluster and follow it
nauto compile FILE       print a workflow file as canonical JSON
nauto actions [NAME]     list workflow actions, or describe one
nauto mcp                browser sessions as tools for AI agents (needs nauto[mcp])
nauto serve              the cluster gateway: API + web UI   (needs nauto[cluster])
nauto worker             a cluster worker                    (needs nauto[cluster])
nauto docs [NAME]        print a reference generated from the code (api, errors, tools ...)
nauto skills list|install|path   the agent skills; install copies them to .claude/skills
```

`nauto run` options (a script that calls `nauto.main()` takes the same options):

| Option | Meaning |
|---|---|
| `--task NAME` | The task to run, when a script defines several |
| `--var NAME=VALUE` | A task input or workflow variable (repeatable) |
| `--secret NAME` | Read secret `NAME` from the environment and mask it in all output |
| `--data FILE` | One run per row of a CSV/TSV/JSON data file |
| `--chain` | Workflows: run all given workflows in one shared session per row |
| `-j/--concurrency/--parallel N`, `--pods N`, `--contexts-per-pod N` | Parallelism |
| `--retries N` | Re-run a job after a browser crash or launch failure |
| `--timeout S`, `--navigation-timeout S`, `--job-timeout S` | Timeouts in seconds |
| `--browser NAME`, `--channel chrome`, `--headed`, `--headless`, `--slow-mo MS`, `--no-sandbox` | The browser: `chromium`, `chrome`, `msedge`, `firefox`, `webkit`, `firefox@webdriver` (the installed Firefox), `safari` ([docs/BROWSERS.md](docs/BROWSERS.md)); repeat `--browser` to run everything in each browser (results and JUnit say which) |
| `--proxy URL`, `--storage-state FILE` | A proxy for browser traffic; start runs from a saved session |
| `--allow-host P`, `--deny-host P`, `--block-private-networks`, `--block-resources image,font` | Network policy and speed |
| `--artifacts DIR`, `--trace {off,on,retain-on-failure}` | Screenshots, downloads and traces (default `./nauto-artifacts`) |
| `--report FILE.json`, `--junit FILE.xml`, `-q`, `-v` | Reports (`--junit` integrates with CI systems) and verbosity |
| `--fail-fast` | Stop starting jobs after the first failure |
| `-f/--format {json,xml,csv,tsv}` | Force a workflow's format (default: by extension) |
| `--log-level`, `--log-format json` | Structured logs on stderr |

Exit codes: `0` all jobs passed, `1` a job failed, `2` invalid input or configuration,
`130` interrupted. Settings come from defaults, then `NAUTO_*` environment variables,
then flags. `nauto submit FILE.py` takes `--server URL` (default `$NAUTO_SERVER` or
`http://127.0.0.1:5000`), `--task`, `--var`, `--data` and `--detach`, and reads the access
token from `NAUTO_API_TOKEN`.

## Configuration reference

### Runner

`RunnerConfig(...)` in code (or keyword arguments to `nauto.run()` and `nauto.browser()`),
or environment variables, read by the CLI, the workers and `RunnerConfig.from_env()`:

| Setting | Environment variable | Default | Description |
|---|---|---|---|
| `browser` | `NAUTO_BROWSER` | `chromium` | Browser engine: chromium, firefox or webkit. |
| `channel` | `NAUTO_CHANNEL` | none | Installed Chromium-based browser to use instead of the bundled one: `chrome`, `msedge`. |
| `driver` | `NAUTO_DRIVER` | `playwright` | How browsers are driven: `playwright`, or `webdriver` (WebDriver BiDi: the installed Firefox; Chrome, Edge and Safari through their WebDriver servers). See [docs/BROWSERS.md](docs/BROWSERS.md). |
| `headless` | `NAUTO_HEADLESS` | `true` (local runs: visible when possible) | Run without a visible window. |
| `chromium_sandbox` | `NAUTO_CHROMIUM_SANDBOX` | `true` | Keep Chromium's OS-level renderer sandbox on. Only disable inside an isolated container. |
| `scrub_browser_env` | `NAUTO_SCRUB_BROWSER_ENV` | `true` | Launch browsers with a minimal environment so secrets in env vars do not reach them. |
| `slow_mo` | `NAUTO_SLOW_MO` | `0` | Milliseconds to pause before each browser operation, to watch a run. |
| `proxy` | `NAUTO_PROXY` | none | Proxy for browser traffic: `http://host:port`, `socks5://host:port`, credentials allowed. Not with host filtering or private-network blocking. |
| `concurrency` | `NAUTO_CONCURRENCY` | `4` | Jobs running at the same time. |
| `contexts_per_pod` | `NAUTO_CONTEXTS_PER_POD` | `4` | Isolated browser contexts (jobs) one browser process hosts concurrently. |
| `pods` | `NAUTO_PODS` | derived | Browser processes to use; default `ceil(concurrency / contexts_per_pod)`. |
| `recycle_after` | `NAUTO_RECYCLE_AFTER` | `50` | Restart a browser after it has served this many jobs (bounds memory growth). |
| `step_timeout` | `NAUTO_STEP_TIMEOUT` | `10` | Default timeout for element actions, waits and checks (seconds). |
| `navigation_timeout` | `NAUTO_NAVIGATION_TIMEOUT` | `30` | Default timeout for navigations and load-state waits (seconds). |
| `job_timeout` | `NAUTO_JOB_TIMEOUT` | `600` | Hard limit for one job; a task's own `timeout` overrides it; `none` disables it. |
| `job_retries` | `NAUTO_JOB_RETRIES` | `1` | Times to re-run a job after an infrastructure failure (crash or launch failure). |
| `viewport` | `NAUTO_VIEWPORT` | `1280x720` | Viewport width and height in CSS pixels. |
| `locale` | `NAUTO_LOCALE` | none | Browser locale, e.g. `en-GB`. |
| `timezone_id` | `NAUTO_TIMEZONE_ID` | none | IANA time zone, e.g. `Europe/London`. |
| `user_agent` | `NAUTO_USER_AGENT` | none | Override the user agent string. |
| `ignore_https_errors` | `NAUTO_IGNORE_HTTPS_ERRORS` | `false` | Accept invalid TLS certificates (test environments only). |
| `block_resources` | `NAUTO_BLOCK_RESOURCES` | none | Resource types to skip loading for speed: image, media, font, stylesheet. |
| `base_url` | `NAUTO_BASE_URL` | none | Resolve relative URLs given to `goto` and `fetch` (`/login`) against this (`http://localhost:8000`). |
| `strict_selectors` | `NAUTO_STRICT_SELECTORS` | `true` | Python scripts: fail when a selector given to an action matches several elements, instead of using the first (workflows always use the first match). |
| `storage_state` | `NAUTO_STORAGE_STATE` | none | Start every context with cookies and local storage saved by `Browser.save_state()`. |
| `artifacts_dir` | `NAUTO_ARTIFACTS_DIR` | none (local runs: `./nauto-artifacts`) | Where screenshots, downloads, snapshots and traces are written; none keeps them in memory. |
| `screenshot_on_failure` | `NAUTO_SCREENSHOT_ON_FAILURE` | `true` | Capture a screenshot when a step or task fails. |
| `trace` | `NAUTO_TRACE` | `off` | Record a Playwright trace per job (`on`, or `retain-on-failure`) as a `trace` artifact. |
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

### Cluster

`nauto serve` and `nauto worker` read these, as well as `NAUTO_REDIS_URL`, `NAUTO_QUEUE`,
`NAUTO_SESSION_TTL`, `NAUTO_TRUSTED_HOSTS`, `NAUTO_UI_DIR`, `NAUTO_ARTIFACTS_DIR`,
`NAUTO_MAX_ROWS`, `NAUTO_MAX_REQUEST_BYTES`, `NAUTO_RESULT_TTL`, `NAUTO_LEASE_SECONDS`,
`NAUTO_MAX_DELIVERIES`, `NAUTO_DRAIN_SECONDS` and `NAUTO_TASK_TIMEOUT`, all described in
[docs/CLUSTER.md](docs/CLUSTER.md#settings):

| Setting | Environment variable | Default | Description |
|---|---|---|---|
| `api_token` | `NAUTO_API_TOKEN` | none | The gateway's access token (16+ characters). Required to listen beyond loopback. |
| `scripts_dir` | `NAUTO_SCRIPTS_DIR` | none | The script library the web UI edits; unset makes the gateway read-only. |
| `labels` | `NAUTO_LABELS` | `NAUTO_BROWSER` | Workers: the browsers served, e.g. `chromium,firefox`. |
| `capacity` | `NAUTO_CAPACITY` | `4` | Workers: jobs and sessions at once. |

Workers also read every runner setting above, and pass `NAUTO_SECRET_*` variables (and
nothing else of their configuration) to the scripts they run, for `nauto.secret()`.

## The cluster

The cluster runs scripts, workflows and remote browser sessions on many machines: a
gateway (`nauto serve`: HTTP API, live event stream, web UI) and any number of workers
(`nauto worker`), sharing a Redis. Each worker serves the browsers you give it
(`NAUTO_LABELS=chromium,firefox`), keeps them warm between jobs, and takes jobs only while
it has free capacity; adding workers adds capacity. Jobs survive workers: a worker that
dies loses no work (others take its jobs over), and a stopping worker drains first.
[docs/CLUSTER.md](docs/CLUSTER.md) describes it in full, with the API.

```bash
cp .env.example .env        # set NAUTO_REDIS_PASSWORD and NAUTO_API_TOKEN (long random values)
docker compose up -d --build
docker compose up -d --scale worker=4      # more parallel capacity
```

Open <http://127.0.0.1:5000> and sign in with the access token (the port is published on
loopback only). Run `examples/library/page_report.py` from the Scripts page, or from a
terminal, here in two browsers at once:

```bash
export NAUTO_API_TOKEN=...   # the value from .env
nauto submit examples/library/page_report.py --var url=https://example.com --browser chromium --browser firefox
```

The web UI has two pages:

- **Scripts**: write, check and run Python scripts and JSON, XML or CSV workflows, with
  problems and the tasks found shown as you type, and a reference of every page method.
  Run a task once or once per data row, in one or more browsers.
- **Runs**: every run with its status and progress, and the workers online. Open one to
  see its jobs, the **live view** of the selected job's browser (frames are only captured
  while you watch), the **log** (step results, `nauto.log()`, `print()` and `logging`),
  and the results, downloadable as CSV. Cancel a run from there.

The stack runs Redis (password-protected, on an internal network), the gateway (which
needs the access token and stores scripts saved from the UI in the `scripts` volume) and
workers (non-root, read-only filesystem, no capabilities, scripts mounted read-only,
artifacts in a volume the gateway serves). Python scripts run in a separate script host
process per batch of jobs, with a minimal environment. Pages opened by workers cannot
reach private networks unless you set `NAUTO_BLOCK_PRIVATE_NETWORKS=false` in `.env`.

Without Docker:

```bash
pip install ".[cluster]"                        # from a clone
redis-server &                                  # any Redis 6.2+
(cd client && npm ci && npm run build)          # optional web UI
NAUTO_SCRIPTS_DIR=./scripts NAUTO_UI_DIR=client/dist nauto serve   # http://127.0.0.1:5000
NAUTO_LABELS=chromium nauto worker              # one or more, anywhere that reaches Redis
```

## Security

- **Scripts are code.** A Python script can do anything its process can, so whoever
  can run or save scripts on the cluster can run code on its workers. The gateway
  therefore requires an access token (`NAUTO_API_TOKEN`), refuses to listen beyond
  loopback without one, and signs the web UI in with an HttpOnly, SameSite=Strict
  cookie. Give the token only to people you would let run code on the workers.
- **The gateway never runs scripts.** Listing, checking and validating Python scripts use
  static analysis of the syntax tree only; workers are the only place scripts execute.
- **Script isolation on workers.** Each Python task runs in a separate script host
  process started in Python's isolated mode with a scrubbed environment: no Redis URL
  or API token, only `NAUTO_SECRET_*` values meant for scripts. Only JSON
  crosses the pipe back (never pickle), with sizes, job ids and the report validated. On
  Linux the worker marks itself non-dumpable, so a script cannot read its memory or
  environment through `/proc`. The process (and its browsers) is killed when the jobs
  end, are cancelled or time out. This limits what a buggy or careless script can reach; it is not a
  sandbox for hostile code, which the container boundary below and the access token are
  for.
- **Workflow documents never execute code.** XML is parsed with DTDs, entities and
  external references forbidden; JSON rejects duplicate keys and `NaN`; every format has
  size, depth and step limits.
- **Network policy.** `file:`, `chrome:` and `javascript:` URLs are never opened. With
  host filtering or private-network blocking on (the cluster default), every browser
  connection passes a local egress proxy. It checks each redirect hop, connects only to
  an address it has validated, and keeps WebRTC and QUIC from bypassing it. The policy
  protects you from the pages you visit; a script's own Python code is not restricted by
  it, so also restrict worker egress at the network layer.
- **Isolation between runs.** A fresh incognito-like context per job, no permissions,
  downloads only for Python tasks, Chromium sandbox on by default, and browser processes
  started without your environment variables.
- **Secrets** (`nauto.secret()`, `--secret`, `Job(secrets=...)`) are masked in outputs,
  values, errors, step labels and logs, and excluded from reports.
- **Gateway hardening.** JSON-only API, size limits, `Host` allow-list, no CORS, CSP and
  other security headers, signed expiring sign-in cookies, JSON (not pickle) queue
  entries validated again by workers, artifacts served only from their own folder.
- **Live view frames** are screenshots of the pages being automated, stored in Redis
  (for a minute) only while someone watches the job. Like failure screenshots, they show whatever the page shows,
  including text typed into visible fields. Turn them off with
  `NAUTO_LIVE_VIEW_INTERVAL=none` if pages show data viewers should not see.

The full threat model is in [docs/DESIGN.md](docs/DESIGN.md#6-security-model).

### Running untrusted content

The provided `compose.yaml` hardens the worker containers:
- non-root user, read-only filesystem, no capabilities;
- private networks blocked for pages;
- Redis on an internal network, password-protected.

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
Hosts that restrict unprivileged user namespaces (for example Ubuntu 23.10+ with
AppArmor) may need host configuration too.

Also restrict egress at the network layer (firewall or Kubernetes `NetworkPolicy`):
in-process controls cannot contain a fully compromised browser, and they do not apply to
a script's own network calls.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `could not launch chromium: Executable doesn't exist` | `playwright install chromium`, or use `--channel chrome` / `msedge` |
| Launch fails on Linux with a sandbox / namespace error | Ubuntu 23.10+ restricts unprivileged user namespaces: `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`, or install Chrome's AppArmor profile. Inside an isolated container, `--no-sandbox` / `NAUTO_CHROMIUM_SANDBOX=false`. |
| No browser window appears | You are in CI or on Linux without a display, so nauto runs headless: pass `--headed` (or set `NAUTO_HEADLESS=false`) and make sure a display is available |
| `python script.py` does nothing | The script needs `if __name__ == "__main__": nauto.main()` at the end, or run it with `nauto run script.py` |
| `... defines several tasks (a, b); choose one by name` | Pass `--task a` (or pick the task in the web UI) |
| `buy() needs a value for sku` / `has no input named ...` | Give the input with `--var sku=...` or a data-file column of that name |
| `TimeoutError: click #buy: timed out after 10s` | The element never became actionable: check the selector with `--headed --slow-mo 250`, wait for what comes first, or raise `timeout=`; `--trace retain-on-failure` shows exactly what happened |
| `the synchronous nauto API cannot be used inside async code` | Inside `async def` code use the async API: `async def` tasks get an `AsyncPage`, and `nauto.async_browser()` opens a session |
| Browsers crash in Docker | Give them shared memory: `--shm-size=1g` (compose sets it) |
| `net::ERR_CONNECTION_REFUSED` with many parallel jobs against `python -m http.server` | Its listen backlog is 5 connections. Use a real web server, or lower `-j` |
| `host '...' is a private or local network address (blocked)` | Expected when `block_private_networks` is on (the cluster default; `NAUTO_BLOCK_PRIVATE_NETWORKS=false` in `.env` turns it off for compose) |
| `host '...' could not be resolved (private-network blocking fails closed)` | DNS inside the container did not answer for that name, so the host is refused rather than guessed. Check the resolver: `docker run --dns 1.1.1.1 ...` or a fixed `dns:` entry in compose works around host DNS filters |
| The gateway answers 401 | Sign in with the access token, or send `Authorization: Bearer $NAUTO_API_TOKEN` |
| `refusing to listen on 0.0.0.0 without NAUTO_API_TOKEN` | Set a long random `NAUTO_API_TOKEN` (compose reads it from `.env`), or listen on 127.0.0.1 |
| The gateway answers 400 for every request | The `Host` header is not trusted: set `NAUTO_TRUSTED_HOSTS` to the name you use |
| A run stays `queued` | No worker serves its browser: `GET /api/queues` shows waiting jobs and `GET /api/workers` what each worker serves. Start `nauto worker` with that browser in `NAUTO_LABELS` (same `NAUTO_REDIS_URL` and `NAUTO_QUEUE`) |
| A job fails with `given up after 3 deliveries` | Workers running it kept dying (out of memory, container killed): check the workers' logs, `mem_limit` and `shm_size` |
| A script works locally but `ModuleNotFoundError` on the cluster | The package is not installed in the worker image: add it to the image, or keep the helper module in the script library |
| The Scripts page is read-only | Set `NAUTO_SCRIPTS_DIR` to a directory writable by the gateway (and readable by workers) |
| Failure screenshots, downloads and traces | In `./nauto-artifacts/<job id>/` for local runs (`--artifacts DIR`), or `JobResult.artifacts` in code |

## Development

```bash
uv sync --all-extras                       # Python 3.12+ environment with dev tools
uv run playwright install chromium         # or set NAUTO_TEST_CHANNEL=chrome
uv run ruff format && uv run ruff check    # format + lint
uv run mypy                                # strict type checking (src and tests)
uv run pytest                              # unit, cluster and integration tests
uv run pytest tests/unit                   # fast tests, no browser needed
uv run python -m nauto.api._generate    # after changing nauto/api/aio.py
uv run nauto docs --write                  # refresh generated references (skills/, llms.txt)

cd client && npm ci && npm test && npm run build    # web UI
```

The synchronous API (`nauto/api/sync.py`) and the references under `skills/*/references`
are generated from the code; tests fail while they are stale. [AGENTS.md](AGENTS.md)
lists the repository's rules. Integration tests start a local copy of `examples/site`
and drive a real browser (`NAUTO_TEST_BROWSER`, `NAUTO_TEST_CHANNEL`), headless. They are
skipped when no browser can be launched, unless `NAUTO_REQUIRE_BROWSER=1` (set in CI). The
architecture and design decisions are described in [docs/DESIGN.md](docs/DESIGN.md).

## Migrating

[docs/MIGRATING.md](docs/MIGRATING.md) covers moving to nauto 3 from nauto 2 (module
moves, strict selectors, the job service becoming the cluster, removed features), from
`.nauto` scripts and from nauto 1. In short:

- Scripts keep working; a selector that matches several elements now fails with
  `AMBIGUOUS_LOCATOR` instead of using the first (`NAUTO_STRICT_SELECTORS=false`
  restores the old behaviour).
- `page.playwright_page` is gone; nauto drives browsers through its own driver port.
- The job service is the [cluster](#the-cluster): install the `cluster` extra (`server`
  still works), use `/api/runs` instead of `/api/run`, and keep workflows and scripts in
  the script library (`NAUTO_SCRIPTS_DIR`) instead of the catalog. Orders, emailed
  reports and nauto 1 journal files are no longer supported.

## Credits

Created by Edward Y. Liu. Built on [Playwright](https://playwright.dev),
[pydantic](https://docs.pydantic.dev), [defusedxml](https://github.com/tiran/defusedxml),
[Starlette](https://www.starlette.io), [Redis](https://redis.io) and
[MUI](https://mui.com).
