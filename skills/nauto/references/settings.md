<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# Settings

## Runner

`nauto.RunnerConfig`: one field per setting, read from `NAUTO_*` environment
variables. `nauto.run()` and `nauto.browser()` also take them as keywords
(`slow_mo=200`); in pytest override the `nauto_config` fixture.

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| `browser` | `NAUTO_BROWSER` | `'chromium'` | Browser family: chromium, firefox, webkit, or safari (with the webdriver driver). |
| `channel` | `NAUTO_CHANNEL` | `None` | Installed Chromium-based browser to use instead of the bundled one: `chrome`, `msedge`. |
| `driver` | `NAUTO_DRIVER` | `'playwright'` | How browsers are driven: `playwright`, or `webdriver` (WebDriver BiDi: the installed Firefox, or Chrome, Edge and Safari through their WebDriver servers). |
| `headless` | `NAUTO_HEADLESS` | `True` | Run without a visible window. |
| `chromium_sandbox` | `NAUTO_CHROMIUM_SANDBOX` | `True` | Keep Chromium's OS-level renderer sandbox on. Only disable inside an isolated container. |
| `scrub_browser_env` | `NAUTO_SCRUB_BROWSER_ENV` | `True` | Launch browsers with a minimal environment so secrets in env vars do not reach them. |
| `slow_mo` | `NAUTO_SLOW_MO` | `0` | Milliseconds to pause before each browser operation, to watch a run as it happens. |
| `proxy` | `NAUTO_PROXY` | `None` | Send browser traffic through this proxy: `http://host:port`, `socks5://host:port`; credentials may be included (`http://user:password@host:port`). |
| `concurrency` | `NAUTO_CONCURRENCY` | `4` | Jobs running at the same time. |
| `contexts_per_pod` | `NAUTO_CONTEXTS_PER_POD` | `4` | Isolated browser contexts (jobs) one browser process hosts concurrently. |
| `pods` | `NAUTO_PODS` | `None` | Browser processes to use; default `ceil(concurrency / contexts_per_pod)`. |
| `recycle_after` | `NAUTO_RECYCLE_AFTER` | `50` | Restart a browser after it has served this many jobs (bounds memory growth). |
| `step_timeout` | `NAUTO_STEP_TIMEOUT` | `10.0` | Default timeout for element actions, waits and assertions. |
| `navigation_timeout` | `NAUTO_NAVIGATION_TIMEOUT` | `30.0` | Default timeout for navigations and load-state waits. |
| `job_timeout` | `NAUTO_JOB_TIMEOUT` | `600.0` | Hard limit for one job (all of its workflows); `None` disables it. |
| `job_retries` | `NAUTO_JOB_RETRIES` | `1` | Times to re-run a job after an infrastructure failure (crash or launch failure). |
| `viewport` | `NAUTO_VIEWPORT` | `(1280, 720)` | Viewport width and height in CSS pixels. |
| `locale` | `NAUTO_LOCALE` | `None` | Browser locale, e.g. `en-GB`. |
| `timezone_id` | `NAUTO_TIMEZONE_ID` | `None` | IANA time zone, e.g. `Europe/London`. |
| `user_agent` | `NAUTO_USER_AGENT` | `None` | Override the user agent string. |
| `ignore_https_errors` | `NAUTO_IGNORE_HTTPS_ERRORS` | `False` | Accept invalid TLS certificates (test environments only). |
| `block_resources` | `NAUTO_BLOCK_RESOURCES` | `[]` | Resource types to skip loading for speed: image, media, font, stylesheet. |
| `base_url` | `NAUTO_BASE_URL` | `None` | Relative URLs given to `goto` and `fetch` (`/login`) are resolved against this (`http://localhost:8000`). |
| `strict_selectors` | `NAUTO_STRICT_SELECTORS` | `True` | Python scripts: fail when a selector given to an action (click, fill, text ...) matches several elements, instead of using the first (workflows always use the first match). |
| `storage_state` | `NAUTO_STORAGE_STATE` | `None` | Start every context with the cookies and local storage saved by `Browser.save_state()` (sign in once, reuse the session). |
| `artifacts_dir` | `NAUTO_ARTIFACTS_DIR` | `None` | Where snapshots and screenshots are written; `None` keeps them in memory. |
| `screenshot_on_failure` | `NAUTO_SCREENSHOT_ON_FAILURE` | `True` | Capture a screenshot when a step or task fails. |
| `trace` | `NAUTO_TRACE` | `'off'` | Record a Playwright trace per job (`on`, or `retain-on-failure` to keep only failed jobs' traces) and save it as a `trace` artifact; open it with `playwright show-trace`. |
| `live_view_interval` | `NAUTO_LIVE_VIEW_INTERVAL` | `None` | Seconds between live-view frames (JPEG screenshots sent as `frame` events to the runner's `on_event` handler); `None` disables live view. |
| `live_view_quality` | `NAUTO_LIVE_VIEW_QUALITY` | `50` | JPEG quality of live-view frames. |

### Network policy

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| `network.allowed_schemes` | `NAUTO_NETWORK__ALLOWED_SCHEMES` | `['http', 'https']` | URL schemes pages may open; `file:`, `chrome:`, `javascript:` and others never are. |
| `network.allow_hosts` | `NAUTO_NETWORK__ALLOW_HOSTS` | `()` | If non-empty, only these host patterns are reachable. |
| `network.deny_hosts` | `NAUTO_NETWORK__DENY_HOSTS` | `()` | Host patterns that are always blocked. |
| `network.block_private_networks` | `NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS` | `False` | Refuse hosts that resolve to non-public IP addresses (SSRF protection). |

## Cluster

`nauto serve` (gateway) and `nauto worker` read these too (`nauto[cluster]`).

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| `redis_url` | `NAUTO_REDIS_URL` | (secret) | Redis connection URL (may contain a password, hence secret). |
| `queue` | `NAUTO_QUEUE` | `'nauto'` | Namespace of every Redis key, so several clusters can share one Redis. |
| `api_token` | `NAUTO_API_TOKEN` | `None` | Access token for the gateway (`Authorization: Bearer`, or signing in from the web UI). Scripts are code, so set it whenever anyone but you can reach the gateway; `nauto serve` refuses to listen beyond loopback without it. |
| `session_ttl` | `NAUTO_SESSION_TTL` | `604800` | Seconds a web UI sign-in lasts. |
| `trusted_hosts` | `NAUTO_TRUSTED_HOSTS` | `('localhost', '127.0.0.1', '::1')` | Accepted `Host` header values (DNS-rebinding protection); empty accepts any. |
| `scripts_dir` | `NAUTO_SCRIPTS_DIR` | `None` | Writable script library for the web UI; unset makes it read-only (no script editing and no unsaved-script runs). |
| `ui_dir` | `NAUTO_UI_DIR` | `None` | Built web UI (`client/dist`) to serve at `/`; omit to serve the API only. |
| `artifacts_dir` | `NAUTO_ARTIFACTS_DIR` | `None` | Where workers write screenshots, downloads and traces, and the gateway serves them from (a volume both see); unset keeps artifacts out of the cluster. |
| `max_rows` | `NAUTO_MAX_ROWS` | `1000` | Most data rows one run may have. |
| `max_request_bytes` | `NAUTO_MAX_REQUEST_BYTES` | `1048576` | Largest accepted request body. |
| `result_ttl` | `NAUTO_RESULT_TTL` | `604800` | Seconds a finished run (results, logs) is kept. |
| `labels` | `NAUTO_LABELS` | `()` | Workers: the browsers this worker serves (`chromium,firefox@webdriver`); default: the runner's browser. |
| `capacity` | `NAUTO_CAPACITY` | `4` | Workers: jobs and sessions one worker runs at once. |
| `lease_seconds` | `NAUTO_LEASE_SECONDS` | `60` | Workers: a claimed job whose worker stops renewing it for this long is reclaimed by another worker. |
| `max_deliveries` | `NAUTO_MAX_DELIVERIES` | `3` | Workers: deliveries after which a job that keeps losing its worker is given up. |
| `drain_seconds` | `NAUTO_DRAIN_SECONDS` | `60` | Workers: how long a stopping worker lets its jobs finish before handing them back. |
| `task_timeout` | `NAUTO_TASK_TIMEOUT` | `3600` | Workers: seconds a script host may run before it is killed. |
