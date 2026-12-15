<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# MCP tools

Tools of `nauto mcp` and of cluster sessions (which have no `run_script` or
`evaluate`, and whose `upload_file` may read no files). Arguments marked * are
required. `target` is a ref from the
latest `page_snapshot` (`e12`) or a selector. Errors are JSON with `code`,
`message`, `hint` and `details`.

## `browser_close`

Close a session and its tabs.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |

## `browser_open`

Open a browser session: a fresh, isolated browser context (no cookies) with one tab. Returns its id; pass it as `session` to every other tool.

| Argument | Type | Meaning |
|---|---|---|
| `browser` | string or null | chrome, msedge, chromium, firefox, webkit, firefox@webdriver ...; default: the server's |
| `name` | string or null | A name to find the session by later |

## `browser_sessions` (read-only)

The open sessions: id, name, browser, tabs, idle time.

## `browser_tabs`

List, open, select or close tabs. Other tools act on the selected tab.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `action` | list / new / select / close |  |
| `index` | integer or null | The tab for select and close (0 the first) |

## `check`

Check (or uncheck) a checkbox or radio button.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |
| `checked` | boolean |  |

## `click`

Click an element once it is visible, stable and enabled.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |
| `button` | left / right / middle |  |
| `double` | boolean |  |
| `modifiers` | array | Keys held during the click |

## `drag`

Drag one element onto another.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `source`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |

## `evaluate` (needs `--allow-evaluate`)

Run JavaScript in the page (an expression or a function) and return its JSON-serialisable result.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `expression`* | string |  |

## `expect` (read-only)

Check a condition, retrying until it holds or the timeout runs out; fails with CHECK_FAILED (and the actual value) otherwise.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `condition`* | visible / hidden / text / contains_text / value / checked / unchecked / count / url / title |  |
| `target` | string or null | The element (not for url and title) |
| `value` | string or null | Expected text, value, count, URL pattern or title |
| `timeout` | number |  |

## `export_script` (read-only)

What the session has done so far, as a nauto script (python), a pytest test, or a JSON workflow. Elements found by ref are written with durable locators. The result is checked before it is returned.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `format` | python / pytest / json |  |
| `name` | string |  |

## `extract` (read-only)

Structured data from the page: each value is a selector (the first match's text; add ::attr(name) or ::html), or a one-item list (every match).

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `schema`* | object | Keys to selectors: {"title": "h1", "links": ["a::attr(href)"]} |

## `fill_form`

Fill several fields at once.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `fields`* | array | [{"target": "e3", "value": "Ada"}, {"target": "e5", "value": true}]: text for fields, true/false for checkboxes, an option for selects |
| `submit` | string or null | A button to click afterwards (ref or selector) |

## `handle_dialog`

How the page answers alert/confirm/prompt dialogs from now on (they are dismissed until you say otherwise). Returns the dialogs seen so far.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `accept`* | boolean |  |
| `text` | string or null | Text for prompt dialogs |

## `hover`

Move the mouse over an element.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |

## `navigate`

Open a URL in the selected tab and wait for it to load.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `url`* | string |  |

## `navigate_back`

Go back one page in the selected tab's history.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |

## `page_snapshot` (read-only)

The page as an outline of roles, names and states, one element per line, each with a ref ([ref=e12]) to pass as `target` to the action tools. Prefer this to screenshots for finding things.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `max_lines` | integer |  |

## `press_key`

Press a key or chord on whatever has focus.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `key`* | string | Enter, Escape, Tab, ArrowDown, Control+A ... |

## `read_text` (read-only)

The visible text of one element.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |

## `reload`

Reload the selected tab.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |

## `run_script` (needs `--allow-code`)

Run a nauto script's task in a fresh session and return its result. The script is Python executed on the machine running this server.

| Argument | Type | Meaning |
|---|---|---|
| `source`* | string |  |
| `task` | string or null |  |
| `inputs` | object or null |  |
| `browser` | string or null |  |

## `run_steps`

Run declarative workflow steps in the session (no code is executed). Stops at the first failure; returns what each step did.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `steps`* | array | Declarative steps, e.g. [{"action": "goto", "url": "..."}, {"action": "click", "selector": "#go"}]; see nauto://reference/actions |

## `screenshot` (read-only)

A PNG of the page (or of one element).

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target` | string or null | An element to capture (ref or selector); default the viewport |
| `full_page` | boolean |  |

## `select_option`

Choose options of a <select>; returns the selected values.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |
| `values`* | array | Option values or visible labels |

## `type`

Enter text into a field (replacing its value, unless `slowly`).

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |
| `text`* | string |  |
| `submit` | boolean | Press Enter afterwards |
| `slowly` | boolean | Type key by key (for pages that react to each key) |

## `upload_file`

Choose files for an <input type=file>. Files must be inside a directory the server allows (--allow-path).

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `target`* | string | A ref from the latest page_snapshot ("e12"), or a selector ("#id", "text=Sign in") |
| `paths`* | array |  |

## `validate_script` (read-only)

Check a nauto script (or a JSON workflow) without running it: its tasks and inputs, or the error with its line.

| Argument | Type | Meaning |
|---|---|---|
| `source`* | string |  |
| `format` | python / json |  |

## `wait_for` (read-only)

Wait for text, an element, a URL, or a fixed time.

| Argument | Type | Meaning |
|---|---|---|
| `session`* | string | The session's id or name, from browser_open |
| `text` | string or null | Wait until this text is visible |
| `target` | string or null | Wait for this element (ref or selector) |
| `state` | visible / hidden / attached / detached |  |
| `url` | string or null | Wait until the URL matches (* wildcards) |
| `seconds` | number or null | Just wait |
| `timeout` | number |  |
