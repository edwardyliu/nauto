<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# Browsers

A browser is named `NAME` or `NAME@DRIVER` (`--browser`, `browsers=[...]`,
`NAUTO_BROWSER`, the MCP `browser_open` tool, cluster `browsers`).

| Name | What runs |
|---|---|
| `chromium` | Playwright's Chromium (`playwright install chromium`) |
| `chrome`, `chrome-beta`, `chrome-dev`, `chrome-canary`, `msedge`, `msedge-beta`, `msedge-dev`, `msedge-canary`, `edge` | Google Chrome or Microsoft Edge installed on the machine (no download) |
| `firefox` | Playwright's Firefox build (`playwright install firefox`) |
| `webkit` | Playwright's WebKit, Safari's engine on any OS |
| `chromium:/path/to/exe` | Another Chromium-based browser (Opera, Brave); best effort |
| `firefox@webdriver` | The installed Firefox over WebDriver BiDi (no geckodriver) |
| `chrome@webdriver`, `msedge@webdriver` | Through `chromedriver` / `msedgedriver` on `PATH` |
| `safari` | Safari through `safaridriver` (macOS only) |
| `NAME@fake` | An in-memory fake page, no browser (unit tests of nauto itself) |

nauto never downloads browsers or drivers by itself; a missing one fails with
`BROWSER_NOT_INSTALLED` and the command that installs it.

## Capabilities

Using a feature a browser's driver lacks raises `UNSUPPORTED`. In pytest, skip
such tests with `@pytest.mark.requires("pdf")`; in code, test
`nauto.Capability.PDF in browser.capabilities`.

| Capability | Meaning |
|---|---|
| `contexts` | Several isolated contexts (cookies, storage) in one browser process. |
| `network_intercept` | Block, mock or modify requests (`block`, `block_urls`, `mock`). |
| `network_events` | See the page's responses (`capture_responses`, `wait_for_response`). |
| `http_requests` | HTTP requests with the session's cookies (`fetch`). |
| `extra_headers` | Send extra HTTP headers with every request (`set_headers`). |
| `downloads` | Save files the page downloads (`download`). |
| `pdf` | Print the page to PDF (`pdf`). |
| `tracing` | Record a replayable trace of a session (`trace`). |
| `dialogs` | Answer `alert`/`confirm`/`prompt` dialogs (`on_dialog`). |
| `storage_state` | Save and restore cookies and local storage (`save_state`, `storage_state`). |
| `permissions` | Grant browser permissions (`grant_permissions`). |
| `geolocation` | Emulate a location (`set_geolocation`). |
| `offline` | Emulate losing the network (`set_offline`). |
| `init_scripts` | Run JavaScript before every page's own scripts (`add_init_script`). |
| `egress_proxy` | Send every browser connection, loopback included, through nauto's egress proxy (needed to enforce host allow/deny lists and private-network blocking). |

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
