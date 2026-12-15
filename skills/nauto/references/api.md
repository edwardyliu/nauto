<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->

# nauto Python API

The synchronous API that tasks, tests and `nauto.browser()` use. The asynchronous
classes (`nauto.AsyncPage` ...) have the same members as coroutines. Timeouts are
seconds; `timeout=None` means the configured default (`step_timeout`, 10 s, or
`navigation_timeout`, 30 s, for navigations).

Selectors: CSS by default, plus `text=...`, `role=button[name="Save"]`, `id=...`,
`xpath=...` or `//...`, `ref=e12` (from `page.snapshot()`), chained with ` >> `.
In scripts and tests an action whose selector matches several elements fails with
`AMBIGUOUS_LOCATOR`; narrow it, or pick one with `.first`, `.nth(i)` or
`.filter(has_text=...)`.

## Functions

- `nauto.task(function: Callable[P, R] | None = None, /, *, name: str | None = None, retries: int = 0, timeout: float | None = None) -> Task[P, R] | Callable[[Callable[P, R]], Task[P, R]]`: Mark a function as a task: `@nauto.task` or `@nauto.task(retries=2, timeout=120)`.
- `nauto.run(target: Task[..., Any] | Iterable[Job | Workflow], rows: Mapping[str, object] | Iterable[Mapping[str, object]] | None = None, /, *, inputs: Mapping[str, object] | None = None, parallel: int | None = None, headless: bool | None = None, fail_fast: bool = False, secrets: Mapping[str, str] | None = None, config: RunnerConfig | None = None, on_event: EventHandler | None = None, browsers: Sequence[BrowserSpec | str] | None = None, **settings: Any) -> RunReport`: Run a task (or workflows) locally, wait for everything and return the report.
- `nauto.main(argv: Sequence[str] | None = None, *, tasks: Iterable[Task[..., Any]] | None = None) -> NoReturn`: The command line of the script that calls it, so `python script.py` runs it.
- `nauto.browser(*, headless: bool | None = None, browser: BrowserName | None = None, channel: str | None = None, slow_mo: float | None = None, viewport: tuple[int, int] | str | None = None, storage_state: str | Path | None = None, artifacts_dir: str | Path | None = None, trace: TraceMode | None = None, config: RunnerConfig | None = None, record: bool = False, attach: str | None = None, **settings: Any) -> Iterator[Browser]`: Open a browser session (a fresh, isolated context with one page) and close it on exit.
- `nauto.async_browser(*, headless: bool | None = None, browser: BrowserName | None = None, channel: str | None = None, slow_mo: float | None = None, viewport: tuple[int, int] | str | None = None, storage_state: str | Path | None = None, artifacts_dir: str | Path | None = None, trace: TraceMode | None = None, config: RunnerConfig | None = None, record: bool = False, attach: str | None = None, **settings: Any) -> AsyncIterator[AsyncBrowser]`: Open a browser session for async code: `async with nauto.async_browser() as b:`.
- `nauto.connect(endpoint: str, *, browser: BrowserName = 'chromium', driver: str = 'playwright', record: bool = False, **settings: Any) -> contextlib.AbstractContextManager[Browser]`: A session in a browser that is already running, closed (but the browser left running) on exit.
- `nauto.expect(target: Page | Element | AsyncPage | AsyncElement) -> PageAssertions | ElementAssertions | AsyncPageAssertions | AsyncElementAssertions`: Assertions about `target` that retry until they hold (see the module docs).
- `nauto.log(message: object, *, level: Level = 'info') -> None`: Write to the job's log: `nauto.log("text")`, `nauto.log.warning("text")`.
- `nauto.secret(name: str, default: str | None = None) -> str`: Return secret `name` and mask its value in everything nauto reports.
- `nauto.each(selector: str, schema: Mapping[str, Any]) -> Each`: In `extract`, extract `schema` for every element matching `selector` (selectors in the schema are relative to that element).
- `nauto.load_script(path: str | Path, *, search_path: Sequence[Path] = (), script_dir_first: bool = True) -> LoadedScript`: Execute the script at `path` and collect its tasks.
- `nauto.load(path: str | Path, *, format: Format | None = None, limits: Limits = Limits(max_bytes=2097152, max_steps=10000, max_workflows=1000, max_rows=100000, max_depth=32)) -> list[Workflow]`: Parse a workflow file; the format is inferred from the extension unless given.
- `nauto.loads(data: str | bytes, *, format: Format, source: str = '<string>', name: str = 'workflow', limits: Limits = Limits(max_bytes=2097152, max_steps=10000, max_workflows=1000, max_rows=100000, max_depth=32)) -> list[Workflow]`: Parse a document held in memory.
- `nauto.load_rows(path: str | Path, *, limits: Limits = Limits(max_bytes=2097152, max_steps=10000, max_workflows=1000, max_rows=100000, max_depth=32)) -> list[dict[str, str]]`: Load data rows from a `.csv`, `.tsv` or `.json` file.
- `nauto.log.warning(message: object) -> None`: Log something unexpected that did not stop the task.
- `nauto.log.error(message: object) -> None`: Log a problem.

## Page

Get one from a task's or test's `page`; `browser.page`; `browser.new_page()`.

- `url` -> str (property): The page's current URL.
- `browser` -> Browser (property): The browser session (context) this page belongs to.
- `dialogs` -> list[str] (property): Messages of the dialogs (alert, confirm, prompt) the page has shown so far.
- `is_closed` -> bool (property): Whether the page has been closed.
- `title() -> str`: The page's title.
- `content() -> str`: The page's full HTML as it is now.
- `snapshot(*, max_lines: int = 2000) -> str`: An outline of what a person can see and use on the page, one element per line, each with a ref to act on it (`page.ref("e12").click()`).
- `ref(ref: str) -> Element`: The element a snapshot labelled `[ref=<ref>]`.
- `goto(url: str, *, wait_until: WaitUntil = 'load', timeout: float | None = None) -> None`: Open `url` and wait for it to load (`wait_until`: `load`, `domcontentloaded`, `networkidle` or `commit`). The URL must be allowed by the run's network policy. A relative URL (`/login`) is resolved against the run's `base_url`.
- `back(*, wait_until: WaitUntil = 'load', timeout: float | None = None) -> None`: Go back one entry in the tab's history.
- `forward(*, wait_until: WaitUntil = 'load', timeout: float | None = None) -> None`: Go forward one entry in the tab's history.
- `reload(*, wait_until: WaitUntil = 'load', timeout: float | None = None) -> None`: Reload the page.
- `wait_for_url(pattern: UrlPattern, *, wait_until: WaitUntil = 'load', timeout: float | None = None) -> None`: Wait until the URL matches `pattern` (`*` matches any characters, or a compiled regex), for example after a redirect or a client-side route change.
- `wait_for_load(state: LoadState = 'load', *, timeout: float | None = None) -> None`: Wait for a load state; `networkidle` waits until there has been no network traffic for half a second.
- `wait(seconds: float) -> None`: Pause for a fixed time. Prefer waiting for a condition (`wait_for`, `wait_for_url`, `wait_until`): it is faster and more reliable.
- `assert_url(pattern: UrlPattern, *, timeout: float | None = None) -> None`: Fail unless the URL matches `pattern` (`*` wildcards or a regex) in time.
- `assert_title(title: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None) -> None`: Fail unless the title contains `title` (equals it with `exact`, or matches a regex) in time.
- `press_key(key: str) -> None`: Press a key or chord on whatever has focus: `Enter`, `Escape`, `Control+Shift+P`.
- `type_text(text: str, *, delay: float = 0.03) -> None`: Type `text` into whatever has focus, key by key. Never logged.
- `key_down(key: str) -> None`: Hold a key down (release it with `key_up`).
- `key_up(key: str) -> None`: Release a key held with `key_down`.
- `mouse_move(x: float, y: float, *, steps: int = 1) -> None`: Move the mouse to viewport coordinates (`steps` intermediate moves).
- `mouse_down(*, button: MouseButton = 'left') -> None`: Press a mouse button where the mouse is.
- `mouse_up(*, button: MouseButton = 'left') -> None`: Release a mouse button.
- `mouse_click(x: float, y: float, *, button: MouseButton = 'left', count: int = 1, modifiers: Sequence[Modifier] = ()) -> None`: Click at viewport coordinates (`modifiers` are held during the click).
- `scroll_by(dx: float = 0, dy: float = 600) -> None`: Scroll with the mouse wheel by (`dx`, `dy`) pixels; positive `dy` scrolls down.
- `scroll_to_bottom(*, max_scrolls: int = 30, pause: float = 0.5) -> int`: Scroll down until the page stops growing (infinite-scroll lists) or after `max_scrolls` scrolls; returns how many scrolls loaded more content.
- `set_viewport(width: int, height: int) -> None`: Resize the viewport (CSS pixels), for responsive layouts.
- `screenshot(name: str = 'screenshot', *, selector: str | None = None, full_page: bool = False) -> Artifact`: Save a PNG of the viewport (the whole scrollable page with `full_page`, or one element with `selector`) as an artifact and return it (`.path` on disk).
- `pdf(name: str = 'page') -> Artifact`: Save the page as a PDF artifact (Chromium in headless mode only).
- `save_html(name: str | None = None) -> Artifact`: Save the page's current HTML as a `snapshot` artifact (named after the page title by default).
- `download(selector: str, *, name: str | None = None, timeout: float | None = None) -> Artifact`: Click the element matching `selector`, wait for the download it starts and save it as an artifact (named after the server's file name unless `name`).
- `evaluate(expression: str, arg: Any = None) -> Any`: Run JavaScript in the page and return its (JSON-serialisable) result: an expression (`"document.title"`) or a function (`"x => x * 2"`, given `arg`).
- `block(*resource_types: ResourceType) -> None`: Stop this page loading the given resource types (`image`, `font`, `media`, `stylesheet`, `script` ...) to make scraping faster.
- `block_urls(*patterns: UrlPattern) -> None`: Abort this page's requests to URLs matching any of `patterns` (`*` wildcards or regexes): ads, trackers, slow third parties.
- `mock(pattern: UrlPattern, *, json: Any = None, body: str | bytes | None = None, status: int = 200, headers: Mapping[str, str] | None = None, content_type: str | None = None) -> None`: Answer this page's requests to URLs matching `pattern` with a canned response (`json` data or a raw `body`) instead of the network.
- `set_headers(headers: Mapping[str, str]) -> None`: Send extra HTTP headers with every request this page makes.
- `fetch(url: str, *, method: str = 'GET', headers: Mapping[str, str] | None = None, json: Any = None, data: str | bytes | Mapping[str, str] | None = None, timeout: float | None = None) -> Response`: Make an HTTP request with the session's cookies (a JSON API behind a login, a file) and return the `Response`. `json` sends a JSON body; `data` a raw body or a form (dict). Redirects are followed; every URL must pass the network policy. A non-2xx status is returned, not raised.
- `capture_responses(pattern: UrlPattern) -> None`: Start keeping the responses this page receives from URLs matching `pattern` (for example the JSON its own scripts fetch); read them with `wait_for_response` or `responses`.
- `responses(pattern: UrlPattern | None = None) -> list[Response]`: The responses captured so far (optionally only those matching `pattern`).
- `wait_for_response(pattern: UrlPattern, *, timeout: float | None = None) -> Response`: Return the oldest captured response matching `pattern` that has not been returned before, waiting for one to arrive if needed. Call `capture_responses` before the action that triggers the request.
- `on_dialog(action: DialogAction = 'accept', *, text: str | None = None) -> None`: Choose how this page answers `alert`/`confirm`/`prompt` dialogs from now on: `accept` (with `text` typed into prompts) or `dismiss` (the default). Messages are logged and kept in `dialogs`.
- `bring_to_front() -> None`: Activate this tab.
- `close() -> None`: Close this tab.
- `find(selector: str) -> Element`: The element matching `selector`, as an element handle (`.first` or `.nth(i)` pick one when it matches several).
- `all(selector: str) -> list[Element]`: Every element matching `selector` right now, in document order (no waiting: wait for the content first if it loads late).
- `frame(selector: str) -> Frame`: The content of the `<iframe>` matching `selector`, with the same selector-based methods (`frame("#payment").fill("#card", ...)`).
- `get_by_text(text: str, *, exact: bool = False) -> Element`: The element whose text contains `text` (equals it with `exact`).
- `get_by_role(role: str, *, name: str | None = None, exact: bool = False) -> Element`: The element with an ARIA `role` (`button`, `link`, `textbox`, `checkbox`, `heading` ...) and optionally an accessible `name`.
- `get_by_label(text: str, *, exact: bool = False) -> Element`: The form control whose `<label>` (or `aria-label`) matches `text`.
- `get_by_placeholder(text: str, *, exact: bool = False) -> Element`: The input whose placeholder matches `text`.
- `get_by_test_id(test_id: str) -> Element`: The element with `data-testid="<test_id>"`.
- `click(selector: str, *, button: MouseButton = 'left', count: int = 1, modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, force: bool = False, timeout: float | None = None) -> None`: Click the element matching `selector` once it is visible, stable and enabled. `button` may be `right` or `middle`; `count=2` double-clicks; `modifiers` holds keys down (`["Shift"]`); `position` is an (x, y) offset inside the element; `force` skips the actionability checks.
- `double_click(selector: str, *, button: MouseButton = 'left', modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, timeout: float | None = None) -> None`: Double-click an element.
- `right_click(selector: str, *, timeout: float | None = None) -> None`: Right-click an element (opens its context menu).
- `hover(selector: str, *, modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, timeout: float | None = None) -> None`: Move the mouse over an element (reveals hover menus and tooltips).
- `fill(selector: str, value: str, *, timeout: float | None = None) -> None`: Replace the value of an input, text area or editable element in one go (fires `input`/`change`). The value is never logged.
- `type(selector: str, text: str, *, delay: float = 0.03, timeout: float | None = None) -> None`: Type `text` into an element key by key (`delay` seconds between keys), for pages that react to each keystroke (autocomplete, masks). Never logged.
- `press(selector: str, key: str, *, timeout: float | None = None) -> None`: Focus an element and press a key or chord: `Enter`, `Tab`, `Escape`, `Control+A`, `Shift+ArrowDown`.
- `clear(selector: str, *, timeout: float | None = None) -> None`: Empty an input or text area.
- `check(selector: str, *, timeout: float | None = None) -> None`: Check a checkbox or select a radio button.
- `uncheck(selector: str, *, timeout: float | None = None) -> None`: Uncheck a checkbox.
- `set_checked(selector: str, checked: bool, *, timeout: float | None = None) -> None`: Check (`True`) or uncheck (`False`) a checkbox.
- `select(selector: str, value: str | Sequence[str] | None = None, *, label: str | Sequence[str] | None = None, index: int | Sequence[int] | None = None, timeout: float | None = None) -> list[str]`: Choose option(s) of a `<select>` by `value`, visible `label` or `index`; returns the selected values (several for `<select multiple>`).
- `upload(selector: str, files: str | Path | Sequence[str | Path], *, timeout: float | None = None) -> None`: Choose the file(s) of an `<input type=file>`; an empty list clears it.
- `focus(selector: str, *, timeout: float | None = None) -> None`: Focus an element.
- `blur(selector: str, *, timeout: float | None = None) -> None`: Remove focus from an element.
- `scroll_into_view(selector: str, *, timeout: float | None = None) -> None`: Scroll until an element is in view.
- `drag_to(source: str, target: str, *, steps: int = 5, timeout: float | None = None) -> None`: Drag the element matching `source` onto the one matching `target`.
- `drag_by(selector: str, dx: float, dy: float, *, steps: int = 5, timeout: float | None = None) -> None`: Drag the element matching `selector` by (`dx`, `dy`) pixels with the mouse (sliders, resizable panels).
- `dispatch(selector: str, event: str, detail: Any = None, *, init: Mapping[str, Any] | None = None, timeout: float | None = None) -> None`: Fire a DOM event on an element: standard events get their proper class and `init` fields; other names become a `CustomEvent` carrying `detail`.
- `fill_form(fields: Mapping[str, FormValue], *, submit: str | None = None, timeout: float | None = None) -> None`: Fill several form fields at once, keyed by selector, choosing the right action for each control: text for inputs, `True`/`False` for checkboxes and radio buttons, option values for `<select>`, paths for file inputs. Then click `submit` if given. Values are never logged.
- `wait_for(selector: str, state: ElementState = 'visible', *, timeout: float | None = None) -> None`: Wait until an element matching `selector` is `visible` (default), `hidden`, `attached` or `detached` (the first match, when there are several).
- `wait_for_text(text: str, *, timeout: float | None = None) -> None`: Wait until `text` is visible somewhere.
- `text(selector: str, *, timeout: float | None = None) -> str`: The visible text of the element matching `selector`, trimmed. Waits for the element to exist.
- `texts(selector: str) -> list[str]`: The visible text of every element matching `selector` (no waiting; an empty list when nothing matches).
- `html(selector: str, *, timeout: float | None = None) -> str`: The inner HTML of the element matching `selector`.
- `attr(selector: str, name: str, *, timeout: float | None = None) -> str | None`: An attribute of the element matching `selector`, or `None`.
- `attrs(selector: str, name: str) -> list[str | None]`: An attribute of every element matching `selector` (no waiting).
- `value(selector: str, *, timeout: float | None = None) -> str`: The current value of an input, text area or select.
- `count(selector: str) -> int`: How many elements match `selector` right now (no waiting).
- `exists(selector: str, *, timeout: float = 0) -> bool`: Whether an element matching `selector` is in the page. With `timeout`, wait up to that many seconds for one to appear.
- `is_visible(selector: str, *, timeout: float = 0) -> bool`: Whether an element matching `selector` is visible (the first match); with `timeout`, wait up to that many seconds for it to become visible.
- `is_enabled(selector: str, *, timeout: float | None = None) -> bool`: Whether the element matching `selector` is enabled.
- `is_checked(selector: str, *, timeout: float | None = None) -> bool`: Whether a checkbox or radio button is checked.
- `table(selector: str = 'table', *, timeout: float | None = None) -> list[dict[str, str]]`: Read an HTML table as a list of rows keyed by the header cells (the first row). Empty or repeated headers become `column_3`, `price_2` and so on.
- `table_rows(selector: str = 'table', *, timeout: float | None = None) -> list[list[str]]`: Read an HTML table as a list of rows, each a list of cell texts.
- `links(selector: str = 'a') -> list[dict[str, str]]`: Every link matching `selector` as `{"text": ..., "url": ...}` with absolute URLs (no waiting).
- `extract(schema: Mapping[str, Any]) -> dict[str, Any]`: Extract structured data in one call. Each value of `schema` is:
- `assert_visible(selector: str, *, timeout: float | None = None) -> None`: Fail unless an element matching `selector` becomes visible in time.
- `assert_hidden(selector: str, *, timeout: float | None = None) -> None`: Fail unless the element is hidden or absent in time.
- `assert_text(selector: str, text: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None) -> None`: Fail unless the element's text contains `text` (equals it with `exact`, or matches a compiled regex) in time. Retries until the timeout.
- `assert_value(selector: str, value: str | re.Pattern[str], *, timeout: float | None = None) -> None`: Fail unless an input's value equals `value` (or matches a regex) in time.
- `assert_checked(selector: str, checked: bool = True, *, timeout: float | None = None) -> None`: Fail unless a checkbox is checked (unchecked with `checked=False`) in time.
- `assert_count(selector: str, count: int, *, timeout: float | None = None) -> None`: Fail unless exactly `count` elements match `selector` in time.

## Element

Get one from `page.find("selector")`, `page.get_by_role(...)`, `page.ref("e3")`.

- `locator` -> Locator (property): The `Locator` this element is found with.
- `first` -> Element (property): The first element this one's selector matches.
- `last` -> Element (property): The last element this one's selector matches.
- `nth(index: int) -> Element`: The `index`-th element this one's selector matches (`0` is the first, `-1` the last).
- `filter(*, has_text: str) -> Element`: Only the matches whose text contains `has_text`.
- `find(selector: str) -> Element`: The element matching `selector` inside this element.
- `all(selector: str) -> list[Element]`: Every element matching `selector` inside this element right now.
- `count(selector: str) -> int`: How many elements inside this element match `selector` (no waiting).
- `texts(selector: str) -> list[str]`: The visible text of every element matching `selector` inside this one.
- `extract(schema: Mapping[str, Any]) -> dict[str, Any]`: Extract structured data from inside this element; see `extract`.
- `text(*, timeout: float | None = None) -> str`: The element's visible text (`innerText`), trimmed; waits for it to exist.
- `html(*, timeout: float | None = None) -> str`: The element's inner HTML.
- `attr(name: str, *, timeout: float | None = None) -> str | None`: An attribute's value, or `None` if the element does not have it.
- `value(*, timeout: float | None = None) -> str`: The current value of an `<input>`, `<textarea>` or `<select>`.
- `exists(*, timeout: float = 0) -> bool`: Whether the element is in the page; with `timeout`, waits up to that long.
- `is_visible(*, timeout: float = 0) -> bool`: Whether the element is visible; with `timeout`, waits up to that long.
- `is_enabled(*, timeout: float | None = None) -> bool`: Whether the element is enabled (waits for it to exist).
- `is_checked(*, timeout: float | None = None) -> bool`: Whether a checkbox or radio button is checked (waits for it to exist).
- `box(*, timeout: float | None = None) -> dict[str, float] | None`: The element's position and size (`x`, `y`, `width`, `height` in CSS pixels), or `None` if it is not visible.
- `evaluate(expression: str, arg: Any = None) -> Any`: Run a JavaScript function with the element as its first argument and return the (JSON-serialisable) result: `element.evaluate("e => e.dataset.id")`.
- `click(*, button: MouseButton = 'left', count: int = 1, modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, force: bool = False, timeout: float | None = None) -> None`: Click the element (`count=2` double-clicks; `position` is relative to its top-left corner; `force` skips the actionability checks).
- `double_click(*, button: MouseButton = 'left', modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, timeout: float | None = None) -> None`: Double-click the element.
- `right_click(*, timeout: float | None = None) -> None`: Right-click the element (opens its context menu).
- `hover(*, modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, timeout: float | None = None) -> None`: Move the mouse over the element (`position` is relative to its top-left corner).
- `fill(value: str, *, timeout: float | None = None) -> None`: Replace the value of an input, text area or editable element in one go.
- `type(text: str, *, delay: float = 0.03, timeout: float | None = None) -> None`: Type `text` key by key, like a person (`delay` seconds between keys), for pages that react to each keystroke. The text is never logged.
- `press(key: str, *, timeout: float | None = None) -> None`: Focus the element and press a key or chord: `Enter`, `Tab`, `Control+A`, `Shift+ArrowDown`, `Meta+V`.
- `clear(*, timeout: float | None = None) -> None`: Empty an input or text area.
- `check(*, timeout: float | None = None) -> None`: Check a checkbox or select a radio button.
- `uncheck(*, timeout: float | None = None) -> None`: Uncheck a checkbox.
- `set_checked(checked: bool, *, timeout: float | None = None) -> None`: Check or uncheck a checkbox.
- `select(value: str | Sequence[str] | None = None, *, label: str | Sequence[str] | None = None, index: int | Sequence[int] | None = None, timeout: float | None = None) -> list[str]`: Choose options of a `<select>` by value, visible `label` or `index`; returns the selected values.
- `upload(files: str | Path | Sequence[str | Path], *, timeout: float | None = None) -> None`: Set the file(s) of an `<input type=file>`; an empty list clears it.
- `focus(*, timeout: float | None = None) -> None`: Focus the element.
- `blur(*, timeout: float | None = None) -> None`: Remove focus from the element.
- `scroll_into_view(*, timeout: float | None = None) -> None`: Scroll the page (and any scrollable parents) until the element is visible.
- `drag_to(target: Element | str, *, steps: int = 5, timeout: float | None = None) -> None`: Drag this element onto `target` (an element or a selector), firing mouse and HTML5 drag-and-drop events.
- `drag_by(dx: float, dy: float, *, steps: int = 5, timeout: float | None = None) -> None`: Press the mouse on the element's centre, move it by (`dx`, `dy`) pixels in `steps` moves and release it (sliders, resizable panels, canvas drawing).
- `dispatch(event: str, detail: Any = None, *, init: Mapping[str, Any] | None = None, timeout: float | None = None) -> None`: Fire a DOM event on the element. Standard events (`change`, `input`, `click`, `keydown` ...) get their proper class and the fields of `init`; any other name is sent as a `CustomEvent` whose `detail` is `detail` (any JSON-serialisable value).
- `wait_for(state: ElementState = 'visible', *, timeout: float | None = None) -> None`: Wait until the element is `visible` (default), `hidden`, `attached` (in the page) or `detached` (gone).
- `screenshot(name: str = 'element', *, timeout: float | None = None) -> Artifact`: Save a PNG of just this element as an artifact.
- `assert_visible(*, timeout: float | None = None) -> None`: Fail unless the element becomes visible within the timeout.
- `assert_hidden(*, timeout: float | None = None) -> None`: Fail unless the element is hidden or absent within the timeout.
- `assert_text(text: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None) -> None`: Fail unless the element's text contains `text` (equals it with `exact`, or matches a regex) within the timeout.
- `assert_value(value: str | re.Pattern[str], *, timeout: float | None = None) -> None`: Fail unless the input's value equals `value` (or matches a regex).
- `assert_checked(checked: bool = True, *, timeout: float | None = None) -> None`: Fail unless the checkbox is checked (or unchecked with `checked=False`).
- `assert_count(count: int, *, timeout: float | None = None) -> None`: Fail unless this element's selector matches exactly `count` elements in time.

## Frame

Get one from `page.frame("iframe#checkout")`.

- `find(selector: str) -> Element`: The element matching `selector`, as an element handle (`.first` or `.nth(i)` pick one when it matches several).
- `all(selector: str) -> list[Element]`: Every element matching `selector` right now, in document order (no waiting: wait for the content first if it loads late).
- `frame(selector: str) -> Frame`: The content of the `<iframe>` matching `selector`, with the same selector-based methods (`frame("#payment").fill("#card", ...)`).
- `get_by_text(text: str, *, exact: bool = False) -> Element`: The element whose text contains `text` (equals it with `exact`).
- `get_by_role(role: str, *, name: str | None = None, exact: bool = False) -> Element`: The element with an ARIA `role` (`button`, `link`, `textbox`, `checkbox`, `heading` ...) and optionally an accessible `name`.
- `get_by_label(text: str, *, exact: bool = False) -> Element`: The form control whose `<label>` (or `aria-label`) matches `text`.
- `get_by_placeholder(text: str, *, exact: bool = False) -> Element`: The input whose placeholder matches `text`.
- `get_by_test_id(test_id: str) -> Element`: The element with `data-testid="<test_id>"`.
- `click(selector: str, *, button: MouseButton = 'left', count: int = 1, modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, force: bool = False, timeout: float | None = None) -> None`: Click the element matching `selector` once it is visible, stable and enabled. `button` may be `right` or `middle`; `count=2` double-clicks; `modifiers` holds keys down (`["Shift"]`); `position` is an (x, y) offset inside the element; `force` skips the actionability checks.
- `double_click(selector: str, *, button: MouseButton = 'left', modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, timeout: float | None = None) -> None`: Double-click an element.
- `right_click(selector: str, *, timeout: float | None = None) -> None`: Right-click an element (opens its context menu).
- `hover(selector: str, *, modifiers: Sequence[Modifier] = (), position: tuple[float, float] | None = None, timeout: float | None = None) -> None`: Move the mouse over an element (reveals hover menus and tooltips).
- `fill(selector: str, value: str, *, timeout: float | None = None) -> None`: Replace the value of an input, text area or editable element in one go (fires `input`/`change`). The value is never logged.
- `type(selector: str, text: str, *, delay: float = 0.03, timeout: float | None = None) -> None`: Type `text` into an element key by key (`delay` seconds between keys), for pages that react to each keystroke (autocomplete, masks). Never logged.
- `press(selector: str, key: str, *, timeout: float | None = None) -> None`: Focus an element and press a key or chord: `Enter`, `Tab`, `Escape`, `Control+A`, `Shift+ArrowDown`.
- `clear(selector: str, *, timeout: float | None = None) -> None`: Empty an input or text area.
- `check(selector: str, *, timeout: float | None = None) -> None`: Check a checkbox or select a radio button.
- `uncheck(selector: str, *, timeout: float | None = None) -> None`: Uncheck a checkbox.
- `set_checked(selector: str, checked: bool, *, timeout: float | None = None) -> None`: Check (`True`) or uncheck (`False`) a checkbox.
- `select(selector: str, value: str | Sequence[str] | None = None, *, label: str | Sequence[str] | None = None, index: int | Sequence[int] | None = None, timeout: float | None = None) -> list[str]`: Choose option(s) of a `<select>` by `value`, visible `label` or `index`; returns the selected values (several for `<select multiple>`).
- `upload(selector: str, files: str | Path | Sequence[str | Path], *, timeout: float | None = None) -> None`: Choose the file(s) of an `<input type=file>`; an empty list clears it.
- `focus(selector: str, *, timeout: float | None = None) -> None`: Focus an element.
- `blur(selector: str, *, timeout: float | None = None) -> None`: Remove focus from an element.
- `scroll_into_view(selector: str, *, timeout: float | None = None) -> None`: Scroll until an element is in view.
- `drag_to(source: str, target: str, *, steps: int = 5, timeout: float | None = None) -> None`: Drag the element matching `source` onto the one matching `target`.
- `drag_by(selector: str, dx: float, dy: float, *, steps: int = 5, timeout: float | None = None) -> None`: Drag the element matching `selector` by (`dx`, `dy`) pixels with the mouse (sliders, resizable panels).
- `dispatch(selector: str, event: str, detail: Any = None, *, init: Mapping[str, Any] | None = None, timeout: float | None = None) -> None`: Fire a DOM event on an element: standard events get their proper class and `init` fields; other names become a `CustomEvent` carrying `detail`.
- `fill_form(fields: Mapping[str, FormValue], *, submit: str | None = None, timeout: float | None = None) -> None`: Fill several form fields at once, keyed by selector, choosing the right action for each control: text for inputs, `True`/`False` for checkboxes and radio buttons, option values for `<select>`, paths for file inputs. Then click `submit` if given. Values are never logged.
- `wait_for(selector: str, state: ElementState = 'visible', *, timeout: float | None = None) -> None`: Wait until an element matching `selector` is `visible` (default), `hidden`, `attached` or `detached` (the first match, when there are several).
- `wait_for_text(text: str, *, timeout: float | None = None) -> None`: Wait until `text` is visible somewhere.
- `text(selector: str, *, timeout: float | None = None) -> str`: The visible text of the element matching `selector`, trimmed. Waits for the element to exist.
- `texts(selector: str) -> list[str]`: The visible text of every element matching `selector` (no waiting; an empty list when nothing matches).
- `html(selector: str, *, timeout: float | None = None) -> str`: The inner HTML of the element matching `selector`.
- `attr(selector: str, name: str, *, timeout: float | None = None) -> str | None`: An attribute of the element matching `selector`, or `None`.
- `attrs(selector: str, name: str) -> list[str | None]`: An attribute of every element matching `selector` (no waiting).
- `value(selector: str, *, timeout: float | None = None) -> str`: The current value of an input, text area or select.
- `count(selector: str) -> int`: How many elements match `selector` right now (no waiting).
- `exists(selector: str, *, timeout: float = 0) -> bool`: Whether an element matching `selector` is in the page. With `timeout`, wait up to that many seconds for one to appear.
- `is_visible(selector: str, *, timeout: float = 0) -> bool`: Whether an element matching `selector` is visible (the first match); with `timeout`, wait up to that many seconds for it to become visible.
- `is_enabled(selector: str, *, timeout: float | None = None) -> bool`: Whether the element matching `selector` is enabled.
- `is_checked(selector: str, *, timeout: float | None = None) -> bool`: Whether a checkbox or radio button is checked.
- `table(selector: str = 'table', *, timeout: float | None = None) -> list[dict[str, str]]`: Read an HTML table as a list of rows keyed by the header cells (the first row). Empty or repeated headers become `column_3`, `price_2` and so on.
- `table_rows(selector: str = 'table', *, timeout: float | None = None) -> list[list[str]]`: Read an HTML table as a list of rows, each a list of cell texts.
- `links(selector: str = 'a') -> list[dict[str, str]]`: Every link matching `selector` as `{"text": ..., "url": ...}` with absolute URLs (no waiting).
- `extract(schema: Mapping[str, Any]) -> dict[str, Any]`: Extract structured data in one call. Each value of `schema` is:
- `assert_visible(selector: str, *, timeout: float | None = None) -> None`: Fail unless an element matching `selector` becomes visible in time.
- `assert_hidden(selector: str, *, timeout: float | None = None) -> None`: Fail unless the element is hidden or absent in time.
- `assert_text(selector: str, text: str | re.Pattern[str], *, exact: bool = False, timeout: float | None = None) -> None`: Fail unless the element's text contains `text` (equals it with `exact`, or matches a compiled regex) in time. Retries until the timeout.
- `assert_value(selector: str, value: str | re.Pattern[str], *, timeout: float | None = None) -> None`: Fail unless an input's value equals `value` (or matches a regex) in time.
- `assert_checked(selector: str, checked: bool = True, *, timeout: float | None = None) -> None`: Fail unless a checkbox is checked (unchecked with `checked=False`) in time.
- `assert_count(selector: str, count: int, *, timeout: float | None = None) -> None`: Fail unless exactly `count` elements match `selector` in time.

## Browser

Get one from `page.browser`; `with nauto.browser() as browser:`.

- `page` -> Page (property): The session's first open page (the one a task receives).
- `pages` -> list[Page] (property): Every open page of the session, oldest first.
- `recording` -> bool (property): Whether this session records its actions (for `export`).
- `start_recording() -> None`: Record every successful action from now on, for `export`.
- `export(format: ExportFormat = 'python', *, name: str = 'recorded') -> str`: The actions recorded so far as a nauto task (`python`), a pytest test (`pytest`) or a JSON workflow (`json`). Elements found by snapshot ref are written with durable locators; secrets appear as `***`.
- `capabilities` -> Capabilities (property): What this session's browser driver can do (`Capability.PDF in browser.capabilities`).
- `new_page() -> Page`: Open a new tab in this session (sharing its cookies and storage).
- `next_page(*, timeout: float | None = None) -> Page`: Wait for a page the site opens (a popup, a `target=_blank` link) and return it, loaded. Pages opened before the call are returned first, oldest first.
- `cookies(urls: str | Sequence[str] | None = None) -> list[dict[str, Any]]`: The session's cookies (only those for `urls` if given).
- `add_cookies(cookies: Sequence[Mapping[str, Any]]) -> None`: Add cookies: each needs `name`, `value` and either `url` or `domain` plus `path`.
- `clear_cookies() -> None`: Delete every cookie of the session.
- `save_state(path: str | Path) -> Path`: Save the session's cookies and local storage to a JSON file, to start later runs signed in (`storage_state` option). The file holds credentials: keep it private.
- `set_headers(headers: Mapping[str, str]) -> None`: Send extra HTTP headers with every request of the session.
- `set_offline(offline: bool = True) -> None`: Simulate losing (or regaining) the network connection.
- `grant_permissions(permissions: Sequence[str], *, origin: str | None = None) -> None`: Grant browser permissions such as `geolocation`, `notifications` or `clipboard-read` (for `origin` only if given).
- `set_geolocation(latitude: float, longitude: float, *, accuracy: float = 0) -> None`: Pretend to be at a location (also grant the `geolocation` permission).
- `add_init_script(script: str) -> None`: Run JavaScript in every page of the session before the page's own scripts.

## expect

`nauto.expect(page_or_element)` returns assertions that retry until they hold or
their timeout runs out, then raise `nauto.CheckError` (an `AssertionError`).

On an element:

- `to_be_visible(*, timeout: float | None = None) -> None`: The element (the first match) becomes visible.
- `to_be_hidden(*, timeout: float | None = None) -> None`: The element is hidden or absent.
- `to_have_text(text: TextPattern, *, timeout: float | None = None) -> None`: The element's text equals `text` (whitespace trimmed) or matches a regex.
- `to_contain_text(text: TextPattern, *, timeout: float | None = None) -> None`: The element's text contains `text` (or a regex matches part of it).
- `to_have_value(value: TextPattern, *, timeout: float | None = None) -> None`: The input's value equals `value` (or matches a regex).
- `to_be_checked(checked: bool = True, *, timeout: float | None = None) -> None`: The checkbox or radio button is checked (unchecked with `checked=False`).
- `to_have_count(count: int, *, timeout: float | None = None) -> None`: The element's selector matches exactly `count` elements.

On a page:

- `to_have_url(pattern: UrlPattern, *, timeout: float | None = None) -> None`: The URL matches `pattern` (`*` wildcards, or a regex).
- `to_have_title(title: TextPattern, *, timeout: float | None = None) -> None`: The title equals `title` (or matches a regex).
- `to_contain_title(title: str, *, timeout: float | None = None) -> None`: The title contains `title`.

## Errors

Every nauto error has `code`, `message`, `hint` and `details` (`to_dict()`); see
[errors.md](errors.md) for the codes. Catch them as `nauto.<Name>`:

- `nauto.ActionError`: A browser action failed: the element never became actionable, a navigation failed, the page closed, ...
- `nauto.BrowserCrashedError`: The browser pod hosting a job disconnected while the job was running.
- `nauto.BrowserLaunchError`: A browser pod could not be started (code `BROWSER_NOT_INSTALLED` when the browser is missing).
- `nauto.CheckError`: An `assert_*` check was still false when its timeout ran out.
- `nauto.ConfigError`: Invalid runner, server or CLI configuration.
- `nauto.InputError`: A task input is missing, unknown, or cannot be converted to the parameter's type.
- `nauto.NautoError`: Base class for all nauto errors.
- `nauto.ParseError`: A workflow document could not be parsed or failed validation.
- `nauto.PolicyViolationError`: A URL was blocked by the configured `NetworkPolicy`.
- `nauto.ScriptError`: A Python script could not be loaded, or has no task to run.
- `nauto.SessionError`: A browser session cannot be used: no such session (`SESSION_NOT_FOUND`), too many are open (`SESSION_LIMIT`), or the name is taken (`SESSION_EXISTS`).
- `nauto.TaskFailedError`: Raised by `value` when the task run failed.
- `nauto.TemplateError`: A `${variable}` reference could not be resolved.
- `nauto.TimeoutError`: A browser action or wait did not finish within its timeout.
- `nauto.UnsupportedError`: The browser driver in use cannot do this. `details` names the missing `capability`, the `driver` and `browser`.
- `nauto.TaskCancelledError`: the run was cancelled; do not catch it.
