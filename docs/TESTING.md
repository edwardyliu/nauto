# Browser tests with pytest

nauto includes a pytest plugin. It is registered when nauto is installed, so there is
nothing to configure: a test that asks for the `page` fixture gets a browser tab, and
runs once per browser you name.

- [A first test](#a-first-test)
- [Choosing browsers](#choosing-browsers)
- [Fixtures](#fixtures)
- [Assertions](#assertions)
- [Marks](#marks)
- [When a test fails](#when-a-test-fails)
- [Options](#options)
- [Settings and the site under test](#settings-and-the-site-under-test)
- [Running in parallel and in CI](#running-in-parallel-and-in-ci)

## A first test

<!-- example: examples/tests/test_demo_site.py (excerpt) -->
```python
from nauto import Page, expect


def test_sign_up(page: Page) -> None:
    page.goto("/form.html")
    page.fill_form({"#name": "Ada Lovelace", "#country": "gb", "#agree": True}, submit="#submit")
    expect(page.find("#result")).to_have_text("Welcome, Ada Lovelace! (United Kingdom)")
```

```bash
pytest examples/tests --browser chrome --browser msedge
```

The page has the whole nauto API (see [SCRIPTING.md](SCRIPTING.md)): actions wait for
their element to be ready, so tests need no sleeps, and selectors are strict, so a
selector that matches several elements is reported instead of silently using the first.

## Choosing browsers

`--browser` takes a browser name and can be repeated; every test then runs in each:

| Name | Browser |
|---|---|
| `chromium` | Playwright's Chromium (`playwright install chromium`) |
| `chrome`, `chrome-beta`, `msedge`, `msedge-beta` ... | Google Chrome or Microsoft Edge installed on the machine |
| `firefox` | Playwright's Firefox build (`playwright install firefox`) |
| `webkit` | Playwright's WebKit, Safari's engine on any OS (`playwright install webkit`) |
| `chromium:/path/to/browser` | Another Chromium-based browser by its executable (best effort, e.g. Opera, Brave) |
| `firefox@webdriver` | The installed Firefox, over WebDriver BiDi (no download, no geckodriver) |
| `chrome@webdriver`, `msedge@webdriver`, `safari` | Through `chromedriver`, `msedgedriver` or `safaridriver` on `PATH` |

Without `--browser`, tests use `NAUTO_BROWSER`/`NAUTO_CHANNEL`, or Chromium. Test ids end
in the browser name (`test_sign_up[msedge]`), so `-k msedge` selects one browser. A
browser that is not installed fails its tests at setup with the command that installs it.

## Fixtures

| Fixture | Scope | What it is |
|---|---|---|
| `page` | test | A tab in the test's fresh session (`nauto.Page`) |
| `browser` | test | The test's session (`nauto.Browser`): tabs, cookies, storage, headers |
| `browser_spec` | test | The `nauto.BrowserSpec` this test runs in |
| `base_url` | session | Where relative URLs point (`--base-url`, `NAUTO_BASE_URL`); override it to serve the site under test |
| `nauto_config` | session | The `nauto.RunnerConfig` tests run with; override it to change any setting |

Each test gets its own isolated session (no cookies, storage or cache from other tests)
in a browser process shared by the whole run, so tests start in milliseconds.

## Assertions

`nauto.expect` wraps a page or an element; every assertion retries until it holds or
its timeout (default `step_timeout`, 10 s) runs out, then raises `nauto.CheckError`
(an `AssertionError`):

| On an element | On the page |
|---|---|
| `to_be_visible()`, `to_be_hidden()` | `to_have_url("*/done")` (wildcards or a regex) |
| `to_have_text(text)`, `to_contain_text(text)` (or a regex) | `to_have_title(title)`, `to_contain_title(text)` |
| `to_have_value(value)`, `to_be_checked(checked=True)` | |
| `to_have_count(n)` | |

`expect(page.find(".product")).to_have_count(3)` counts every match of the selector.
Plain `assert` works too, for values read once (`assert page.texts("h2") == [...]`).

## Marks

```python
import pytest


@pytest.mark.only_browsers("chromium", "chrome", "msedge")
def test_uses_a_chromium_feature(page): ...


@pytest.mark.skip_browsers("webkit")
def test_not_on_webkit(page): ...


@pytest.mark.requires("pdf")  # a nauto.Capability the browser's driver must have
def test_prints(page): ...
```

Names match the browser name, its family (`chromium`, `firefox`, `webkit`) or its
channel. Skipped tests are skipped before a browser is launched.

## When a test fails

The plugin saves a screenshot of every open tab while the page still shows the failure,
and names it in the failure report:

```text
---------------------------- nauto ----------------------------
browser: msedge
screenshot: nauto-artifacts/test_sign_up-msedge/001-failure.png
```

JUnit reports (`--junitxml`) carry `browser` and `nauto_screenshot` properties for each
test. With `--nauto-trace retain-on-failure` (or `on`) a Playwright trace is kept too;
open it with `playwright show-trace`. Error messages carry codes and hints
(`AMBIGUOUS_LOCATOR` lists what a selector matched, `ELEMENT_NOT_ACTIONABLE` names what
covers an element).

## Options

| Option | Default | Meaning |
|---|---|---|
| `--browser NAME` | `NAUTO_BROWSER`, or `chromium` | Run browser tests in this browser; repeatable |
| `--headed` | off | Show the browser windows |
| `--slow-mo MS` | `0` | Pause before each browser operation |
| `--base-url URL` | `NAUTO_BASE_URL` | Resolve relative URLs against this |
| `--nauto-trace {off,on,retain-on-failure}` | `off` | Record a trace per test |
| `--nauto-artifacts DIR` | `nauto-artifacts` | Where screenshots and traces go |

The plugin and `pytest-playwright` both define `page`, `--browser` and `--headed`;
install one or the other.

## Settings and the site under test

Every [runner setting](../README.md#runner) applies (`NAUTO_*` variables), or override
`nauto_config` in a `conftest.py`:

```python
import pytest

import nauto


@pytest.fixture(scope="session")
def nauto_config(nauto_config: nauto.RunnerConfig) -> nauto.RunnerConfig:
    return nauto_config.model_copy(update={"viewport": (390, 844), "locale": "en-GB"})
```

`examples/tests/conftest.py` overrides `base_url` to serve the demo site from a local
port for the whole run, which is the usual way to test a site that a test run starts.

## Running in parallel and in CI

With `pytest-xdist`, `pytest -n 4` runs four worker processes, each with its own browsers.
In CI, install the browsers you test (`playwright install --with-deps chromium firefox
webkit`), run `pytest --browser chromium --browser firefox --browser webkit --junitxml
report.xml`, and keep `nauto-artifacts/` as a build artifact for failures.
`.github/workflows/ci.yml` runs this repository's examples that way on Linux and Windows,
and `.github/workflows/macos.yml` on macOS, on demand.
