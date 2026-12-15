<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# Error codes

nauto errors carry a stable `code`, a one-line `message`, often a `hint`, and
`details` (`error.to_dict()`; the MCP server returns this JSON). Act on the code
rather than on the message text.

| Code | Raised as | Meaning | What to do |
|---|---|---|---|
| `NAUTO_ERROR` | `NautoError` | An error without a more specific code. | Read the message. |
| `INVALID_CONFIG` | `ConfigError` | A setting, option or browser name is invalid. | Fix the setting the message names; `nauto docs settings` lists them. |
| `PARSE_ERROR` | `ParseError` | A workflow or data file could not be read. | Fix the file at the line the message gives; `nauto validate FILE` checks it. |
| `TEMPLATE_ERROR` | `TemplateError` | A `${variable}` has no value. | Pass it (`--var name=value`, a data column, `inputs=`) or give it a default. |
| `POLICY_BLOCKED` | `PolicyViolationError` | The network policy blocked a URL (private network, denied or unlisted host). | Use an allowed URL, or change `NAUTO_NETWORK__*` if the block is wrong. |
| `BROWSER_LAUNCH_FAILED` | `BrowserLaunchError` | The browser did not start. | Read the hint; on Linux containers check `--shm-size` and sandbox settings. |
| `BROWSER_NOT_INSTALLED` | `BrowserLaunchError` | The browser (or its WebDriver server) is not installed. | Install what the hint names (`playwright install chromium`), or pick an installed browser (`chrome`, `msedge`, `firefox@webdriver`). Ask before downloading. |
| `BROWSER_CRASHED` | `BrowserCrashedError` | The browser process died during the job. | The runner retries the job (`job_retries`); repeated crashes mean too little memory. |
| `ACTION_FAILED` | `ActionError` | A browser action failed. | Read the message and hint. |
| `ELEMENT_NOT_FOUND` | `ActionError`, `TimeoutError` | Nothing matched the selector before the timeout. | Check the selector against `page.snapshot()`; wait for the page state that shows the element; prefer role, label or test-id locators. |
| `ELEMENT_NOT_ACTIONABLE` | `ActionError`, `TimeoutError` | The element exists but is hidden, disabled, moving or covered by another element. | `details` names the covering element: close the overlay or dialog first, or wait for the element to be enabled. Use `force=True` only as a last resort. |
| `AMBIGUOUS_LOCATOR` | `ActionError` | The selector matched several elements where one is needed (scripts, tests). | `details` lists the matches: make the selector specific, or use `.first`, `.nth(i)` or `.filter(has_text=...)`. |
| `NAVIGATION_FAILED` | `ActionError` | The page did not load (DNS, connection, TLS or HTTP failure). | Check the URL and that the site is up; `ignore_https_errors` only for test sites. |
| `PAGE_CLOSED` | `ActionError` | The page or session was closed. | Open a new page; a popup may have closed itself. |
| `TIMEOUT` | `TimeoutError` | A wait or action ran out of time. | Wait for a condition that really happens; raise `timeout=` only for slow pages. |
| `CHECK_FAILED` | `CheckError` | An assertion (`expect`, `assert_*`) did not hold in time. | The message shows expected and actual values: fix the test or report the bug. |
| `INVALID_INPUT` | `InputError` | A task input or tool argument is invalid. | Pass a value of the type the task declares. |
| `SCRIPT_ERROR` | `ScriptError` | The script could not be loaded (syntax, imports, no task). | `nauto validate FILE.py` shows the problem without running anything. |
| `TASK_FAILED` | `TaskFailedError` | The task raised an exception that is not a nauto error. | Read the traceback in the result. |
| `UNSUPPORTED` | `UnsupportedError` | This browser's driver cannot do that (`details.capability`). | Use another browser, or skip the test there: `@pytest.mark.requires("pdf")`. See browsers.md. |
| `SESSION_NOT_FOUND` | `SessionError` | No open session has that id or name (closed, idle-timed-out, or its worker died). | Open a new session. |
| `SESSION_LIMIT` | `SessionError` | Too many open sessions. | Close sessions you no longer need. |
| `SESSION_EXISTS` | `SessionError` | A session with that name is already open. | Use it, or choose another name. |
