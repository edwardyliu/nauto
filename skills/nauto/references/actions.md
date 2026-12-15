<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# Workflow actions

Steps of JSON, XML and CSV workflows and of the MCP `run_steps` tool. Every step
also takes `label`, `timeout` (seconds), `optional` (a failure does not fail the
workflow) and `retries`. Fields marked templated accept `${variable}`.
Workflows match the first element of a selector (scripts are strict).

## `goto`

Navigate to a URL (subject to the network policy).

| Field | Default | Meaning |
|---|---|---|
| `url` | required | Absolute URL to open. (templated) |
| `wait_until` | `'load'` | Navigation milestone to wait for: commit, domcontentloaded, load or networkidle. |

Positional (CSV columns, XML text): url.

## `reload`

Reload (refresh) the current page.

| Field | Default | Meaning |
|---|---|---|
| `wait_until` | `'load'` | Navigation milestone to wait for. |

## `back`

Go back one entry in the session history.

| Field | Default | Meaning |
|---|---|---|
| `wait_until` | `'load'` | Navigation milestone to wait for. |

## `forward`

Go forward one entry in the session history.

| Field | Default | Meaning |
|---|---|---|
| `wait_until` | `'load'` | Navigation milestone to wait for. |

## `click`

Click an element (left, right or middle button) or a page coordinate.

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to target. Omit to click at page coordinates `x`, `y`. (templated) |
| `x` | `None` | With a selector: offset from the element's top-left corner; otherwise a page coordinate. |
| `y` | `None` | Vertical counterpart of `x`. |
| `button` | `'left'` | Mouse button: left, right or middle. |
| `modifiers` | `()` | Keys held during the click, e.g. `Shift+Control`. |
| `click_count` | `1` | Number of clicks (2 = double, 3 = triple). |

Positional (CSV columns, XML text): selector.

## `double_click`

Double-click an element or a page coordinate.

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to target. Omit to click at page coordinates `x`, `y`. (templated) |
| `x` | `None` | With a selector: offset from the element's top-left corner; otherwise a page coordinate. |
| `y` | `None` | Vertical counterpart of `x`. |
| `button` | `'left'` | Mouse button: left, right or middle. |
| `modifiers` | `()` | Keys held during the click, e.g. `Shift+Control`. |

Positional (CSV columns, XML text): selector.

## `hover`

Move the mouse over an element.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element to hover. (templated) |
| `x` | `None` | Offset from the element's top-left corner (requires `y`). |
| `y` | `None` | Vertical offset (requires `x`). |
| `modifiers` | `()` | Keys held while hovering. |

Positional (CSV columns, XML text): selector.

## `mouse_move`

Move the mouse to page (viewport) coordinates.

| Field | Default | Meaning |
|---|---|---|
| `x` | required | Horizontal viewport coordinate. |
| `y` | required | Vertical viewport coordinate. |
| `steps` | `1` | Intermediate mousemove events to emit. |

Positional (CSV columns, XML text): x, y.

## `mouse_down`

Press a mouse button (over an element if given) without releasing it.

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to move over first; omit to press at the current position. (templated) |
| `button` | `'left'` | Mouse button. |

Positional (CSV columns, XML text): selector.

## `mouse_up`

Release a mouse button (over an element if given).

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to move over first; omit to release at the current position. (templated) |
| `button` | `'left'` | Mouse button. |

Positional (CSV columns, XML text): selector.

## `drag`

Drag an element by a pixel offset (press, move, release).

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element to drag (grabbed at its centre). (templated) |
| `dx` | required | Horizontal distance in pixels. |
| `dy` | required | Vertical distance in pixels. |
| `steps` | `10` | Intermediate mousemove events during the drag. |

Positional (CSV columns, XML text): selector, dx, dy.

## `drag_and_drop`

Drag one element onto another (fires HTML5 drag-and-drop events).

| Field | Default | Meaning |
|---|---|---|
| `source` | required | Element to drag. (templated) |
| `target` | required | Element to drop onto. (templated) |
| `steps` | `5` | Intermediate mousemove events during the drag. |

Positional (CSV columns, XML text): source, target.

## `scroll`

Scroll an element into view, or scroll the page with the mouse wheel.

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to scroll into view. (templated) |
| `dx` | `0` | Horizontal wheel delta in pixels. |
| `dy` | `0` | Vertical wheel delta in pixels. |

Positional (CSV columns, XML text): selector.

## `type`

Type text key by key (into an element if given, else the focused element).

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to type into; omit to type into whatever has focus. (templated) |
| `text` | required | Characters to type. (templated) |
| `delay` | `0` | Seconds between key presses. |

Positional (CSV columns, XML text): selector?, text.

## `fill`

Replace an input's value in one operation (fires `input`).

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Input, textarea or contenteditable element. (templated) |
| `value` | required | New value. (templated) |

Positional (CSV columns, XML text): selector, value.

## `clear`

Clear an input's value.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Input to clear. (templated) |

Positional (CSV columns, XML text): selector.

## `press`

Press a key or chord such as `Enter` or `Control+A`.

| Field | Default | Meaning |
|---|---|---|
| `selector` | `None` | Element to focus first; omit to press on the focused element. (templated) |
| `key` | required | Key name (`Enter`, `ArrowDown`, `a`) or chord (`Shift+Tab`). (templated) |

Positional (CSV columns, XML text): selector?, key.

## `key_down`

Hold a key down (pair with `key_up`).

| Field | Default | Meaning |
|---|---|---|
| `key` | required | Key name, e.g. `Shift`. (templated) |

Positional (CSV columns, XML text): key.

## `key_up`

Release a held key.

| Field | Default | Meaning |
|---|---|---|
| `key` | required | Key name, e.g. `Shift`. (templated) |

Positional (CSV columns, XML text): key.

## `select`

Choose an option of a `<select>` by value, visible text or index.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | The `<select>` element. (templated) |
| `value` | `None` | Option `value` attribute. (templated) |
| `text` | `None` | Visible option text (label). (templated) |
| `index` | `None` | Zero-based option index. |

Positional (CSV columns, XML text): selector, value.

## `check`

Check a checkbox or radio button.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Checkbox or radio element. (templated) |

Positional (CSV columns, XML text): selector.

## `uncheck`

Uncheck a checkbox.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Checkbox element. (templated) |

Positional (CSV columns, XML text): selector.

## `focus`

Focus an element.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element to focus. (templated) |

Positional (CSV columns, XML text): selector.

## `dispatch`

Dispatch a DOM event (`change`, `blur`, custom events, ...) on an element.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Event target. (templated) |
| `event` | required | Event type, e.g. `change` or `my-app:refresh`. |
| `init` | `None` | Event init properties (JSON object), e.g. `{"detail": "x", "bubbles": true}`. |

Positional (CSV columns, XML text): selector, event.

## `sleep`

Pause for a fixed number of seconds (prefer the condition-based waits).

| Field | Default | Meaning |
|---|---|---|
| `seconds` | required | Seconds to pause. |

Positional (CSV columns, XML text): seconds.

## `wait_for`

Wait until an element is attached, detached, visible or hidden.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element to watch. (templated) |
| `state` | `'visible'` | attached, detached, visible or hidden. |

Positional (CSV columns, XML text): selector, state.

## `wait_for_url`

Wait until the page URL matches a pattern (`*` matches any characters).

| Field | Default | Meaning |
|---|---|---|
| `url` | required | Exact URL or pattern with `*` wildcards. (templated) |
| `wait_until` | `'load'` | Navigation milestone to wait for once the URL matches. |

Positional (CSV columns, XML text): url.

## `wait_for_load_state`

Wait for a load state; `networkidle` waits for 500 ms without network traffic.

| Field | Default | Meaning |
|---|---|---|
| `state` | `'load'` | load, domcontentloaded or networkidle. |

Positional (CSV columns, XML text): state.

## `assert_visible`

Assert that an element becomes visible.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element expected to be visible. (templated) |

Positional (CSV columns, XML text): selector.

## `assert_hidden`

Assert that an element is hidden or absent.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element expected to be hidden. (templated) |

Positional (CSV columns, XML text): selector.

## `assert_text`

Assert an element's text (substring by default).

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element to read. (templated) |
| `text` | required | Expected text. (templated) |
| `exact` | `False` | Require the whole (whitespace-normalised) text to match. |

Positional (CSV columns, XML text): selector, text.

## `assert_value`

Assert an input's current value.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Input to read. (templated) |
| `value` | required | Expected value. (templated) |

Positional (CSV columns, XML text): selector, value.

## `assert_url`

Assert the page URL (`*` matches any characters).

| Field | Default | Meaning |
|---|---|---|
| `url` | required | Exact URL or pattern with `*` wildcards. (templated) |

Positional (CSV columns, XML text): url.

## `assert_title`

Assert the page title (substring by default).

| Field | Default | Meaning |
|---|---|---|
| `title` | required | Expected title. (templated) |
| `exact` | `False` | Require the whole title to match. |

Positional (CSV columns, XML text): title.

## `assert_count`

Assert how many elements match a selector.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Elements to count. (templated) |
| `count` | required | Expected number of matches. |

Positional (CSV columns, XML text): selector, count.

## `extract`

Read an element's text (or attribute) into a variable.

| Field | Default | Meaning |
|---|---|---|
| `selector` | required | Element(s) to read. (templated) |
| `into` | required | Variable that receives the value. |
| `attribute` | `None` | Read this attribute instead of the visible text. |
| `all` | `False` | Read every match and join the values with `separator`. |
| `separator` | `'; '` | Joiner used when `all` is true. |

Positional (CSV columns, XML text): selector, into.

## `log`

Write a message to the job's log and outputs (and optionally store it).

| Field | Default | Meaning |
|---|---|---|
| `message` | required | Message; may reference variables. (templated) |
| `level` | `'info'` | Severity shown in live logs: debug, info, warning or error (logging never fails a step). |
| `into` | `None` | Also store the rendered message in this variable. |

Positional (CSV columns, XML text): message.

## `set`

Set a variable for later steps.

| Field | Default | Meaning |
|---|---|---|
| `name` | required | Variable name. |
| `value` | required | Value; may reference other variables. (templated) |

Positional (CSV columns, XML text): name, value.

## `snapshot`

Save the page's HTML as an artifact.

| Field | Default | Meaning |
|---|---|---|
| `name` | `None` | Artifact name (sanitised); defaults to the page title. (templated) |

Positional (CSV columns, XML text): name.

## `screenshot`

Save a PNG screenshot of the page or one element as an artifact.

| Field | Default | Meaning |
|---|---|---|
| `name` | `None` | Artifact name (sanitised). (templated) |
| `selector` | `None` | Capture only this element. (templated) |
| `full_page` | `False` | Capture the full scrollable page. |

Positional (CSV columns, XML text): name.

## Aliases

| Alias | Action | Preset |
|---|---|---|
| `navigate` | `goto` |  |
| `refresh` | `reload` |  |
| `right_click` | `click` | button='right' |
| `context_click` | `click` | button='right' |
| `pause` | `sleep` |  |
| `wait_for_selector` | `wait_for` |  |
| `select_option` | `select` |  |
| `print` | `log` |  |
| `echo` | `log` |  |
| `warn` | `log` | level='warning' |
