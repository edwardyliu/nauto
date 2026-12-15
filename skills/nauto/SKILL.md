---
name: nauto
description: Write, run and debug browser automation in Python with nauto (tasks that drive Chrome, Edge, Firefox, Safari/WebKit or Opera; scraping, form filling, end-to-end flows; JSON/XML/CSV workflows). Use when code imports nauto, when the user asks to automate a website or extract data from pages with nauto, or when a nauto script fails.
---

# Browser automation with nauto

nauto scripts are plain Python. A function marked `@nauto.task` receives a `page` and
drives it; the same file runs with `python file.py`, `nauto run file.py`, from code with
`nauto.run(...)`, and unchanged on a nauto cluster (`nauto submit file.py`).

References, generated from the installed code (trust them over memory):

- [references/api.md](references/api.md): every `nauto.*` function and `Page`,
  `Element`, `Frame`, `Browser` and `expect` member, with signatures.
- [references/errors.md](references/errors.md): error codes and what to do about each.
- [references/cli.md](references/cli.md): commands and options.
- [references/settings.md](references/settings.md): `NAUTO_*` settings.
- [references/actions.md](references/actions.md): declarative workflow steps.

Without this directory, `nauto docs api` (or `errors`, `cli` ...) prints the same pages.

## Write a task

```python
"""Sign up on the demo site and return the greeting."""

import nauto


@nauto.task
def sign_up(
    page: nauto.Page, name: str = "Ada Lovelace", base_url: str = "http://127.0.0.1:8000"
) -> str:
    page.goto(f"{base_url}/form.html")
    page.fill_form({"#name": name, "#country": "gb", "#agree": True}, submit="#submit")
    page.assert_text("#result", f"Welcome, {name}")
    greeting = page.text("#result")
    nauto.log(greeting)
    return greeting


if __name__ == "__main__":
    nauto.main()  # python sign_up.py --var name="Grace Hopper"
```

- Parameters after `page` are the task's inputs. Their annotations convert text input
  (`int`, `float`, `bool` from `yes`/`no`/`true`/`1`, `list[str]` from `a, b`, `| None`).
  Defaults make them optional. The return value must be JSON-serialisable.
- `nauto new my_script.py` writes a commented starting point; `nauto validate
  my_script.py` checks syntax, tasks and inputs without running anything.
- `@nauto.task(retries=2, timeout=120)` retries a flaky task and bounds its time.
- A task may be `async def` and then receives a `nauto.AsyncPage` (same methods,
  awaited).

## Run it

```bash
python sign_up.py --var name="Grace Hopper"             # a browser window opens
nauto run sign_up.py --headless --report out.json       # hidden; JSON report
nauto run sign_up.py --data users.csv -j 4 --junit junit.xml   # one run per row, 4 at once
nauto run sign_up.py --browser chrome --browser firefox@webdriver  # each run in each browser
nauto run sign_up.py --headed --slow-mo 250 --trace retain-on-failure   # debugging
```

From Python (not inside a running event loop; async code uses `nauto.Runner` or
`nauto.async_browser()`):

```python
import nauto

sign_up = nauto.load_script("sign_up.py").task()
report = nauto.run(sign_up, [{"name": "Ada"}, {"name": "Alan"}], parallel=2, headless=True)
print(report.passed, report.failed, report.values)

with nauto.browser(headless=True) as browser:  # a session without a task
    browser.page.goto("https://example.com")
    print(browser.page.title())
```

Exit codes: 0 passed, 1 a run failed, 2 invalid input or configuration.

## Find elements

Prefer what a user sees, then stable attributes, then CSS:

```python
import nauto


@nauto.task
def find_things(page: nauto.Page) -> None:
    page.get_by_role("button", name="Sign up").click()
    page.get_by_label("Email").fill("ada@example.com")
    page.get_by_test_id("cart-count").assert_text("2")
    page.click("text=Accept cookies")  # text= engine
    page.find(".product").filter(has_text="Mug").click()  # one of several
    page.find("table >> tr").nth(2).click()  # chain, then pick
    page.frame("iframe#payment").fill("#card", "4242 4242 4242 4242")
```

**Selectors are strict in scripts and tests**: an action, or a read of one value, whose
selector matches several elements fails with `AMBIGUOUS_LOCATOR` and lists the matches.
Make the selector specific or pick one with `.first`, `.last`, `.nth(i)` or
`.filter(has_text=...)`. Reads of many values (`texts`, `count`, `all`, `attrs`) take
every match. Workflows (JSON/XML/CSV) use the first match.

Unsure what is on the page? Print `page.snapshot()`: an outline of roles, names and
states, one element per line, each with a ref (`page.ref("e12")` is that element).

## Act, read, wait

- Actions wait for their element to be attached, visible, stable, enabled and not
  covered, so scripts need no sleeps: `click`, `fill`, `type`, `press`, `select`,
  `check`, `upload`, `hover`, `drag_to`, `fill_form`.
- Reads: `text`, `value`, `attr`, `texts`, `table`, `links`, `extract`. `text`/`value`/
  `attr` wait for the element; `texts`, `count`, `extract`, `exists` read the page as it
  is now, so wait for late content first.
- Waits: `page.wait_for("#results")`, `page.wait_for(".spinner", "hidden")`,
  `page.wait_for_url("*/done")`, `page.wait_for_text("Saved")`,
  `page.wait_for_response("*/api/search*")`. Avoid `page.wait(seconds)`.
- Checks: `page.assert_text`, `assert_visible`, `assert_url`, `assert_count`, or
  `nauto.expect(element).to_have_text(...)`. They retry until they hold and raise
  `nauto.CheckError`.

```python
import nauto


@nauto.task
def products(page: nauto.Page) -> dict[str, object]:
    page.goto("https://shop.example.com/")
    page.wait_for(".product")
    return page.extract(
        {
            "title": "h1",
            "products": nauto.each(".product", {"name": "h2", "url": "a::attr(href)"}),
        }
    )
```

## Errors

Every failure is a `nauto.NautoError` with `code`, `message`, `hint` and `details`.
Read the code before changing anything ([references/errors.md](references/errors.md)):

| Code | Usual fix |
|---|---|
| `ELEMENT_NOT_FOUND` | Check the selector against `page.snapshot()`; wait for the state that shows it |
| `AMBIGUOUS_LOCATOR` | Narrow the selector; `details` lists what it matched |
| `ELEMENT_NOT_ACTIONABLE` | Something covers or disables it (`details` says what): close the overlay first |
| `CHECK_FAILED` | Expected and actual are in the message: the page or the expectation is wrong |
| `BROWSER_NOT_INSTALLED` | Use an installed browser (`chrome`, `msedge`, `firefox@webdriver`) or ask the user before installing one |
| `UNSUPPORTED` | That browser's driver lacks the feature; use another browser |

A failed run saves a screenshot under `./nauto-artifacts/<job>/`; open it. With
`--trace retain-on-failure`, `playwright show-trace FILE` replays the run (Playwright
browsers only).

## Browsers

`--browser NAME`, `browsers=[...]` and `NAUTO_BROWSER` take `chromium` (Playwright's),
`chrome`/`msedge` (installed), `firefox`, `webkit`, `firefox@webdriver` (installed
Firefox), `chrome@webdriver`, `safari`. Never download browsers or drivers without the
user's agreement. Details: [../nauto-testing/references/browsers.md](../nauto-testing/references/browsers.md).

## Secrets, logs and data

- `nauto.secret("API_KEY")` reads a secret (`--secret API_KEY` passes it from the
  environment) and masks its value in every log, result and report.
- `nauto.log("text")`, `nauto.log.warning(...)`; `print` and `logging` also reach the
  run's log.
- `--data rows.csv` (or a JSON list) runs once per row; columns are inputs.

## Workflows without code

JSON, XML and CSV workflows describe steps declaratively (`nauto actions` lists them,
[references/actions.md](references/actions.md) documents every field):

```json
{"name": "search", "steps": [
  {"action": "goto", "url": "https://duckduckgo.com/html/"},
  {"action": "fill", "selector": "input[name=q]", "value": "${query}"},
  {"action": "press", "selector": "input[name=q]", "key": "Enter"},
  {"action": "extract", "selector": ".result__title", "into": "first_result"}
]}
```

Run with `nauto run search.json --var query=nauto`. Prefer Python tasks for anything
with logic; workflows suit generated or non-programmer-edited steps.

## Related skills

- Cross-browser pytest tests: `nauto-testing`.
- Driving a live browser through MCP tools: `nauto-browser-agent`.
- Running at scale on a cluster: `nauto-cluster`.
- Changing nauto itself: `nauto-contributing`.
