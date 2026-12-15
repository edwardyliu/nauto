"""Reference pages generated from the code, for people and for AI agents.

Each page is Markdown built from what the installed nauto really offers: the Python API
with its signatures, the workflow actions, error codes, settings, browsers and their
capabilities, the command line and the MCP tools. ``nauto docs NAME`` prints one page;
in a source checkout ``nauto docs --write`` refreshes the copies under ``skills/`` and
``llms.txt``, and ``nauto docs --check`` (also a unit test) fails while one is stale, so
the references the agent skills point to cannot drift from the code.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import inspect
import itertools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import nauto
from nauto.api import expect as expect_module
from nauto.api import sync
from nauto.core import capabilities as capabilities_module
from nauto.core.capabilities import Capability
from nauto.core.config import NetworkPolicy, RunnerConfig
from nauto.core.errors import ErrorCode, NautoError
from nauto.workflows.ir import ACTIONS, ALIASES

__all__ = [
    "PAGES",
    "Page",
    "llms_txt",
    "render",
    "source_root",
    "stale",
    "write",
]

_HEADER: Final = (
    "<!-- Generated from the code by `nauto docs --write`; do not edit by hand. -->\n\n"
)


# ---------------------------------------------------------------- text helpers
def _inline(text: str) -> str:
    """reStructuredText inline markup as Markdown: ``x`` and :meth:`x` become `x`."""
    text = re.sub(r":[a-z]+:`~?(?:[\w.]+\.)?([^`]+)`", r"`\1`", text)
    return text.replace("``", "`")


def _summary(doc: str | None) -> str:
    """The first paragraph of a docstring, on one line."""
    if not doc:
        return ""
    paragraph = inspect.cleandoc(doc).split("\n\n", 1)[0]
    text = _inline(" ".join(line.strip() for line in paragraph.splitlines()))
    return text[:-2].rstrip() + "." if text.endswith("::") else text


def _annotation(value: Any) -> str:
    if value is inspect.Parameter.empty:
        return ""
    if isinstance(value, str):
        return value
    return getattr(value, "__name__", repr(value))


def _signature(function: Callable[..., Any]) -> str:
    """``(a: int, *, b: str = 'x') -> None`` without ``self`` and without quotes around
    postponed annotations."""
    signature = inspect.signature(function)
    shown: list[str] = []
    keyword_only = False
    positional_only = False
    for parameter in signature.parameters.values():
        if parameter.name == "self":
            continue
        if positional_only and parameter.kind is not parameter.POSITIONAL_ONLY:
            shown.append("/")
        positional_only = parameter.kind is parameter.POSITIONAL_ONLY
        text = parameter.name
        if parameter.kind is parameter.VAR_POSITIONAL:
            text, keyword_only = "*" + text, True
        elif parameter.kind is parameter.VAR_KEYWORD:
            text = "**" + text
        elif parameter.kind is parameter.KEYWORD_ONLY and not keyword_only:
            shown.append("*")
            keyword_only = True
        annotation = _annotation(parameter.annotation)
        if annotation:
            text += f": {annotation}"
        if parameter.default is not parameter.empty:
            text += f" = {parameter.default!r}"
        shown.append(text)
    if positional_only:
        shown.append("/")
    returned = _annotation(signature.return_annotation)
    return f"({', '.join(shown)})" + (f" -> {returned}" if returned else "")


def _table(header: Iterable[str], rows: Iterable[Iterable[str]]) -> list[str]:
    header = list(header)
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for row in rows:
        cells = [str(cell).replace("|", "\\|").replace("\n", " ") for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def _members(cls: type) -> list[str]:
    """One bullet per public property and method of a synchronous API class."""
    lines: list[str] = []
    seen: set[str] = set()
    for klass in cls.__mro__:
        if klass is object or klass.__module__ == "nauto.api.bridge":
            continue
        for name, value in vars(klass).items():
            if name.startswith("_") or name in seen:
                continue
            seen.add(name)
            if isinstance(value, property):
                getter = value.fget
                returned = (
                    _annotation(inspect.signature(getter).return_annotation) if getter else ""
                )
                kind = f" -> {returned}" if returned else ""
                lines.append(f"- `{name}`{kind} (property): {_summary(inspect.getdoc(value))}")
            elif inspect.isfunction(value):
                lines.append(f"- `{name}{_signature(value)}`: {_summary(inspect.getdoc(value))}")
    return lines


# ---------------------------------------------------------------- pages
_FUNCTIONS: Final[tuple[str, ...]] = (
    "task",
    "run",
    "main",
    "browser",
    "async_browser",
    "connect",
    "expect",
    "log",
    "secret",
    "each",
    "load_script",
    "load",
    "loads",
    "load_rows",
)


def api_page() -> str:
    """The Python API: the ``nauto`` functions, Page, Element, Frame, Browser, expect."""
    lines = [
        "# nauto Python API",
        "",
        "The synchronous API that tasks, tests and `nauto.browser()` use. The asynchronous",
        "classes (`nauto.AsyncPage` ...) have the same members as coroutines. Timeouts are",
        "seconds; `timeout=None` means the configured default (`step_timeout`, 10 s, or",
        "`navigation_timeout`, 30 s, for navigations).",
        "",
        'Selectors: CSS by default, plus `text=...`, `role=button[name="Save"]`, `id=...`,',
        "`xpath=...` or `//...`, `ref=e12` (from `page.snapshot()`), chained with ` >> `.",
        "In scripts and tests an action whose selector matches several elements fails with",
        "`AMBIGUOUS_LOCATOR`; narrow it, or pick one with `.first`, `.nth(i)` or",
        "`.filter(has_text=...)`.",
        "",
        "## Functions",
        "",
    ]
    for name in _FUNCTIONS:
        member = getattr(nauto, name)
        target = member.__call__ if name == "log" else member
        lines.append(f"- `nauto.{name}{_signature(target)}`: {_summary(inspect.getdoc(member))}")
    for name in ("warning", "error"):
        method = getattr(nauto.log, name)
        lines.append(
            f"- `nauto.log.{name}{_signature(method)}`: {_summary(inspect.getdoc(method))}"
        )
    lines.append("")
    for cls, access in (
        (sync.Page, "a task's or test's `page`; `browser.page`; `browser.new_page()`"),
        (sync.Element, '`page.find("selector")`, `page.get_by_role(...)`, `page.ref("e3")`'),
        (sync.Frame, '`page.frame("iframe#checkout")`'),
        (sync.Browser, "`page.browser`; `with nauto.browser() as browser:`"),
    ):
        lines += [f"## {cls.__name__}", "", f"Get one from {access}.", "", *_members(cls), ""]
    lines += [
        "## expect",
        "",
        "`nauto.expect(page_or_element)` returns assertions that retry until they hold or",
        "their timeout runs out, then raise `nauto.CheckError` (an `AssertionError`).",
        "",
    ]
    for assertions, what in (
        (expect_module.ElementAssertions, "an element"),
        (expect_module.PageAssertions, "a page"),
    ):
        lines.append(f"On {what}:")
        lines.append("")
        lines += [
            f"- `{name}{_signature(value)}`: {_summary(inspect.getdoc(value))}"
            for name, value in vars(assertions).items()
            if not name.startswith("_") and inspect.isfunction(value)
        ]
        lines.append("")
    lines += [
        "## Errors",
        "",
        "Every nauto error has `code`, `message`, `hint` and `details` (`to_dict()`); see",
        "[errors.md](errors.md) for the codes. Catch them as `nauto.<Name>`:",
        "",
    ]
    for error in _error_classes():
        lines.append(f"- `nauto.{error.__name__}`: {_summary(inspect.getdoc(error))}")
    lines.append("- `nauto.TaskCancelledError`: the run was cancelled; do not catch it.")
    return "\n".join(lines) + "\n"


def _error_classes() -> list[type[NautoError]]:
    return [
        value
        for name in sorted(nauto.__all__)
        if isinstance(value := getattr(nauto, name), type) and issubclass(value, NautoError)
    ]


def actions_page() -> str:
    """The declarative workflow actions (JSON, XML, CSV, and the MCP ``run_steps`` tool)."""
    lines = [
        "# Workflow actions",
        "",
        "Steps of JSON, XML and CSV workflows and of the MCP `run_steps` tool. Every step",
        "also takes `label`, `timeout` (seconds), `optional` (a failure does not fail the",
        "workflow) and `retries`. Fields marked templated accept `${variable}`.",
        "Workflows match the first element of a selector (scripts are strict).",
        "",
    ]
    common = {"action", "label", "timeout", "optional", "retries"}
    from nauto.workflows.ir import templated_fields

    for name, step_type in ACTIONS.items():
        templated = set(templated_fields(step_type))
        lines += [f"## `{name}`", "", _summary(step_type.__doc__), ""]
        rows = []
        for field, info in step_type.model_fields.items():
            if field in common:
                continue
            default = "required" if info.is_required() else f"`{info.default!r}`"
            notes = _inline(info.description or "")
            if field in templated:
                notes = (notes + " (templated)").strip()
            rows.append((f"`{field}`", default, notes))
        if rows:
            lines += [*_table(("Field", "Default", "Meaning"), rows), ""]
        positional = list(getattr(step_type, "positional", ()))
        if positional:
            lines += [f"Positional (CSV columns, XML text): {', '.join(positional)}.", ""]
    lines += ["## Aliases", ""]
    lines += _table(
        ("Alias", "Action", "Preset"),
        (
            (f"`{alias}`", f"`{target}`", ", ".join(f"{k}={v!r}" for k, v in preset.items()))
            for alias, (target, preset) in ALIASES.items()
        ),
    )
    return "\n".join(lines) + "\n"


# What each error code means and what to do about it. A test checks every code is here.
ERROR_GUIDE: Final[dict[str, tuple[str, str]]] = {
    ErrorCode.ERROR: ("An error without a more specific code.", "Read the message."),
    ErrorCode.INVALID_CONFIG: (
        "A setting, option or browser name is invalid.",
        "Fix the setting the message names; `nauto docs settings` lists them.",
    ),
    ErrorCode.PARSE_ERROR: (
        "A workflow or data file could not be read.",
        "Fix the file at the line the message gives; `nauto validate FILE` checks it.",
    ),
    ErrorCode.TEMPLATE_ERROR: (
        "A `${variable}` has no value.",
        "Pass it (`--var name=value`, a data column, `inputs=`) or give it a default.",
    ),
    ErrorCode.POLICY_BLOCKED: (
        "The network policy blocked a URL (private network, denied or unlisted host).",
        "Use an allowed URL, or change `NAUTO_NETWORK__*` if the block is wrong.",
    ),
    ErrorCode.BROWSER_LAUNCH_FAILED: (
        "The browser did not start.",
        "Read the hint; on Linux containers check `--shm-size` and sandbox settings.",
    ),
    ErrorCode.BROWSER_NOT_INSTALLED: (
        "The browser (or its WebDriver server) is not installed.",
        "Install what the hint names (`playwright install chromium`), or pick an installed "
        "browser (`chrome`, `msedge`, `firefox@webdriver`). Ask before downloading.",
    ),
    ErrorCode.BROWSER_CRASHED: (
        "The browser process died during the job.",
        "The runner retries the job (`job_retries`); repeated crashes mean too little memory.",
    ),
    ErrorCode.ACTION_FAILED: ("A browser action failed.", "Read the message and hint."),
    ErrorCode.ELEMENT_NOT_FOUND: (
        "Nothing matched the selector before the timeout.",
        "Check the selector against `page.snapshot()`; wait for the page state that shows "
        "the element; prefer role, label or test-id locators.",
    ),
    ErrorCode.ELEMENT_NOT_ACTIONABLE: (
        "The element exists but is hidden, disabled, moving or covered by another element.",
        "`details` names the covering element: close the overlay or dialog first, or wait "
        "for the element to be enabled. Use `force=True` only as a last resort.",
    ),
    ErrorCode.AMBIGUOUS_LOCATOR: (
        "The selector matched several elements where one is needed (scripts, tests).",
        "`details` lists the matches: make the selector specific, or use `.first`, "
        "`.nth(i)` or `.filter(has_text=...)`.",
    ),
    ErrorCode.NAVIGATION_FAILED: (
        "The page did not load (DNS, connection, TLS or HTTP failure).",
        "Check the URL and that the site is up; `ignore_https_errors` only for test sites.",
    ),
    ErrorCode.PAGE_CLOSED: (
        "The page or session was closed.",
        "Open a new page; a popup may have closed itself.",
    ),
    ErrorCode.TIMEOUT: (
        "A wait or action ran out of time.",
        "Wait for a condition that really happens; raise `timeout=` only for slow pages.",
    ),
    ErrorCode.CHECK_FAILED: (
        "An assertion (`expect`, `assert_*`) did not hold in time.",
        "The message shows expected and actual values: fix the test or report the bug.",
    ),
    ErrorCode.INVALID_INPUT: (
        "A task input or tool argument is invalid.",
        "Pass a value of the type the task declares.",
    ),
    ErrorCode.SCRIPT_ERROR: (
        "The script could not be loaded (syntax, imports, no task).",
        "`nauto validate FILE.py` shows the problem without running anything.",
    ),
    ErrorCode.TASK_FAILED: (
        "The task raised an exception that is not a nauto error.",
        "Read the traceback in the result.",
    ),
    ErrorCode.UNSUPPORTED: (
        "This browser's driver cannot do that (`details.capability`).",
        'Use another browser, or skip the test there: `@pytest.mark.requires("pdf")`. '
        "See browsers.md.",
    ),
    ErrorCode.SESSION_NOT_FOUND: (
        "No open session has that id or name (closed, idle-timed-out, or its worker died).",
        "Open a new session.",
    ),
    ErrorCode.SESSION_LIMIT: ("Too many open sessions.", "Close sessions you no longer need."),
    ErrorCode.SESSION_EXISTS: (
        "A session with that name is already open.",
        "Use it, or choose another name.",
    ),
}


def errors_page() -> str:
    """Every error code: which exception raises it, what it means, what to do."""
    classes: dict[str, list[str]] = {}
    for error in _error_classes():
        classes.setdefault(error.default_code, []).append(f"`{error.__name__}`")
    codes = [
        value
        for name, value in vars(ErrorCode).items()
        if not name.startswith("_") and isinstance(value, str)
    ]
    missing = [code for code in codes if code not in ERROR_GUIDE]
    if missing:
        raise RuntimeError(f"ERROR_GUIDE has no entry for {missing}")
    raised = {
        ErrorCode.ELEMENT_NOT_FOUND: "`ActionError`, `TimeoutError`",
        ErrorCode.ELEMENT_NOT_ACTIONABLE: "`ActionError`, `TimeoutError`",
        ErrorCode.AMBIGUOUS_LOCATOR: "`ActionError`",
        ErrorCode.NAVIGATION_FAILED: "`ActionError`",
        ErrorCode.PAGE_CLOSED: "`ActionError`",
        ErrorCode.BROWSER_NOT_INSTALLED: "`BrowserLaunchError`",
        ErrorCode.SESSION_LIMIT: "`SessionError`",
        ErrorCode.SESSION_EXISTS: "`SessionError`",
    }
    lines = [
        "# Error codes",
        "",
        "nauto errors carry a stable `code`, a one-line `message`, often a `hint`, and",
        "`details` (`error.to_dict()`; the MCP server returns this JSON). Act on the code",
        "rather than on the message text.",
        "",
        *_table(
            ("Code", "Raised as", "Meaning", "What to do"),
            (
                (
                    f"`{code}`",
                    raised.get(code) or ", ".join(classes.get(code, [])) or "-",
                    *ERROR_GUIDE[code],
                )
                for code in codes
            ),
        ),
    ]
    return "\n".join(lines) + "\n"


def _env(prefix: str, name: str) -> str:
    return f"`NAUTO_{prefix}{name.upper()}`"


def _default(info: Any) -> str:
    if info.is_required():
        return "required"
    value = info.get_default(call_default_factory=True)
    if type(value).__name__ == "SecretStr":
        return "(secret)"
    if isinstance(value, frozenset):
        value = sorted(value)
    if isinstance(value, NetworkPolicy):
        return "see below"
    return f"`{value!r}`"


def settings_page() -> str:
    """Runner settings (library, CLI, tests, MCP) and cluster settings."""
    lines = [
        "# Settings",
        "",
        "## Runner",
        "",
        "`nauto.RunnerConfig`: one field per setting, read from `NAUTO_*` environment",
        "variables. `nauto.run()` and `nauto.browser()` also take them as keywords",
        "(`slow_mo=200`); in pytest override the `nauto_config` fixture.",
        "",
        *_table(
            ("Setting", "Variable", "Default", "Meaning"),
            (
                (f"`{name}`", _env("", name), _default(info), _inline(info.description or ""))
                for name, info in RunnerConfig.model_fields.items()
                if name != "network"
            ),
        ),
        "",
        "### Network policy",
        "",
        *_table(
            ("Setting", "Variable", "Default", "Meaning"),
            (
                (
                    f"`network.{name}`",
                    _env("NETWORK__", name),
                    _default(info),
                    _inline(info.description or ""),
                )
                for name, info in NetworkPolicy.model_fields.items()
            ),
        ),
        "",
    ]
    try:
        from nauto.cluster.settings import ClusterSettings
    except ImportError:  # pragma: no cover - the cluster module needs only pydantic
        return "\n".join(lines)
    lines += [
        "## Cluster",
        "",
        "`nauto serve` (gateway) and `nauto worker` read these too (`nauto[cluster]`).",
        "",
        *_table(
            ("Setting", "Variable", "Default", "Meaning"),
            (
                (f"`{name}`", _env("", name), _default(info), _inline(info.description or ""))
                for name, info in ClusterSettings.model_fields.items()
            ),
        ),
    ]
    return "\n".join(lines) + "\n"


def _capability_notes() -> dict[str, str]:
    """The docstrings under each :class:`Capability` member (attribute docstrings)."""
    tree = ast.parse(inspect.getsource(capabilities_module))
    notes: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Capability":
            body = node.body
            for first, second in itertools.pairwise(body):
                if (
                    isinstance(first, ast.Assign)
                    and isinstance(first.targets[0], ast.Name)
                    and isinstance(second, ast.Expr)
                    and isinstance(second.value, ast.Constant)
                    and isinstance(second.value.value, str)
                ):
                    notes[first.targets[0].id] = _summary(second.value.value)
    return notes


def browsers_page() -> str:
    """Browser names, drivers, and what each can do."""
    from nauto.core.specs import _CHANNELS
    from nauto.drivers import capability_matrix

    notes = _capability_notes()
    lines = [
        "# Browsers",
        "",
        "A browser is named `NAME` or `NAME@DRIVER` (`--browser`, `browsers=[...]`,",
        "`NAUTO_BROWSER`, the MCP `browser_open` tool, cluster `browsers`).",
        "",
        *_table(
            ("Name", "What runs"),
            (
                ("`chromium`", "Playwright's Chromium (`playwright install chromium`)"),
                (
                    ", ".join(f"`{c}`" for c in _CHANNELS) + ", `edge`",
                    "Google Chrome or Microsoft Edge installed on the machine (no download)",
                ),
                ("`firefox`", "Playwright's Firefox build (`playwright install firefox`)"),
                ("`webkit`", "Playwright's WebKit, Safari's engine on any OS"),
                (
                    "`chromium:/path/to/exe`",
                    "Another Chromium-based browser (Opera, Brave); best effort",
                ),
                (
                    "`firefox@webdriver`",
                    "The installed Firefox over WebDriver BiDi (no geckodriver)",
                ),
                (
                    "`chrome@webdriver`, `msedge@webdriver`",
                    "Through `chromedriver` / `msedgedriver` on `PATH`",
                ),
                ("`safari`", "Safari through `safaridriver` (macOS only)"),
                ("`NAME@fake`", "An in-memory fake page, no browser (unit tests of nauto itself)"),
            ),
        ),
        "",
        "nauto never downloads browsers or drivers by itself; a missing one fails with",
        "`BROWSER_NOT_INSTALLED` and the command that installs it.",
        "",
        "## Capabilities",
        "",
        "Using a feature a browser's driver lacks raises `UNSUPPORTED`. In pytest, skip",
        'such tests with `@pytest.mark.requires("pdf")`; in code, test',
        "`nauto.Capability.PDF in browser.capabilities`.",
        "",
        *_table(
            ("Capability", "Meaning"),
            ((f"`{c.value}`", notes.get(c.name, "")) for c in Capability),
        ),
        "",
        capability_matrix().strip(),
    ]
    return "\n".join(lines) + "\n"


def cli_page() -> str:
    """Every ``nauto`` command and its options."""
    from nauto.cli import _parser

    parser = _parser()
    lines = [
        "# The nauto command line",
        "",
        "Exit codes: 0 success, 1 a job failed, 2 invalid input or configuration,",
        "130 interrupted. Settings also come from `NAUTO_*` variables (settings.md).",
        "",
    ]
    subparsers = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )
    helps = {choice.dest: choice.help for choice in subparsers._choices_actions}
    for name, command in subparsers.choices.items():
        lines += [f"## `nauto {name}`", "", _inline(helps.get(name) or ""), ""]
        rows = []
        for action in command._actions:
            if isinstance(action, argparse._HelpAction):
                continue
            if action.option_strings:
                flag = ", ".join(action.option_strings)
                if action.nargs != 0:
                    flag += f" {action.metavar or action.dest.upper()}"
            else:
                flag = action.metavar or action.dest.upper()
                if action.nargs in ("+", "*"):
                    flag += "..."
            text = action.help or ""
            if action.choices and not text:
                text = "one of " + ", ".join(map(str, action.choices))
            rows.append((f"`{flag}`", _inline(text)))
        if rows:
            lines += [*_table(("Argument", "Meaning"), rows), ""]
    lines += [
        "## `pytest` options (the nauto plugin)",
        "",
        "`--browser NAME` (repeatable), `--headed`, `--slow-mo MS`, `--base-url URL`,",
        "`--nauto-trace {off,on,retain-on-failure}`, `--nauto-artifacts DIR`.",
    ]
    return "\n".join(lines) + "\n"


async def _tools() -> list[Any]:
    import mcp

    from nauto.mcp.server import ServerOptions, build_server

    options = ServerOptions(
        config=RunnerConfig(driver="fake"), allow_code=True, allow_evaluate=True
    )
    async with mcp.Client(build_server(options)) as client:
        return list((await client.list_tools()).tools)


def tools_page() -> str:
    """The MCP server's tools with their arguments (``nauto[mcp]``)."""
    gated = {"run_script": "--allow-code", "evaluate": "--allow-evaluate"}
    lines = [
        "# MCP tools",
        "",
        "Tools of `nauto mcp` and of cluster sessions (which have no `run_script` or",
        "`evaluate`, and whose `upload_file` may read no files). Arguments marked * are",
        "required. `target` is a ref from the",
        "latest `page_snapshot` (`e12`) or a selector. Errors are JSON with `code`,",
        "`message`, `hint` and `details`.",
        "",
    ]
    for tool in sorted(asyncio.run(_tools()), key=lambda tool: tool.name):
        flags = []
        annotations = tool.annotations
        if annotations is not None and annotations.read_only_hint:
            flags.append("read-only")
        if tool.name in gated:
            flags.append(f"needs `{gated[tool.name]}`")
        suffix = f" ({', '.join(flags)})" if flags else ""
        lines += [f"## `{tool.name}`{suffix}", "", _summary(tool.description), ""]
        schema = tool.input_schema or {}
        required = set(schema.get("required", []))
        properties: dict[str, Any] = schema.get("properties", {})
        rows = []
        for name, prop in properties.items():
            kind = prop.get("type") or " or ".join(
                str(option.get("type", "?")) for option in prop.get("anyOf", [])
            )
            if "enum" in prop:
                kind = " / ".join(map(str, prop["enum"]))
            mark = "*" if name in required else ""
            rows.append((f"`{name}`{mark}", kind or "any", _inline(prop.get("description") or "")))
        if rows:
            lines += [*_table(("Argument", "Type", "Meaning"), rows), ""]
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------- registry
@dataclass(frozen=True)
class Page:
    """One generated reference page."""

    name: str
    path: str
    """Where the page lives in a source checkout, relative to the repository root."""
    summary: str
    build: Callable[[], str]


PAGES: Final[dict[str, Page]] = {
    page.name: page
    for page in (
        Page("api", "skills/nauto/references/api.md", "The Python API with signatures", api_page),
        Page(
            "actions",
            "skills/nauto/references/actions.md",
            "Workflow actions and fields",
            actions_page,
        ),
        Page(
            "errors", "skills/nauto/references/errors.md", "Error codes and what to do", errors_page
        ),
        Page(
            "settings",
            "skills/nauto/references/settings.md",
            "Runner and cluster settings",
            settings_page,
        ),
        Page("cli", "skills/nauto/references/cli.md", "Commands and options", cli_page),
        Page(
            "browsers",
            "skills/nauto-testing/references/browsers.md",
            "Browser names and capabilities",
            browsers_page,
        ),
        Page(
            "tools",
            "skills/nauto-browser-agent/references/tools.md",
            "MCP tools and arguments",
            tools_page,
        ),
    )
}


def render(name: str) -> str:
    """The page called ``name``, as it is written to its file."""
    return _HEADER + PAGES[name].build()


# The hand-written documents llms.txt lists, with a summary each.
_DOCUMENTS: Final = (
    ("README.md", "Overview, installation, the command line, settings, the cluster"),
    ("docs/SCRIPTING.md", "The scripting guide: writing tasks with the full Python API"),
    ("docs/TESTING.md", "Cross-browser tests with the pytest plugin"),
    ("docs/BROWSERS.md", "Browsers, drivers and the capability matrix"),
    ("docs/MCP.md", "The MCP server for AI agents"),
    ("docs/CLUSTER.md", "The cluster: gateway, workers, HTTP API"),
    ("docs/MIGRATING.md", "Moving from nauto 2 (and 1) to nauto 3"),
    ("docs/DESIGN.md", "Architecture and design decisions"),
    ("AGENTS.md", "How to work on this repository"),
)


def llms_txt(root: Path) -> str:
    """An index of the documentation, skills and generated references (llmstxt.org)."""
    from nauto.skills import read_skills

    lines = [
        "# nauto",
        "",
        "> Browser automation and cross-browser testing in plain Python (Chrome, Edge,",
        "> Firefox, Safari/WebKit, Opera), from a library to a distributed cluster, with an",
        "> MCP server so AI agents can drive browsers.",
        "",
        "## Docs",
        "",
        *(f"- [{path}]({path}): {summary}" for path, summary in _DOCUMENTS),
        "",
        "## Skills",
        "",
        *(
            f"- [skills/{skill.name}/SKILL.md](skills/{skill.name}/SKILL.md): "
            f"{skill.description.split('. ')[0].rstrip('.')}"
            for skill in read_skills(root / "skills")
        ),
        "",
        "## Reference (generated from the code)",
        "",
        *(f"- [{page.path}]({page.path}): {page.summary}" for page in PAGES.values()),
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- files
def source_root() -> Path | None:
    """The repository root when nauto runs from a source checkout, else ``None``."""
    root = Path(__file__).resolve().parents[2]
    if (root / "pyproject.toml").is_file() and (root / "skills").is_dir():
        return root
    return None


def _expected(root: Path) -> dict[Path, str]:
    files = {root / page.path: render(name) for name, page in PAGES.items()}
    files[root / "llms.txt"] = llms_txt(root)
    return files


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def stale(root: Path) -> list[Path]:
    """The generated files under ``root`` that differ from what the code produces."""
    return [path for path, text in _expected(root).items() if _read(path) != text]


def write(root: Path) -> list[Path]:
    """Regenerate the files under ``root``; returns those that changed."""
    changed = []
    for path, text in _expected(root).items():
        if _read(path) != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            changed.append(path)
    return changed
