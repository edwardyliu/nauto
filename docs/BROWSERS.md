# Browsers and drivers

nauto drives browsers through **drivers**. The same scripts, workflows and tests run on
every one of them; what differs is which browsers they can reach and a few optional
capabilities.

| Driver | Browsers | How |
|---|---|---|
| `playwright` (default) | `chromium`, `chrome`, `msedge` (and their beta/dev/canary channels), `firefox`, `webkit`, or another Chromium-based browser by executable (`chromium:/path/to/brave`) | Playwright's bundled builds (`playwright install chromium firefox webkit`) or the installed Chrome and Edge |
| `webdriver` | `firefox@webdriver`: the **installed Firefox**; `chrome@webdriver`, `msedge@webdriver`; `safari` (macOS) | The W3C WebDriver BiDi protocol: Firefox directly, no geckodriver; Chrome, Edge and Safari through `chromedriver`, `msedgedriver` and `safaridriver` on `PATH` (nauto never downloads drivers) |
| `fake` | any name, e.g. `chromium@fake` | In memory, no browser: unit tests of code built on nauto |

Choose one with `--browser NAME` (CLI and pytest, repeatable), `browsers=[...]` in
`nauto.run`, `NAUTO_BROWSER`/`NAUTO_CHANNEL`/`NAUTO_DRIVER`, or
`RunnerConfig(browser="firefox", driver="webdriver")`.

## How the drivers behave the same

- **Auto-waiting.** Playwright waits natively; the WebDriver driver runs nauto's own
  engine in an isolated sandbox in each frame and polls it until the element is
  attached, visible, stable, enabled and not covered, then acts with real input events.
- **Strict selectors and error codes.** Both raise `ELEMENT_NOT_FOUND`,
  `ELEMENT_NOT_ACTIONABLE` (naming the covering element), `AMBIGUOUS_LOCATOR` (listing
  candidates) and `NAVIGATION_FAILED`.
- **Isolation.** One fresh context per job or test: Playwright browser contexts,
  WebDriver BiDi user contexts.
- **The conformance suite** (`tests/conformance`) runs the same tests in every browser
  available on the machine (`NAUTO_CONFORMANCE_BROWSERS` to choose) and must pass
  identically.

## Selectors

Both drivers understand CSS, XPath, `text=`, `role=...[name=...]`, `id=`,
`data-testid=`, `>>` chains, `nth=`, frames and the `get_by_*` locators. Playwright-only
CSS extensions (`:has-text()`, `:visible`) and other Playwright engines work only with
the `playwright` driver; the WebDriver driver raises `UNSUPPORTED` for them, with a hint.

## Capabilities

What each browser's driver can do (generated from the drivers' declarations; a test keeps
this table current). Calling something a driver cannot do raises `UnsupportedError`
(code `UNSUPPORTED`) before anything happens; in pytest, `@pytest.mark.requires(...)`
skips such tests.

<!-- capabilities -->
| Capability | `chromium` | `chrome` | `msedge` | `firefox` | `webkit` | `firefox@webdriver` | `chrome@webdriver` | `msedge@webdriver` | `safari@webdriver` |
|---|---|---|---|---|---|---|---|---|---|
| `contexts` | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| `network_intercept` | yes | yes | yes | yes | yes | yes | yes | yes | - |
| `network_events` | yes | yes | yes | yes | yes | yes | yes | yes | - |
| `http_requests` | yes | yes | yes | yes | yes | - | - | - | - |
| `extra_headers` | yes | yes | yes | yes | yes | yes | yes | yes | - |
| `downloads` | yes | yes | yes | yes | yes | - | - | - | - |
| `pdf` | yes | yes | yes | - | - | yes | yes | yes | - |
| `tracing` | yes | yes | yes | yes | yes | - | - | - | - |
| `dialogs` | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| `storage_state` | yes | yes | yes | yes | yes | - | - | - | - |
| `permissions` | yes | yes | yes | yes | yes | - | - | - | - |
| `geolocation` | yes | yes | yes | yes | yes | - | - | - | - |
| `offline` | yes | yes | yes | yes | yes | - | - | - | - |
| `init_scripts` | yes | yes | yes | yes | yes | yes | yes | yes | - |
| `egress_proxy` | yes | yes | yes | yes | yes | yes | yes | yes | - |
<!-- /capabilities -->

Not yet available with the WebDriver driver: downloads, `fetch`, saving and starting
from storage state, permissions, geolocation, offline mode, traces, and the `locale`,
`timezone_id` and `user_agent` settings. Safari's capabilities are declared
conservatively and have not been verified yet.
