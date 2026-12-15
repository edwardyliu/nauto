# Writing nauto scripts

A nauto script is an ordinary Python file. You import `nauto`, mark a function with
`@nauto.task`, and the function receives a browser page to drive:

```python
"""Sign one person up on the demo site."""

import nauto


@nauto.task
def sign_up(page: nauto.Page, name: str, country: str = "Japan") -> str:
    """Fill in and submit the sign-up form."""
    page.goto("http://127.0.0.1:8000/form.html")
    page.fill("#name", name)
    page.select("#country", label=country)
    page.check("#agree")
    page.click("#submit")
    page.assert_text("#result", f"Welcome, {name}!")
    return page.text("#result")


if __name__ == "__main__":
    nauto.main()
```

The same file runs three ways, unchanged:

| Where | How |
|---|---|
| With Python | `python signup.py --var name="Ada Lovelace"`: a browser window opens and you watch it work |
| With the CLI | `nauto run signup.py --data people.csv -j 4`: one run per row, four at a time |
| On a nauto cluster | `nauto submit signup.py --data people.csv --browser chromium --browser firefox`, or the web UI's **Scripts** page: workers run it in parallel, with live screenshots, logs and results |

Every example in this guide is checked by the test suite: the code parses, and every
method it uses exists.

## Contents

1. [Tasks](#1-tasks)
2. [Inputs and results](#2-inputs-and-results)
3. [Finding elements](#3-finding-elements)
4. [Acting on the page](#4-acting-on-the-page)
5. [Reading the page](#5-reading-the-page)
6. [Waiting](#6-waiting)
7. [Checks and errors](#7-checks-and-errors)
8. [Tabs, popups, dialogs, frames and files](#8-tabs-popups-dialogs-frames-and-files)
9. [The network](#9-the-network)
10. [The browser session](#10-the-browser-session)
11. [Screenshots and other artifacts](#11-screenshots-and-other-artifacts)
12. [Logging](#12-logging)
13. [Secrets](#13-secrets)
14. [Running scripts on your machine](#14-running-scripts-on-your-machine)
15. [Running scripts on the cluster](#15-running-scripts-on-the-cluster)
16. [Using nauto from your own code](#16-using-nauto-from-your-own-code)
17. [Debugging](#17-debugging)
18. [API reference](#18-api-reference)
19. [Moving from `.nauto` scripts](#19-moving-from-nauto-scripts)

## 1. Tasks

A **task** is a function decorated with `@nauto.task`:

- its **first parameter receives the page**: a fresh, isolated browser session for every
  run, with its own cookies and storage;
- its **other parameters are its inputs**;
- what it **returns is the run's result**.

Calling a task calls the function unchanged, so a task can use other tasks' functions,
and you can unit-test it by passing your own page.

```python
import nauto


def log_in(page: nauto.Page, user: str, password: str) -> None:
    """A plain helper: tasks call it like any function."""
    page.goto("https://shop.example.com/login")
    page.fill("#user", user)
    page.fill("#password", password)
    page.click("button[type=submit]")
    page.wait_for_url("*/account")


@nauto.task(retries=2, timeout=120)
def order_history(page: nauto.Page, user: str) -> list[dict[str, str]]:
    """Download a customer's order history."""
    log_in(page, user, nauto.secret("SHOP_PASSWORD"))
    page.click("text=Orders")
    return page.table("#orders")
```

`@nauto.task` options:

| Option | Meaning |
|---|---|
| `retries=2` | Start a failed run again, in a fresh browser session, up to this many times. |
| `timeout=120` | Seconds one run may take (overrides the runner's `job_timeout`). |
| `name="..."` | A name other than the function's (letters, digits, `_`, `-`, `.`). |

A script may define several tasks; you then pick one with `--task NAME` (or in the web
UI). Tasks must be defined at the top level of the file with the decorator, which is how
the cluster finds them without running the script.

**`async def` tasks** receive an `AsyncPage` with the same methods as coroutines:

```python
import nauto


@nauto.task
async def headline(page: nauto.AsyncPage, url: str = "https://example.com") -> str:
    await page.goto(url)
    return await page.text("h1")
```

**`if __name__ == "__main__": nauto.main()`** gives the script its own command line, so
`python script.py` runs it (with the options of `nauto run`). It does nothing when the
script is loaded by `nauto run` or the cluster.

A script can import modules: installed packages, and modules next to it (on the job
service, other scripts in its library). Code at the top level of the script runs once per
process, so keep it to definitions and cheap setup.

## 2. Inputs and results

Inputs come from Python (`nauto.run(task, {"name": "Ada"})`), the command line (`--var
name=Ada`), a data file (one run per row: `--data people.csv`) or the cluster's run
dialog. Values that arrive as text are converted to the parameter's annotated type:

| Annotation | Accepted text |
|---|---|
| `str` | anything |
| `int`, `float` | `42`, `-1.5` |
| `bool` | `true`/`false`, `yes`/`no`, `on`/`off`, `1`/`0` |
| `list[str]`, `tuple[int, ...]`, `set[str]` | `a, b, c` or a JSON array `["a,b", "c"]` |
| `dict[str, int]` | a JSON object |
| `Literal["fast", "careful"]` | one of the listed values |
| an `Enum` | a member's name or value |
| `Path`, `date`, `datetime`, `time` | a path; ISO formats such as `2026-12-11`, `14:30` |
| `X \| None` | as `X`; empty, `none` or `null` give `None` |

Without an annotation the value stays text. Inputs are checked before any browser starts:
a missing required input, an unknown name or a value of the wrong type stops the run with
a message such as `order_history() needs a value for user`. A task that takes
`**inputs` accepts any input name.

**Results.** What the task returns is converted to JSON-compatible data (dataclasses,
pydantic models, paths and dates included) and becomes the run's `value`: printed by
`nauto run`, shown in the web UI's results table, and available as
`nauto.run(...).value` in code. Secrets are masked in it.

## 3. Finding elements

Most page methods take a **selector**: a string that says which element to act on.
The same selectors work with every browser and driver:

| Selector | Matches |
|---|---|
| `#submit`, `.card > a`, `input[name=q]` | CSS (the default) |
| `text=Sign in` | an element containing that text |
| `role=button[name="Save"]` | by accessibility role and name |
| `xpath=//td[2]`, `//td[2]` | XPath (strings starting with `/`, `(` or `..` are XPath) |
| `.card >> text=Buy` | chaining: search inside the previous match |

Before acting, nauto waits for the element to be attached, visible, stable, enabled and
able to receive events, up to the action's timeout. That is why scripts rarely need
explicit waits.

**Selectors are strict.** An action, or a read of one value (`click`, `fill`, `text`,
`attr`, `assert_text` ...), fails with code `AMBIGUOUS_LOCATOR` when its selector
matches several elements, and the error lists what it matched. Make the selector more
specific, or pick one element: `page.find(".item").first`, `.last`, `.nth(2)` or
`.filter(has_text="Tea")`. Waits and visibility checks (`wait_for`, `exists`,
`is_visible`, `assert_visible`, `assert_hidden`) look at the first match, and `texts`,
`attrs`, `count` and `all` read every match. `strict_selectors=False` (or
`NAUTO_STRICT_SELECTORS=false`) brings back nauto 2's first-match actions; JSON, XML and
CSV workflows always use the first match.

`page.find(selector)` gives an **element** handle and `page.all(selector)` every current
match. Handles are looked up again on every use, so they keep working while the page
changes. They have the same actions without the selector, plus `find`, `all`, `texts`,
`count` and `extract` to search inside them, and `first`, `last`, `nth(i)` and
`filter(has_text=...)` to narrow them down:

```python
import nauto


@nauto.task
def products(page: nauto.Page) -> list[dict[str, object]]:
    page.goto("https://shop.example.com/")
    found = []
    for card in page.all(".product"):
        found.append(
            {
                "name": card.find("h2").text(),
                "price": card.find(".price").text(),
                "url": card.find("a").attr("href"),
                "tags": card.texts(".tag"),
            }
        )
    page.find("#basket").click()
    return found
```

Elements can also be found by what users see: `page.get_by_text("Sign in")`,
`page.get_by_role("button", name="Save")`, `page.get_by_label("Email")`,
`page.get_by_placeholder("Search")` and `page.get_by_test_id("checkout")`.

## 4. Acting on the page

```python
import nauto


@nauto.task
def actions(page: nauto.Page) -> None:
    # navigation
    page.goto("https://example.com/form", wait_until="domcontentloaded")
    page.back()
    page.forward()
    page.reload()

    # the mouse
    page.click("#menu")
    page.click("#menu", button="right", modifiers=["Shift"])
    page.click("#canvas", position=(10, 20))
    page.double_click(".editable")
    page.right_click("#context")
    page.hover("#tooltip-target")
    page.drag_to("#card", "#done")
    page.drag_by("#slider .handle", 120, 0)  # press, move by (dx, dy), release

    # text and forms
    page.fill("#name", "Ada")  # replaces the value at once
    page.type("#search", "playwright", delay=0.05)  # key by key, like a person
    page.press("#search", "Enter")
    page.clear("#name")
    page.select("#country", "gb")  # by value; also label="United Kingdom" or index=2
    page.check("#agree")
    page.uncheck("#newsletter")
    page.set_checked("#terms", True)
    page.upload("#avatar", "me.png")
    page.focus("#email")
    page.blur("#email")
    page.fill_form({"#name": "Ada", "#country": "gb", "#agree": True}, submit="#go")

    # the keyboard, wherever the focus is
    page.press_key("Escape")
    page.type_text("hello")
    page.key_down("Shift")
    page.key_up("Shift")

    # the mouse by coordinates, and scrolling
    page.mouse_move(100, 200, steps=5)
    page.mouse_down()
    page.mouse_up()
    page.mouse_click(300, 40)
    page.scroll_by(0, 800)
    page.scroll_into_view("#footer")
    page.scroll_to_bottom(max_scrolls=10)  # infinite-scroll lists
    page.set_viewport(390, 844)

    # DOM events
    page.dispatch("#field", "change")
    page.dispatch("#widget", "app:refresh", {"reason": "test"})  # a CustomEvent with detail
```

`fill()` and `type()` never log the text they enter. Every action accepts `timeout=`
(seconds).

## 5. Reading the page

```python
import nauto


@nauto.task
def read(page: nauto.Page) -> dict[str, object]:
    page.goto("https://shop.example.com/")
    return {
        "title": page.title(),
        "url": page.url,
        "heading": page.text("h1"),  # waits for the element to exist
        "prices": page.texts(".price"),  # every match, no waiting
        "first_link": page.attr("a", "href"),
        "skus": page.attrs(".product", "data-sku"),
        "query": page.value("input[name=q]"),
        "cards": page.count(".product"),
        "has_banner": page.exists("#banner"),
        "banner_visible": page.is_visible("#banner"),
        "can_order": page.is_enabled("#order"),
        "opted_in": page.is_checked("#newsletter"),
        "markup": page.html("#basket"),
        "links": page.links("nav a"),  # [{"text": ..., "url": absolute URL}]
        "stock": page.table("#stock"),  # [{"Item": ..., "Price": ...}]
        "cells": page.table_rows("#stock"),  # [["Item", "Price"], ...]
        "page_html": page.content(),
        "width": page.evaluate("window.innerWidth"),
    }
```

**`extract()`** reads structured data in one call. Each value of the schema is a selector
(the first match's text, or `None`), a selector in a list (every match), `nauto.each(...)`
(one dict per match, its selectors relative to the match) or a nested dict. End a
selector with `::attr(name)` for an attribute or `::html` for inner HTML:

```python
import nauto


@nauto.task
def catalogue(page: nauto.Page) -> dict[str, object]:
    page.goto("https://shop.example.com/")
    return page.extract(
        {
            "title": "h1",
            "tags": [".tag"],
            "seller": {"name": ".seller .name", "rating": ".seller .stars::attr(data-score)"},
            "products": nauto.each(
                ".product",
                {"name": "h2", "price": ".price", "url": "a::attr(href)", "badges": [".badge"]},
            ),
        }
    )
```

`extract()`, `texts()`, `attrs()`, `count()`, `links()` and `exists()` read the page as it
is, without waiting: wait for late content first (section 6).

## 6. Waiting

Actions and `assert_*` checks wait by themselves. When something must happen first:

```python
import nauto


@nauto.task
def waits(page: nauto.Page) -> None:
    page.goto("https://example.com/dashboard")
    page.wait_for(".spinner", "detached")  # visible (default), hidden, attached, detached
    page.wait_for_text("Ready")
    page.click("#next")
    page.wait_for_url("*/step-2")  # * matches anything; or re.compile(...)
    page.wait_for_load("networkidle")
    page.wait_until(lambda: page.count(".row") >= 10, timeout=20, message="ten rows")
    if page.exists("#cookie-banner", timeout=2):  # wait up to 2 s, without failing
        page.click("#cookie-banner .accept")
    page.wait(0.5)  # a fixed pause: a last resort
```

Timeouts are in seconds. The defaults are 10 s for actions and checks (`step_timeout`) and
30 s for navigations (`navigation_timeout`); see `nauto run --timeout`.

## 7. Checks and errors

`assert_*` methods retry until they pass or their timeout runs out, which makes them
reliable on pages that change:

```python
import re

import nauto


@nauto.task
def checks(page: nauto.Page) -> None:
    page.goto("https://example.com/")
    page.assert_title("Example Domain")
    page.assert_url("https://example.com/*")
    page.assert_visible("h1")
    page.assert_hidden("#error")
    page.assert_text("h1", "Example")  # contains
    page.assert_text("h1", "Example Domain", exact=True)
    page.assert_text("p", re.compile(r"illustrative"))
    page.assert_value("#q", "")
    page.assert_checked("#remember", False)
    page.assert_count("a", 1)
    assert page.count("p") >= 1  # plain asserts work too (without retrying)
```

When something goes wrong, nauto raises its own exceptions with a short message naming
the action and selector:

| Exception | When |
|---|---|
| `nauto.TimeoutError` | an action or wait did not finish in time (also a built-in `TimeoutError`) |
| `nauto.ActionError` | any other browser failure: navigation error, detached element, closed page |
| `nauto.CheckError` | an `assert_*` check still failed at its timeout (also an `AssertionError`) |
| `nauto.PolicyViolationError` | a URL blocked by the network policy |

An exception that escapes the task fails the run: the result records the error (for
example `TimeoutError: click #buy: timed out after 10s (shop.py:14)`), the script's part
of the traceback and a failure screenshot. Catch exceptions to handle optional parts:

```python
import nauto


@nauto.task
def resilient(page: nauto.Page) -> str:
    page.goto("https://example.com/")
    try:
        page.click("#newsletter-close", timeout=2)
    except nauto.TimeoutError:
        nauto.log("no newsletter popup today")
    return page.title()
```

When a run is stopped (its timeout, Ctrl+C, or `--fail-fast`), the task's next browser
call raises `nauto.TaskCancelledError`. It derives from `BaseException`, so
`except Exception` does not swallow it.

## 8. Tabs, popups, dialogs, frames and files

```python
from pathlib import Path

import nauto


@nauto.task
def everything_else(page: nauto.Page) -> dict[str, object]:
    page.goto("https://shop.example.com/")

    # a page opened by the site (target=_blank, window.open)
    page.click("#help")
    help_page = page.browser.next_page()
    title = help_page.title()
    help_page.close()

    # a tab of your own, in the same session
    other = page.browser.new_page()
    other.goto("https://shop.example.com/basket")
    other.bring_to_front()

    # alert / confirm / prompt dialogs are dismissed unless you say otherwise
    page.on_dialog("accept", text="SAVE10")
    page.click("#coupon")

    # inside an <iframe>
    checkout = page.frame("#checkout")
    checkout.fill("#card", "4242 4242 4242 4242")
    checkout.click("#pay")

    # files
    page.upload("#attachments", [Path("a.pdf"), Path("b.pdf")])
    report = page.download("#export")  # clicks, waits for the download, saves it
    return {"help": title, "dialogs": page.dialogs, "report": report.name}
```

## 9. The network

```python
import nauto


@nauto.task
def network(page: nauto.Page) -> dict[str, object]:
    page.block("image", "font", "media")  # skip what a scraper does not need
    page.block_urls("*google-analytics*", "*/ads/*")
    page.set_headers({"Accept-Language": "en-GB"})
    page.mock("*/api/flags", json={"new_checkout": True})  # canned responses

    # the JSON the page itself fetches
    page.capture_responses("*/api/search*")
    page.goto("https://shop.example.com/search?q=tea")
    results = page.wait_for_response("*/api/search*").json()
    every = page.responses("*/api/*")

    # your own requests, with the session's cookies
    profile = page.fetch("https://shop.example.com/api/profile")
    sent = page.fetch("https://shop.example.com/api/notes", method="POST", json={"text": "hi"})
    return {
        "results": results,
        "captured": len(every),
        "name": profile.json()["name"],
        "status": sent.status,
        "ok": sent.ok,
        "body": sent.text(),
    }
```

Every URL a page or `fetch()` opens must pass the run's **network policy**: `http` and
`https` only by default, plus host allow and deny lists and private-network blocking when
configured (the cluster blocks private networks unless its operator allows them).
The policy protects you from the pages you visit; it does not restrict what your own
Python code does.

## 10. The browser session

`page.browser` is the run's session: one isolated context holding its pages.

```python
import nauto


@nauto.task
def session(page: nauto.Page) -> list[dict[str, object]]:
    browser = page.browser
    browser.add_init_script("window.automated = true")  # runs before every page's scripts
    browser.grant_permissions(["geolocation"])
    browser.set_geolocation(51.5072, -0.1276)
    browser.add_cookies([{"name": "consent", "value": "yes", "url": "https://example.com"}])
    page.goto("https://example.com/")
    browser.set_offline(True)
    browser.set_offline(False)
    browser.save_state("state.json")  # cookies + local storage, to start signed in later
    cookies = browser.cookies()
    browser.clear_cookies()
    browser.set_headers({"X-Debug": "1"})
    nauto.log(f"{len(browser.pages)} page(s) open; first: {browser.page.url}")
    return cookies
```

Start later runs from a saved state with `--storage-state state.json` (the
`storage_state` setting): sign in once, reuse the session. The file contains
credentials: keep it private.

## 11. Screenshots and other artifacts

```python
import nauto


@nauto.task
def artifacts(page: nauto.Page) -> list[str]:
    page.goto("https://example.com/")
    shot = page.screenshot("home")  # the viewport
    whole = page.screenshot("home-full", full_page=True)
    part = page.screenshot("heading", selector="h1")
    pdf = page.pdf("home")  # headless Chromium only
    html = page.save_html()  # named after the page title
    element = page.find("h1").screenshot("title")
    return [str(artifact.path) for artifact in (shot, whole, part, pdf, html, element)]
```

Each call returns an `Artifact` with its `name`, `kind`, `size`, `path` (on disk) and
`read_bytes()`. Locally they are written to `./nauto-artifacts/<job id>/` (`--artifacts
DIR` to change it); a failed run adds a failure screenshot, and `--trace on` a Playwright
trace. On the cluster they go to the shared `NAUTO_ARTIFACTS_DIR` when the operator sets
one (the run's results then link to them), and otherwise to the worker's scratch
directory for the duration of the jobs.

## 12. Logging

```python
import logging

import nauto

logger = logging.getLogger(__name__)


@nauto.task
def chatty(page: nauto.Page) -> None:
    nauto.log("starting")  # the job's log and its outputs
    nauto.log.warning("the shop is slow today")
    nauto.log.error("the basket total looks wrong")
    nauto.log.debug("details")
    print("print() works too")
    logger.info("and so does the logging module")
```

`nauto run` prints log lines as they happen, prefixed with the run's name. On the job
service they stream to the task's log in the web UI (with `print()` and `logging` output
attributed to the job that wrote it), next to a live screenshot of every running job.
`nauto.log()` messages also become the run's `outputs`.

## 13. Secrets

```python
import nauto


@nauto.task
def sign_in(page: nauto.Page, user: str) -> None:
    page.goto("https://example.com/login")
    page.fill("#user", user)
    page.fill("#password", nauto.secret("SHOP_PASSWORD"))
    page.click("#sign-in")
```

`nauto.secret(name)` returns the value of the environment variable `NAME` (or
`NAUTO_SECRET_NAME`), or of a secret given to the run (`--secret NAME`), and fails with a
clear message when it is not set. From then on the value is masked as `***` in logs,
step labels, error messages and results. On the cluster, operators give workers
`NAUTO_SECRET_*` variables; they reach scripts and nothing else of the worker's
configuration does.

## 14. Running scripts on your machine

```bash
pip install "nauto @ git+https://github.com/edwardyliu/browser-automation.git"
playwright install chromium              # or use your installed Chrome: --channel chrome
nauto new check.py                       # a small script to start from
python check.py                          # a browser window opens
nauto run check.py --var url=https://example.org --headless
nauto run signup.py --data people.csv -j 4 --report report.json
nauto validate signup.py                 # syntax and tasks, without running anything
```

The browser is **visible** for local runs, except in CI (the `CI` variable is set) and on
Linux without a display; `--headless`/`--headed` or `NAUTO_HEADLESS` decide explicitly.
Common options (the same for `python script.py` when it calls `nauto.main()`):

| Option | Meaning |
|---|---|
| `--task NAME` | The task to run, when the script has several |
| `--var NAME=VALUE` | An input (repeatable) |
| `--data FILE` | A CSV, TSV or JSON file: one run per row, the row's values as inputs |
| `--secret NAME` | Read a secret from the environment and mask it everywhere |
| `-j N`, `--parallel N` | Runs at the same time (default 4) |
| `--headed`, `--headless` | Show or hide the browser |
| `--slow-mo MS` | Pause before each browser operation, to watch |
| `--browser firefox`, `--channel chrome` | Engine, or an installed Chrome / Edge |
| `--timeout S`, `--navigation-timeout S`, `--job-timeout S` | Timeouts in seconds |
| `--trace on`, `--trace retain-on-failure` | Record a Playwright trace per run |
| `--storage-state FILE` | Start every run signed in, from a file saved with `save_state()` |
| `--artifacts DIR` | Where screenshots, downloads and traces go (default `./nauto-artifacts`) |
| `--report FILE`, `--junit FILE` | JSON and JUnit XML reports |
| `--fail-fast` | Stop starting runs after a failure |
| `-v`, `-q` | Print every step, or only the summary |

```text
$ nauto run signup.py --data people.csv -j 4 --headless
nauto: signup (6 runs, chromium)
  [signup[1]] Welcome, Ada Lovelace! (Japan)
  [signup[2]] Welcome, Alan Turing! (United Kingdom)
  ...
PASS  signup[1]    2.31s  -> "Welcome, Ada Lovelace! (Japan)"
PASS  signup[2]    2.28s  -> "Welcome, Alan Turing! (United Kingdom)"
...
6 passed, 0 failed, 0 skipped in 4.87s (concurrency 4, 1 pod(s), headless)
```

Exit codes: 0 every run passed, 1 a run failed, 2 invalid input or configuration, 130
interrupted. All settings can also come from `NAUTO_*` environment variables (see the
README's configuration reference).

## 15. Running scripts on the cluster

The cluster runs the same scripts at scale: a gateway with an HTTP API and a web UI,
Redis, and workers that each drive a pool of browsers (`docker compose up`, see the
README and [CLUSTER.md](CLUSTER.md)).

- **Web UI.** On **Scripts**, write or paste a script (checked as you type: syntax errors
  with their line, and the tasks it defines with their inputs), save it to the library,
  and **Run** it: pick the task, fill in its inputs, and optionally paste data rows (one
  parallel job per row) in one or more browsers. The **Runs** page shows every run's
  progress, live screenshots, logs and returned values.
- **`nauto submit`.** From your machine: `nauto submit signup.py --data people.csv
  --server https://nauto.example.com` sends the script, follows its log and prints the
  results; `--browser firefox` (repeatable) picks the browsers. The access token comes from `NAUTO_API_TOKEN`.

On the cluster, scripts run **headless** in workers, in a separate process with a
minimal environment, and pages cannot reach private networks unless the operator allows
it. Only the cluster's operator decides which Python packages are installed (the
worker image) and which secrets workers hold (`NAUTO_SECRET_*`). A script can import
modules from the cluster's script library.

Scripts are code: anyone who can submit one can run code on the workers. That is why
the gateway requires an access token (`NAUTO_API_TOKEN`), and why it never runs a
script to find out what it contains: listing, checking and validating use static
analysis only.

## 16. Using nauto from your own code

```python
import asyncio

import nauto

script = nauto.load_script("signup.py")  # runs the file's top-level code
sign_up = script.task("sign_up")

# one run: its return value (raises nauto.TaskFailedError if the run failed)
greeting = nauto.run(sign_up, {"name": "Ada"}, headless=True).value

# one run per row, three at a time
report = nauto.run(sign_up, [{"name": "Ada"}, {"name": "Alan"}], parallel=3, slow_mo=100)
print(report.passed, report.failed, report.values)
for job in report.jobs:
    print(job.name, job.status.value, job.value, job.error, job.outputs)

# a session without a task: the same Page API
with nauto.browser(headless=True) as browser:
    browser.page.goto("https://example.com/")
    print(browser.page.title())


# async code: an async session, or the runner (also for many jobs)
async def main() -> None:
    async with nauto.async_browser(headless=True) as session:
        await session.page.goto("https://example.com/")
    jobs = nauto.Job.task_matrix(sign_up, [{"name": "Grace"}, {"name": "Barbara"}])
    async with nauto.Runner(nauto.RunnerConfig(concurrency=2)) as runner:
        async for result in runner.stream(jobs):
            print(result.name, result.value)


asyncio.run(main())
```

`nauto.run()` and `nauto.browser()` take any `RunnerConfig` field by keyword
(`slow_mo=200`, `trace="on"`, `viewport="1440x900"`). `on_event=` receives live
`RunEvent` objects: step results, logs, artifacts and live-view frames.

## 17. Debugging

- **Watch it**: `nauto run script.py --headed --slow-mo 300`.
- **Trace it**: `nauto run script.py --trace retain-on-failure`, then
  `playwright show-trace nauto-artifacts/<job id>/001-trace.zip` to step through every
  action with DOM snapshots, network requests and console output.
- **Read the failure**: the summary line names the failed action and selector; `-v`
  prints every step; the failure screenshot is in the artifacts directory; the traceback
  shows only your script's frames.
- **Try selectors** in an interactive session: `with nauto.browser() as b:` in a Python
  shell, then `b.page.goto(...)`, `b.page.count(".card")`.
- **On the cluster**: open the run, pick the job, and watch its live view and log.

## 18. API reference

Every method below is documented in the code (`help(nauto.Page.click)`) and in the web
UI's **Reference** drawer.

**`nauto`**

| Name | Purpose |
|---|---|
| `nauto.task` | Mark a function as a task (`retries`, `timeout`, `name`). |
| `nauto.log(message)` | Log to the job (also `.debug`, `.info`, `.warning`, `.error`). |
| `nauto.secret(name)` | Read a secret and mask it everywhere. |
| `nauto.each(selector, schema)` | A repeated group in `extract()`. |
| `nauto.run(task, rows)` | Run a task locally and return the report. |
| `nauto.main()` | Give a script its own command line. |
| `nauto.browser()`, `nauto.async_browser()` | A session outside tasks. |
| `nauto.load_script(path)` | Load a script and its tasks. |

**`Page`** (and **`Frame`**, which has the selector-based methods inside an iframe)

| Group | Methods |
|---|---|
| Navigation | `goto`, `back`, `forward`, `reload`, `url`, `title`, `content` |
| Finding | `find`, `all`, `frame`, `get_by_text`, `get_by_role`, `get_by_label`, `get_by_placeholder`, `get_by_test_id` |
| Actions | `click`, `double_click`, `right_click`, `hover`, `fill`, `type`, `press`, `clear`, `check`, `uncheck`, `set_checked`, `select`, `upload`, `focus`, `blur`, `scroll_into_view`, `drag_to`, `drag_by`, `dispatch`, `fill_form` |
| Keyboard and mouse | `press_key`, `type_text`, `key_down`, `key_up`, `mouse_move`, `mouse_down`, `mouse_up`, `mouse_click`, `scroll_by`, `scroll_to_bottom`, `set_viewport` |
| Reading | `text`, `texts`, `html`, `attr`, `attrs`, `value`, `count`, `exists`, `is_visible`, `is_enabled`, `is_checked`, `table`, `table_rows`, `links`, `extract`, `evaluate` |
| Waiting | `wait_for`, `wait_for_text`, `wait_for_url`, `wait_for_load`, `wait_until`, `wait` |
| Checks | `assert_visible`, `assert_hidden`, `assert_text`, `assert_value`, `assert_checked`, `assert_count`, `assert_url`, `assert_title` |
| Artifacts | `screenshot`, `pdf`, `save_html`, `download` |
| Network | `block`, `block_urls`, `mock`, `set_headers`, `fetch`, `capture_responses`, `responses`, `wait_for_response` |
| Dialogs and tabs | `on_dialog`, `dialogs`, `browser`, `bring_to_front`, `close`, `is_closed` |
| Snapshots | `snapshot` (an outline of the page with refs), `ref` (the element a snapshot labelled `[ref=e12]`) |

**`Element`** (from `find`, `all`, `get_by_*`): `click`, `double_click`, `right_click`,
`hover`, `fill`, `type`, `press`, `clear`, `check`, `uncheck`, `set_checked`, `select`,
`upload`, `focus`, `blur`, `scroll_into_view`, `drag_to`, `drag_by`, `dispatch`,
`wait_for`, `screenshot`, `text`, `html`, `attr`, `value`, `exists`, `is_visible`,
`is_enabled`, `is_checked`, `box`, `evaluate`, `find`, `all`, `count`, `texts`,
`extract`, `first`, `last`, `nth`, `filter`, `locator`, `assert_visible`,
`assert_hidden`, `assert_text`, `assert_value`, `assert_checked`, `assert_count`.

**`nauto.expect(page_or_element)`**: the same checks as assertions that read like
sentences (`expect(page.find("#result")).to_have_text("Done")`, `to_contain_text`,
`to_be_visible`, `to_be_hidden`, `to_have_value`, `to_be_checked`, `to_have_count`;
`expect(page).to_have_url(...)`, `to_have_title`, `to_contain_title`).

**`Browser`** (`page.browser`): `page`, `pages`, `new_page`, `next_page`, `cookies`,
`add_cookies`, `clear_cookies`, `save_state`, `set_headers`, `set_offline`,
`grant_permissions`, `set_geolocation`, `add_init_script`, `capabilities` (what the
browser driver can do: `nauto.Capability.PDF in page.browser.capabilities`),
`start_recording`, `recording` and `export` (the actions so far as a script, a pytest
test or a JSON workflow; `nauto.browser(record=True)` records from the start).

`nauto.connect("http://127.0.0.1:9222")` opens a session in a browser that is already
running, and `nauto.SessionManager` keeps named sessions open between calls (see
[MCP.md](MCP.md)).

**`Response`** (from `fetch` and captures): `url`, `status`, `headers`, `body`, `method`,
`ok`, `text()`, `json()`.

The async classes (`AsyncPage`, `AsyncElement`, `AsyncFrame`, `AsyncBrowser`) have the same
methods as coroutines, plus `native` on pages and browsers: the driver's own object (a
Playwright `Page` or `BrowserContext` with the default driver), for anything nauto
lacks. Code that uses it only works with that driver.

Errors carry a stable `code` (`ELEMENT_NOT_FOUND`, `ELEMENT_NOT_ACTIONABLE`,
`AMBIGUOUS_LOCATOR`, `NAVIGATION_FAILED`, `POLICY_BLOCKED`, `UNSUPPORTED` ...), a `hint`
and `details`; `exc.to_dict()` gives all three as JSON-ready data. Step results in
reports carry the same `code` and `hint`.

## 19. Moving from `.nauto` scripts

nauto 2.0's preview had a Python-like scripting language (`.nauto` files) that recorded
steps before running them. Scripts are now real Python, so actions return values and you
can branch on what the page shows. Rewrite a `.nauto` file as a task:

| `.nauto` | Python script |
|---|---|
| `workflow("checkout", variables={"sku": "A1"})` | `@nauto.task` on `def checkout(page, sku="A1"):` |
| `goto("${base}/cart")` | `page.goto(f"{base}/cart")` |
| `click("#buy")`, `fill("#q", "tea")`, `select("#c", text="Japan")` | `page.click("#buy")`, `page.fill("#q", "tea")`, `page.select("#c", label="Japan")` |
| `extract("#total", "total")` then `${total}` | `total = page.text("#total")` |
| `log("done")`, `warn("slow")` | `nauto.log("done")`, `nauto.log.warning("slow")` |
| `sleep(1)`, `wait_for_load_state("networkidle")` | `page.wait(1)`, `page.wait_for_load("networkidle")` |
| `snapshot()` | `page.save_html()` |
| `click("#x", optional=True)` | `try: page.click("#x", timeout=2)` / `except nauto.TimeoutError: pass` |
| `--var name=value`, data rows | the same: they become the task's inputs |

JSON, XML and CSV workflows are unchanged (see the README).
