"""The ``nauto`` command line.

Commands::

    nauto run FILE...        run a Python script's task, or JSON/XML/CSV workflows
    nauto validate FILE...   check scripts and workflows without running anything
    nauto new FILE.py        start a new script from a template
    nauto submit FILE.py     run a script on a nauto cluster
    nauto compile FILE       print a JSON/XML/CSV workflow as canonical JSON
    nauto actions [NAME]     list workflow actions, or describe one
    nauto mcp                browser sessions as tools for AI agents (``mcp`` extra)
    nauto serve / worker     the cluster gateway and workers (``cluster`` extra)
    nauto docs [NAME]        print a reference generated from the code (api, tools ...)
    nauto skills install     install the agent skills into .claude/skills/

A script that ends with ``nauto.main()`` takes the ``run`` options itself:
``python script.py --var name=Ada``.

Local runs show the browser unless ``--headless`` (it is hidden in CI and on Linux
without a display). Configuration precedence: built-in defaults < ``NAUTO_*`` environment
variables < flags. Exit codes: 0 success, 1 a job failed, 2 invalid input or
configuration, 130 interrupted.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final, get_args

from nauto import __version__
from nauto.core.config import RunnerConfig, local_config
from nauto.core.errors import ConfigError, InputError, NautoError, ParseError, ScriptError
from nauto.core.events import RunEvent
from nauto.core.results import JobResult, RunReport, Status
from nauto.core.specs import BrowserSpec
from nauto.engine.jobs import Job
from nauto.engine.runner import Runner
from nauto.logconfig import configure_logging
from nauto.scripting.analyze import analyze
from nauto.scripting.loader import choose_task, load_script
from nauto.scripting.local import task_jobs
from nauto.scripting.task import Task
from nauto.workflows.ir import (
    ACTIONS,
    ALIASES,
    Workflow,
    dump_workflow,
    templated_fields,
)
from nauto.workflows.parsers import Format, load, load_rows, read_text

__all__ = ["main", "run_script_tasks"]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INVALID: Final = 2
EXIT_INTERRUPTED: Final = 130

_FORMATS: Final = get_args(Format)
_PREVIEW: Final = 160


# ---------------------------------------------------------------- argument parsing
def _key_value(text: str) -> tuple[str, str]:
    name, sep, value = text.partition("=")
    if not sep or not name:
        raise argparse.ArgumentTypeError(f"expected NAME=VALUE, got {text!r}")
    return name.strip(), value


def _add_logging_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--log-level", default=None, help="debug, info, warning (default) or error")
    parser.add_argument("--log-format", choices=("text", "json"), default=None)


def _add_run_options(parser: argparse.ArgumentParser, *, script_only: bool = False) -> None:
    """Options shared by ``nauto run`` and scripts that call ``nauto.main()``."""
    parser.add_argument("--task", metavar="NAME", help="the task to run (when there are several)")
    parser.add_argument(
        "--var",
        action="append",
        type=_key_value,
        default=[],
        metavar="NAME=VALUE",
        help="set a task input (or workflow variable); repeatable",
    )
    parser.add_argument(
        "--secret",
        action="append",
        default=[],
        metavar="NAME",
        help="read secret NAME from the environment and mask it in all output",
    )
    parser.add_argument(
        "--data",
        type=Path,
        metavar="FILE",
        help="CSV/TSV/JSON rows: one run per row, the row's values as inputs",
    )
    if not script_only:
        parser.add_argument(
            "--chain",
            action="store_true",
            help="workflows: run all of them in one job (one browser session) per row",
        )
    parser.add_argument(
        "--fail-fast", action="store_true", help="stop starting jobs after a failure"
    )
    group = parser.add_argument_group("browser")
    group.add_argument(
        "--browser",
        action="append",
        type=_browser,
        default=[],
        metavar="NAME",
        help="chromium, chrome, msedge, firefox, webkit ...; repeat it to run everything in "
        "each browser",
    )
    group.add_argument("--channel", help="use an installed browser: chrome, msedge, ...")
    visibility = group.add_mutually_exclusive_group()
    visibility.add_argument("--headed", action="store_true", help="show the browser")
    visibility.add_argument("--headless", action="store_true", help="hide the browser")
    group.add_argument(
        "--slow-mo", type=float, metavar="MS", help="pause before each browser operation"
    )
    group.add_argument(
        "--no-sandbox",
        action="store_true",
        help="disable Chromium's sandbox (only inside an isolated container)",
    )
    group.add_argument("--proxy", metavar="URL", help="send browser traffic through a proxy")
    group.add_argument(
        "--storage-state",
        type=Path,
        metavar="FILE",
        help="start every run with the cookies and storage saved by Browser.save_state()",
    )
    group = parser.add_argument_group("scheduling")
    group.add_argument(
        "-j", "--concurrency", "--parallel", type=int, dest="concurrency", help="jobs at once (4)"
    )
    group.add_argument("--pods", type=int, help="browser processes (default: derived)")
    group.add_argument("--contexts-per-pod", type=int, help="jobs per browser process (default 4)")
    group.add_argument(
        "--retries",
        type=int,
        dest="job_retries",
        help="re-run a job after a browser crash (default 1)",
    )
    group = parser.add_argument_group("timeouts (seconds)")
    group.add_argument("--timeout", type=float, dest="step_timeout", help="per action (default 10)")
    group.add_argument("--navigation-timeout", type=float, help="per navigation (default 30)")
    group.add_argument("--job-timeout", type=float, help="per job (default 600)")
    group = parser.add_argument_group("network")
    group.add_argument("--allow-host", action="append", default=[], metavar="PATTERN")
    group.add_argument("--deny-host", action="append", default=[], metavar="PATTERN")
    group.add_argument("--block-private-networks", action="store_true")
    group.add_argument(
        "--block-resources", metavar="TYPES", help="skip loading e.g. image,font,media,stylesheet"
    )
    group = parser.add_argument_group("output")
    group.add_argument(
        "--artifacts",
        type=Path,
        default=None,
        metavar="DIR",
        help="screenshots, downloads and traces (default ./nauto-artifacts)",
    )
    group.add_argument(
        "--trace",
        choices=("off", "on", "retain-on-failure"),
        help="record a Playwright trace per job (open with: playwright show-trace FILE)",
    )
    group.add_argument("--report", type=Path, metavar="FILE", help="write a JSON report")
    group.add_argument("--junit", type=Path, metavar="FILE", help="write a JUnit XML report")
    group.add_argument("-q", "--quiet", action="store_true", help="only print the summary line")
    group.add_argument("-v", "--verbose", action="store_true", help="also print every step")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nauto",
        description="Browser automation in Python: run scripts locally or on a nauto cluster.",
    )
    parser.add_argument("--version", action="version", version=f"nauto {__version__}")
    _add_logging_options(parser)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run = commands.add_parser("run", help="run a Python script's task, or workflows")
    run.add_argument("files", nargs="+", type=Path, metavar="FILE")
    run.add_argument(
        "-f", "--format", choices=_FORMATS, help="workflow format (default: from extension)"
    )
    _add_run_options(run)

    validate = commands.add_parser("validate", help="check scripts and workflows")
    validate.add_argument("files", nargs="+", type=Path, metavar="FILE")
    validate.add_argument("-f", "--format", choices=_FORMATS)

    new = commands.add_parser("new", help="create a Python script from a template")
    new.add_argument("file", type=Path, metavar="FILE.py")
    new.add_argument("--force", action="store_true", help="overwrite an existing file")

    submit = commands.add_parser("submit", help="run a script on a nauto cluster")
    submit.add_argument("file", type=Path, metavar="FILE.py")
    submit.add_argument(
        "--server",
        default=os.environ.get("NAUTO_SERVER", "http://127.0.0.1:5000"),
        help="gateway URL (default: $NAUTO_SERVER or http://127.0.0.1:5000); the access "
        "token is read from $NAUTO_API_TOKEN",
    )
    submit.add_argument("--task", metavar="NAME", help="the task to run (when there are several)")
    submit.add_argument("--var", action="append", type=_key_value, default=[], metavar="NAME=VALUE")
    submit.add_argument("--data", type=Path, metavar="FILE", help="CSV/TSV/JSON rows")
    submit.add_argument(
        "--browser",
        action="append",
        default=[],
        metavar="NAME",
        help="run in this browser (repeat for several); default: the cluster's",
    )
    submit.add_argument("--detach", action="store_true", help="print the run id and return at once")

    compile_ = commands.add_parser("compile", help="print a workflow file as canonical JSON")
    compile_.add_argument("file", type=Path, metavar="FILE")
    compile_.add_argument("-f", "--format", choices=_FORMATS)

    actions = commands.add_parser("actions", help="list workflow actions or describe one")
    actions.add_argument("name", nargs="?", metavar="ACTION")

    mcp = commands.add_parser(
        "mcp", help="run the MCP server: browser sessions as tools for AI agents (nauto[mcp])"
    )
    mcp.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    mcp.add_argument("--host", default="127.0.0.1", help="HTTP transport: address to listen on")
    mcp.add_argument("--port", type=int, default=8931, help="HTTP transport: port")
    mcp.add_argument(
        "--token",
        default=os.environ.get("NAUTO_MCP_TOKEN"),
        help="HTTP transport: require 'Authorization: Bearer TOKEN' (default $NAUTO_MCP_TOKEN)",
    )
    mcp.add_argument("--browser", type=_browser, metavar="NAME", help="default browser")
    mcp.add_argument("--headed", action="store_true", help="show the browser windows")
    mcp.add_argument("--allow-code", action="store_true", help="enable run_script (Python)")
    mcp.add_argument(
        "--allow-evaluate", action="store_true", help="enable evaluate (page JavaScript)"
    )
    mcp.add_argument(
        "--allow-path",
        action="append",
        type=Path,
        default=[],
        metavar="DIR",
        help="a directory upload_file may read from; repeatable",
    )
    mcp.add_argument("--allow-host", action="append", default=[], metavar="PATTERN")
    mcp.add_argument("--deny-host", action="append", default=[], metavar="PATTERN")
    mcp.add_argument(
        "--block-private-networks",
        action="store_true",
        help="keep pages away from private and local addresses",
    )
    mcp.add_argument("--max-sessions", type=int, default=8)
    mcp.add_argument(
        "--idle-timeout", type=float, default=900, metavar="S", help="close idle sessions"
    )
    mcp.add_argument("--artifacts", type=Path, metavar="DIR", help="where screenshots go")

    serve = commands.add_parser(
        "serve", help="run the cluster gateway: API, live view, web UI (nauto[cluster])"
    )
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)

    commands.add_parser("worker", help="run a cluster worker (nauto[cluster])")

    docs = commands.add_parser(
        "docs", help="print a reference generated from the code (api, actions, tools ...)"
    )
    docs.add_argument(
        "name", nargs="?", metavar="NAME", help="the page to print; without it, list the pages"
    )
    docs.add_argument(
        "--write", action="store_true", help="source checkout: regenerate skills/ and llms.txt"
    )
    docs.add_argument(
        "--check", action="store_true", help="source checkout: fail if a generated file is stale"
    )

    skills = commands.add_parser("skills", help="list or install the agent skills")
    skill_commands = skills.add_subparsers(dest="skills_command", required=True, metavar="ACTION")
    skill_commands.add_parser("list", help="list the skills")
    skill_commands.add_parser("path", help="print the directory the skills are in")
    install = skill_commands.add_parser(
        "install", help="copy the skills to .claude/skills/ of a project or of your home"
    )
    install.add_argument("names", nargs="*", metavar="SKILL", help="only these skills")
    where = install.add_mutually_exclusive_group()
    where.add_argument(
        "--project",
        type=Path,
        metavar="DIR",
        help="install into DIR/.claude/skills (default: the current directory)",
    )
    where.add_argument("--user", action="store_true", help="install into ~/.claude/skills")
    where.add_argument("--dest", type=Path, metavar="DIR", help="install into DIR itself")
    install.add_argument(
        "--force", action="store_true", help="replace skill directories with other content"
    )
    return parser


# ---------------------------------------------------------------- helpers
def _is_script(path: Path) -> bool:
    return path.suffix.lower() == ".py"


def _load_all(files: Sequence[Path], fmt: Format | None) -> list[Workflow]:
    workflows: list[Workflow] = []
    for path in files:
        workflows.extend(load(path, format=fmt))
    names = [workflow.name for workflow in workflows]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ParseError(f"duplicate workflow name(s): {', '.join(duplicates)}")
    return workflows


def _browser(text: str) -> BrowserSpec:
    try:
        return BrowserSpec.parse(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _in_config(spec: BrowserSpec) -> bool:
    """Whether ``RunnerConfig.browser``/``channel`` can say this browser."""
    return spec.executable is None


def _matrix(jobs: list[Job], args: argparse.Namespace) -> list[Job]:
    """Every job in every ``--browser`` (jobs name their browser when there are several)."""
    specs: list[BrowserSpec] = args.browser
    if len(specs) > 1 or (specs and not _in_config(specs[0])):
        return Job.across(jobs, specs)
    return jobs


def _browsers(config: RunnerConfig, args: argparse.Namespace) -> str:
    specs = args.browser or [config.spec]
    return ", ".join(spec.name for spec in specs)


def _config(args: argparse.Namespace) -> RunnerConfig:
    overrides: dict[str, Any] = {
        key: getattr(args, key)
        for key in (
            "channel",
            "concurrency",
            "pods",
            "contexts_per_pod",
            "job_retries",
            "step_timeout",
            "navigation_timeout",
            "job_timeout",
            "block_resources",
            "slow_mo",
            "trace",
            "proxy",
            "storage_state",
        )
        if getattr(args, key, None) is not None
    }
    if len(args.browser) == 1 and _in_config(args.browser[0]):
        (spec,) = args.browser
        overrides["browser"], overrides["channel"] = spec.browser, spec.channel
        overrides["driver"] = spec.driver
    if args.headed:
        overrides["headless"] = False
    elif args.headless:
        overrides["headless"] = True
    if args.no_sandbox:
        overrides["chromium_sandbox"] = False
    if args.artifacts is not None:
        overrides["artifacts_dir"] = args.artifacts
    base = local_config()
    network = base.network.model_dump()
    if args.allow_host:
        network["allow_hosts"] = tuple(args.allow_host)
    if args.deny_host:
        network["deny_hosts"] = (*base.network.deny_hosts, *args.deny_host)
    if args.block_private_networks:
        network["block_private_networks"] = True
    overrides["network"] = network
    return local_config(**overrides)


def _secrets(names: Sequence[str]) -> dict[str, str]:
    secrets: dict[str, str] = {}
    for name in names:
        value = os.environ.get(name)
        if value is None:
            raise ConfigError(f"--secret {name}: environment variable {name} is not set")
        secrets[name] = value
    return secrets


def _symbol(status: Status) -> str:
    return {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP", "ignored": "WARN"}[status.value]


def _failure_reason(job: JobResult) -> str:
    for workflow in job.workflows:
        step = workflow.failed_step
        if step is not None:
            label = f" ({step.label})" if step.label else ""
            return f"{workflow.name} step {step.index} {step.action}{label}: {step.error}"
    return job.error or ""


def _preview(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= _PREVIEW else text[: _PREVIEW - 3] + "..."


def _print_report(
    report: RunReport, config: RunnerConfig, quiet: bool, *, live: bool = False
) -> None:
    if not quiet:
        width = max((len(job.name) for job in report.jobs), default=10)
        for job in report.jobs:
            line = f"{_symbol(job.status)}  {job.name:<{width}}  {job.duration_ms / 1000:6.2f}s"
            if job.status is not Status.PASSED:
                line += f"  {_failure_reason(job)}"
            elif job.value is not None:
                line += f"  -> {_preview(job.value)}"
            print(line)
            if not live:
                for output in job.outputs:
                    print(f"      > {output}")
    mode = "headless" if config.headless else "headed"
    print(
        f"{report.passed} passed, {report.failed} failed, {report.skipped} skipped "
        f"in {report.duration_ms / 1000:.2f}s (concurrency {config.concurrency}, "
        f"{config.pod_count} pod(s), {mode})"
    )


class _Console:
    """Prints logs (and with ``verbose`` every step) as jobs run."""

    def __init__(self, *, verbose: bool, quiet: bool) -> None:
        self.verbose = verbose
        self.quiet = quiet

    def __call__(self, event: RunEvent) -> None:
        if self.quiet:
            return
        data = event.data
        if event.kind == "log":
            level = str(data.get("level", "info"))
            prefix = "" if level == "info" else f"{level.upper()}: "
            lines = str(data.get("message", "")).splitlines() or [""]
            print(f"  [{event.job}] {prefix}{lines[0]}")
            for line in lines[1:]:
                print(f"  [{event.job}]   {line}")
        elif event.kind == "step_finished" and (self.verbose or data.get("status") == "failed"):
            status = "ok  " if data.get("status") == "passed" else "FAIL"
            label = f" {data['label']}" if data.get("label") else ""
            error = f": {data['error']}" if data.get("error") else ""
            print(
                f"  [{event.job}] {status} {data.get('action')}{label} "
                f"({data.get('duration_ms', 0):.0f} ms){error}"
            )
        elif event.kind == "artifact" and self.verbose:
            print(f"  [{event.job}] saved {data.get('type')} {data.get('name')}")


def write_junit(report: RunReport, path: Path) -> None:
    """Write ``report`` as JUnit XML (one test case per job)."""
    suite = ET.Element(
        "testsuite",
        name="nauto",
        tests=str(len(report.jobs)),
        failures=str(report.failed),
        skipped=str(report.skipped),
        time=f"{report.duration_ms / 1000:.3f}",
        timestamp=report.started_at.isoformat(),
    )
    for job in report.jobs:
        envs = sorted({w.env for w in job.workflows if w.env})
        case = ET.SubElement(
            suite,
            "testcase",
            classname=".".join(["nauto", *([job.browser] if job.browser else []), *envs]),
            name=job.name,
            time=f"{job.duration_ms / 1000:.3f}",
        )
        if job.browser:
            properties = ET.SubElement(case, "properties")
            ET.SubElement(properties, "property", name="browser", value=job.browser)
        if job.status is Status.FAILED:
            reason = _failure_reason(job)
            failure = ET.SubElement(case, "failure", message=reason[:500])
            failure.text = job.traceback or reason
        elif job.status is Status.SKIPPED:
            ET.SubElement(case, "skipped", message=job.error or "skipped")
        if job.outputs:
            ET.SubElement(case, "system-out").text = "\n".join(job.outputs)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def _write_reports(report: RunReport, args: argparse.Namespace) -> None:
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    if args.junit:
        write_junit(report, args.junit)


def _signature(params: Sequence[Any]) -> str:
    return ", ".join(
        param.name if param.default is None else f"{param.name}={param.default}" for param in params
    )


# ---------------------------------------------------------------- commands
def _run_task(task: Task[..., Any], args: argparse.Namespace) -> int:
    config = _config(args)
    rows = load_rows(args.data) if args.data else None
    jobs = task_jobs(task, rows, inputs=dict(args.var), secrets=_secrets(args.secret))
    jobs = _matrix(jobs, args)
    console = _Console(verbose=args.verbose, quiet=args.quiet)
    if not args.quiet:
        runs = f"{len(jobs)} runs" if len(jobs) > 1 else "1 run"
        print(f"nauto: {task.name} ({runs}, {_browsers(config, args)})")
    report = asyncio.run(Runner(config, on_event=console).run(jobs, fail_fast=args.fail_fast))
    _print_report(report, config, args.quiet, live=True)
    _write_reports(report, args)
    return EXIT_OK if report.ok else EXIT_FAILED


def _cmd_run(args: argparse.Namespace) -> int:
    scripts = [path for path in args.files if _is_script(path)]
    if scripts:
        if len(args.files) != 1:
            raise ConfigError("run one Python script at a time (without workflow files)")
        return _run_task(load_script(scripts[0]).task(args.task), args)
    if args.task:
        raise ConfigError("--task selects a task of a Python script")
    workflows = _load_all(args.files, args.format)
    config = _config(args)
    variables = dict(args.var)
    secrets = _secrets(args.secret)
    rows = load_rows(args.data) if args.data else [{}]
    jobs = Job.matrix(workflows, rows, chain=args.chain, variables=variables, secrets=secrets)
    jobs = _matrix(jobs, args)
    console = _Console(verbose=args.verbose, quiet=args.quiet)
    report = asyncio.run(Runner(config, on_event=console).run(jobs, fail_fast=args.fail_fast))
    _print_report(report, config, args.quiet, live=True)
    _write_reports(report, args)
    return EXIT_OK if report.ok else EXIT_FAILED


def _cmd_validate(args: argparse.Namespace) -> int:
    status = EXIT_OK
    for path in args.files:
        try:
            if _is_script(path):
                info = analyze(read_text(path), filename=str(path))
                tasks = ", ".join(f"{task.name}({_signature(task.params)})" for task in info.tasks)
                summary = f"{len(info.tasks)} task(s)" + (f": {tasks}" if tasks else "")
                print(f"OK      {path}: {summary}")
                continue
            workflows = load(path, format=args.format)
        except ParseError as exc:
            print(f"INVALID {exc}", file=sys.stderr)
            status = EXIT_INVALID
            continue
        steps = sum(len(workflow.steps) for workflow in workflows)
        names = ", ".join(workflow.name for workflow in workflows)
        print(f"OK      {path}: {len(workflows)} workflow(s) [{names}], {steps} step(s)")
    return status


_TEMPLATE: Final = '''"""Describe what this script does."""

import nauto


@nauto.task
def {name}(page: nauto.Page, url: str = "https://example.com") -> dict[str, object]:
    """Open a page and report its title and links."""
    page.goto(url)
    title = page.title()
    nauto.log(f"opened {{title!r}}")
    return {{"title": title, "links": page.links()}}


if __name__ == "__main__":
    nauto.main()
'''


def _cmd_new(args: argparse.Namespace) -> int:
    path: Path = args.file
    if not _is_script(path):
        raise ConfigError("scripts are Python files: give a name ending in .py")
    if path.exists() and not args.force:
        raise ConfigError(f"{path} exists (use --force to overwrite it)")
    name = re.sub(r"\W+", "_", path.stem).strip("_").lower() or "main"
    if name[0].isdigit():
        name = f"task_{name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_TEMPLATE.format(name=name), encoding="utf-8")
    print(f"created {path}: run it with  python {path}  or  nauto run {path}")
    return EXIT_OK


def _cmd_submit(args: argparse.Namespace) -> int:
    from nauto.client import submit_script

    return submit_script(
        args.file,
        server=args.server,
        task=args.task,
        inputs=dict(args.var),
        rows=load_rows(args.data) if args.data else None,
        browsers=args.browser,
        follow=not args.detach,
    )


def _cmd_compile(args: argparse.Namespace) -> int:
    if _is_script(args.file):
        raise ConfigError("Python scripts are not compiled to steps; check them with validate")
    workflows = load(args.file, format=args.format)
    document = {"workflows": [dump_workflow(workflow) for workflow in workflows]}
    print(json.dumps(document, indent=2, ensure_ascii=False))
    return EXIT_OK


def _cmd_mcp(args: argparse.Namespace) -> int:
    try:
        from nauto.mcp.server import ServerOptions, serve
    except ImportError as exc:
        raise ConfigError(
            f"the MCP server needs the 'mcp' extra ({exc.name} is missing)",
            hint="pip install 'nauto[mcp]'",
        ) from None
    from nauto.core.config import NetworkPolicy

    options = ServerOptions(
        browser=args.browser.name if args.browser else None,
        headed=args.headed,
        allow_code=args.allow_code,
        allow_evaluate=args.allow_evaluate,
        allow_paths=tuple(args.allow_path),
        network=NetworkPolicy(
            allow_hosts=tuple(args.allow_host),
            deny_hosts=tuple(args.deny_host),
            block_private_networks=args.block_private_networks,
        ),
        max_sessions=args.max_sessions,
        idle_timeout=args.idle_timeout or None,
        artifacts_dir=args.artifacts,
    )
    serve(options, transport=args.transport, host=args.host, port=args.port, token=args.token)
    return EXIT_OK


def _cmd_actions(args: argparse.Namespace) -> int:
    if args.name is None:
        width = max(len(name) for name in ACTIONS)
        for name, step_type in ACTIONS.items():
            summary = (step_type.__doc__ or "").strip().splitlines()[0]
            print(f"{name:<{width}}  {summary}")
        aliases = ", ".join(f"{alias} -> {target}" for alias, (target, _) in ALIASES.items())
        print(f"\naliases: {aliases}")
        return EXIT_OK
    name = ALIASES[args.name][0] if args.name in ALIASES else args.name
    found = ACTIONS.get(name)
    if found is None:
        print(f"unknown action '{args.name}'", file=sys.stderr)
        return EXIT_INVALID
    print(f"{name}: {(found.__doc__ or '').strip()}")
    positional = ", ".join(found.positional) or "none"
    print(f"positional: {positional}\n")
    templated = set(templated_fields(found))
    for field, info in found.model_fields.items():
        if field == "action":
            continue
        default = "required" if info.is_required() else f"default {info.default!r}"
        flag = " ${...}" if field in templated else ""
        print(f"  {field:<14} {default:<22}{info.description or ''}{flag}")
    return EXIT_OK


def _cmd_server(args: argparse.Namespace) -> int:
    import importlib.util

    needed = ["redis", "starlette", "uvicorn"] if args.command == "serve" else ["redis"]
    missing = [name for name in needed if importlib.util.find_spec(name) is None]
    if missing:  # pragma: no cover - depends on installed extras
        print(
            "the cluster needs the 'cluster' extra: pip install 'nauto[cluster]' "
            f"({', '.join(missing)} missing)",
            file=sys.stderr,
        )
        return EXIT_INVALID
    from nauto.cluster import cli as cluster_cli

    if args.command == "serve":
        return cluster_cli.serve(host=args.host, port=args.port)
    return cluster_cli.work()


def _cmd_docs(args: argparse.Namespace) -> int:
    from nauto import docgen

    if args.write or args.check:
        root = docgen.source_root()
        if root is None:
            print("--write and --check work in a nauto source checkout", file=sys.stderr)
            return EXIT_INVALID
        if args.check:
            stale = docgen.stale(root)
            for path in stale:
                print(f"stale: {path.relative_to(root).as_posix()}", file=sys.stderr)
            if stale:
                print("run: nauto docs --write", file=sys.stderr)
            return EXIT_FAILED if stale else EXIT_OK
        for path in docgen.write(root):
            print(f"wrote {path.relative_to(root).as_posix()}")
        return EXIT_OK
    if args.name is None:
        width = max(len(name) for name in docgen.PAGES)
        for name, page in docgen.PAGES.items():
            print(f"{name:<{width}}  {page.summary}")
        return EXIT_OK
    if args.name not in docgen.PAGES:
        print(f"unknown page {args.name!r}; one of: {', '.join(docgen.PAGES)}", file=sys.stderr)
        return EXIT_INVALID
    if args.name == "tools":
        import importlib.util

        if importlib.util.find_spec("mcp") is None:  # pragma: no cover - extras
            print("the tools page needs the 'mcp' extra: pip install 'nauto[mcp]'", file=sys.stderr)
            return EXIT_INVALID
    sys.stdout.write(docgen.PAGES[args.name].build())
    return EXIT_OK


def _cmd_skills(args: argparse.Namespace) -> int:
    from nauto import skills

    if args.skills_command == "path":
        print(skills.skills_dir())
        return EXIT_OK
    if args.skills_command == "list":
        for skill in skills.read_skills():
            print(f"{skill.name}: {skill.description}")
        return EXIT_OK
    if args.dest is not None:
        destination = args.dest
    elif args.user:
        destination = Path.home() / ".claude" / "skills"
    else:
        destination = (args.project or Path.cwd()) / ".claude" / "skills"
    for skill, state in skills.install(destination, args.names, force=args.force):
        print(f"{state:<9} {skill.name} -> {destination / skill.name}")
    return EXIT_OK


_COMMANDS: Final[dict[str, Callable[[argparse.Namespace], int]]] = {
    "run": _cmd_run,
    "validate": _cmd_validate,
    "new": _cmd_new,
    "submit": _cmd_submit,
    "compile": _cmd_compile,
    "actions": _cmd_actions,
    "mcp": _cmd_mcp,
    "serve": _cmd_server,
    "worker": _cmd_server,
    "docs": _cmd_docs,
    "skills": _cmd_skills,
}


def _prepare(args: argparse.Namespace) -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError):
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
    log_format = args.log_format or os.environ.get("NAUTO_LOG_FORMAT", "text")
    configure_logging(
        args.log_level or os.environ.get("NAUTO_LOG_LEVEL", "warning"),
        "json" if log_format == "json" else "text",
    )
    # Script logs reach the console through run events; do not print them twice.
    logging.getLogger("nauto.script").propagate = False


def _guarded(action: Callable[[], int]) -> int:
    try:
        return action()
    except (ParseError, ConfigError, InputError, ScriptError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        if exc.hint:
            print(f"hint: {exc.hint}", file=sys.stderr)
        return EXIT_INVALID
    except NautoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point of the ``nauto`` console script."""
    args = _parser().parse_args(argv)
    _prepare(args)
    return _guarded(lambda: _COMMANDS[args.command](args))


def run_script_tasks(tasks: Sequence[Task[..., Any]], argv: Sequence[str] | None = None) -> int:
    """The command line behind ``nauto.main()``: run one of ``tasks`` with ``run``'s
    options."""
    program = Path(sys.argv[0]).name or "script"
    parser = argparse.ArgumentParser(
        prog=program,
        description="Run this script's task with nauto (a browser window opens unless --headless).",
    )
    _add_logging_options(parser)
    _add_run_options(parser, script_only=True)
    args = parser.parse_args(argv)
    _prepare(args)

    def run() -> int:
        task = choose_task({task.name: task for task in tasks}, args.task, program)
        return _run_task(task, args)

    return _guarded(run)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
