---
name: nauto-testing
description: Write, run and debug cross-browser end-to-end tests with nauto's pytest plugin (page fixture, expect assertions, --browser matrix over Chrome, Edge, Firefox, Safari/WebKit, Opera; failure screenshots, traces, JUnit; flaky test diagnosis). Use when writing or fixing browser tests in a project that has nauto installed, or when asked to test a web app across browsers.
---

# Cross-browser tests with nauto and pytest

Installing nauto registers a pytest plugin; there is nothing to configure. A test that
takes the `page` fixture gets a tab in a fresh, isolated session and runs once per
`--browser`.

References: [references/browsers.md](references/browsers.md) (browser names and what each
driver supports, generated from the code) and the API in
[../nauto/references/api.md](../nauto/references/api.md) (or `nauto docs api`).

## A test

```python
from nauto import Page, expect


def test_sign_up(page: Page) -> None:
    page.goto("/form.html")  # relative to the base_url fixture
    page.fill_form({"#name": "Ada Lovelace", "#country": "gb", "#agree": True}, submit="#submit")
    expect(page.find("#result")).to_have_text("Welcome, Ada Lovelace! (United Kingdom)")


def test_terms_must_be_accepted(page: Page) -> None:
    page.goto("/form.html")
    page.get_by_label("Name").fill("Alan")
    page.get_by_role("button", name="Sign up").click()
    expect(page.find("#result")).to_contain_text("accept the terms")
```

```bash
pytest tests/e2e --browser chrome --browser msedge --browser firefox@webdriver
pytest tests/e2e --browser chromium --browser firefox --browser webkit   # Playwright builds
pytest tests/e2e -k "sign_up and firefox"     # ids end in the browser: test_sign_up[firefox]
```

Tests run headless unless you pass `--headed` (there is no `--headless` flag).

Choose browsers the machine has: installed Chrome and Edge (`chrome`, `msedge`) and
installed Firefox (`firefox@webdriver`) need no download; `chromium`, `firefox` and
`webkit` need `playwright install <name>`. The quickest check is to run one test with
each candidate: a missing browser fails setup with `BROWSER_NOT_INSTALLED` and the
command that installs it. Ask the user before installing anything.

## The site under test

Relative URLs resolve against the `base_url` fixture (`--base-url`, `NAUTO_BASE_URL`).
To start the site for the test run, override `base_url` in `conftest.py`:

```python
import functools
import http.server
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

SITE = Path(__file__).parent / "site"  # independent of the directory pytest runs from


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # no line per request
        return


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    handler = functools.partial(QuietHandler, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
```

Other fixtures: `browser` (the test's session: tabs, cookies, storage), `browser_spec`
(which browser this run uses) and `nauto_config` (session-scoped `nauto.RunnerConfig`;
override it to change viewport, locale, timeouts):

```python
import pytest

import nauto


@pytest.fixture(scope="session")
def nauto_config(nauto_config: nauto.RunnerConfig) -> nauto.RunnerConfig:
    return nauto_config.model_copy(update={"viewport": (390, 844), "locale": "en-GB"})
```

## Assertions

`expect(...)` retries until the condition holds or the timeout (`step_timeout`, 10 s)
runs out, then raises `nauto.CheckError`:

- elements: `to_be_visible`, `to_be_hidden`, `to_have_text`, `to_contain_text`,
  `to_have_value`, `to_be_checked`, `to_have_count`;
- pages: `to_have_url("*/done")`, `to_have_title`, `to_contain_title`.

`to_have_count(n)` counts every element the selector matches:
`expect(page.find(".product")).to_have_count(3)`. There are no negated assertions
(`not_to_...`): assert the state you expect instead, such as `to_be_hidden()` (hidden or
absent) or `to_have_text("loaded")`.

Use `expect` for anything the page changes asynchronously. Plain `assert` is fine for
values read once after the page has settled (`assert page.texts("h2") == [...]`).

## Browser differences

```python
import pytest

from nauto import Page


@pytest.mark.requires("pdf")  # skip where the driver lacks the capability
def test_print_to_pdf(page: Page) -> None:
    page.goto("/index.html")
    assert page.pdf("home").read_bytes().startswith(b"%PDF")


@pytest.mark.only_browsers("chromium", "chrome", "msedge")
def test_chromium_only(page: Page) -> None:
    page.goto("/index.html")


@pytest.mark.skip_browsers("webkit")
def test_not_on_webkit(page: Page) -> None:
    page.goto("/index.html")
```

Marks match a browser's name, family (`chromium`, `firefox`, `webkit`) or channel and
skip before any browser launches. Capabilities differ most for `@webdriver` browsers and
Safari: check [references/browsers.md](references/browsers.md) before relying on
downloads, `fetch`, storage state, permissions, geolocation, offline mode or traces.

## When a test fails

1. Read the error code and hint in the report (`AMBIGUOUS_LOCATOR` lists the matches;
   `ELEMENT_NOT_ACTIONABLE` names what covers the element). See
   [../nauto/references/errors.md](../nauto/references/errors.md).
2. Open the screenshot the report names (`nauto-artifacts/<test>-<browser>/`); every
   open tab is captured at the moment of failure.
3. Re-run the one test visibly: `pytest path::test_x --browser chrome --headed
   --slow-mo 300`, or keep a trace with `--nauto-trace retain-on-failure` (Playwright
   browsers) and open it with `playwright show-trace`.
4. To see what the page offers, add `print(page.snapshot())` before the failing line.

## Flaky tests

Fix the cause; do not add sleeps or raise timeouts first.

- **Ambiguous or brittle selectors**: prefer `get_by_role`, `get_by_label`,
  `get_by_test_id`; strictness already reports a selector that matches more than one
  element.
- **Reading too early**: `texts`, `count`, `extract` and plain `assert` read the page
  once. Wait (`page.wait_for(...)`) or use `expect`, which retries.
- **Racing the network**: wait for the response (`page.wait_for_response("*/api/cart*")`)
  or for the UI it produces, not for time.
- **Shared state**: each test already gets a fresh session; do not depend on test order
  or on data another test created. Create data through the UI or an API in the test.
- **Animations and overlays**: `ELEMENT_NOT_ACTIONABLE` names the covering element;
  dismiss it, or wait for it to be hidden.
- **Browser-specific behaviour**: a failure in one browser only is often a real bug.
  Report it; skip with a mark only when the difference is expected.

Check a fix by running the test repeatedly in each browser, for example
`pytest path::test_x --browser chrome --browser firefox@webdriver --count 20` with
`pytest-repeat`, or a shell loop.

## CI

```bash
pytest tests/e2e --browser chromium --browser firefox --browser webkit --junitxml report.xml
```

Install browsers in CI with `playwright install --with-deps chromium firefox webkit`;
keep `nauto-artifacts/` as a build artifact. JUnit cases carry `browser` and
`nauto_screenshot` properties. With `pytest-xdist`, `-n 4` runs four processes, each with
its own browsers. Options: `--browser`, `--headed`, `--slow-mo MS`, `--base-url URL`,
`--nauto-trace {off,on,retain-on-failure}`, `--nauto-artifacts DIR`.

The plugin and `pytest-playwright` both define `page` and `--browser`: use one of them.

## Turning a recorded session into a test

`with nauto.browser(record=True) as browser:` records each action;
`browser.export("pytest")` returns a test using durable locators. An agent driving the
MCP server can do the same with `export_script` (skill `nauto-browser-agent`).
