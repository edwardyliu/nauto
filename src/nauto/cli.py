"""The ``nauto`` command line: the opinionated framework layer over the library.

Commands::

    nauto run FILE...        run workflows in parallel and report results
    nauto validate FILE...   parse and validate without running anything
    nauto compile FILE       print the compiled IR as canonical JSON
    nauto actions [NAME]     list actions, or describe one
    nauto serve / worker     the HTTP job service (requires the ``server`` extra)

Configuration precedence: built-in defaults < ``NAUTO_*`` environment variables < flags.
Exit codes: 0 success, 1 a job failed, 2 invalid input or configuration, 130 interrupted.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, get_args

from nauto import __version__
from nauto.config import RunnerConfig
from nauto.engine.runner import Runner
from nauto.errors import ConfigError, NautoError, ParseError
from nauto.ir import ACTIONS, ALIASES, Workflow, action_name, templated_fields
from nauto.jobs import Job
from nauto.log import configure_logging
from nauto.parsers import Format, load, load_rows
from nauto.results import JobResult, RunReport, Status

__all__ = ["main"]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INVALID: Final = 2
EXIT_INTERRUPTED: Final = 130

_FORMATS: Final = get_args(Format)


# ---------------------------------------------------------------- argument parsing
def _key_value(text: str) -> tuple[str, str]:
    name, sep, value = text.partition("=")
    if not sep or not name:
        raise argparse.ArgumentTypeError(f"expected NAME=VALUE, got {text!r}")
    return name.strip(), value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nauto",
        description="Parallel browser automation from DSL, JSON, XML or CSV workflows.",
    )
    parser.add_argument("--version", action="version", version=f"nauto {__version__}")
    parser.add_argument("--log-level", default=None, help="debug, info, warning (default) or error")
    parser.add_argument("--log-format", choices=("text", "json"), default=None)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run = commands.add_parser("run", help="run workflows in parallel")
    run.add_argument("files", nargs="+", type=Path, metavar="FILE")
    run.add_argument(
        "-f", "--format", choices=_FORMATS, help="input format (default: from extension)"
    )
    run.add_argument(
        "--var",
        action="append",
        type=_key_value,
        default=[],
        metavar="NAME=VALUE",
        help="set a variable (repeatable)",
    )
    run.add_argument(
        "--secret",
        action="append",
        default=[],
        metavar="NAME",
        help="read variable NAME from the environment and redact it from output",
    )
    run.add_argument(
        "--data",
        type=Path,
        metavar="FILE",
        help="CSV/TSV/JSON rows; each row's values become a job's variables",
    )
    run.add_argument(
        "--chain",
        action="store_true",
        help="run all workflows in one job (one shared browser session) per row",
    )
    run.add_argument("--fail-fast", action="store_true", help="stop starting jobs after a failure")
    group = run.add_argument_group("browser")
    group.add_argument("--browser", choices=("chromium", "firefox", "webkit"))
    group.add_argument("--channel", help="use an installed browser: chrome, msedge, ...")
    group.add_argument("--headed", action="store_true", help="show browser windows")
    group.add_argument(
        "--no-sandbox",
        action="store_true",
        help="disable Chromium's sandbox (only inside an isolated container)",
    )
    group = run.add_argument_group("scheduling")
    group.add_argument("-j", "--concurrency", type=int, help="jobs at once (default 4)")
    group.add_argument("--pods", type=int, help="browser processes (default: derived)")
    group.add_argument("--contexts-per-pod", type=int, help="jobs per browser process (default 4)")
    group.add_argument(
        "--retries",
        type=int,
        dest="job_retries",
        help="re-run a job after a browser crash (default 1)",
    )
    group = run.add_argument_group("timeouts (seconds)")
    group.add_argument("--timeout", type=float, dest="step_timeout", help="per step (default 10)")
    group.add_argument("--navigation-timeout", type=float, help="per navigation (default 30)")
    group.add_argument("--job-timeout", type=float, help="per job (default 600)")
    group = run.add_argument_group("network")
    group.add_argument("--allow-host", action="append", default=[], metavar="PATTERN")
    group.add_argument("--deny-host", action="append", default=[], metavar="PATTERN")
    group.add_argument("--block-private-networks", action="store_true")
    group.add_argument(
        "--block-resources", metavar="TYPES", help="skip loading e.g. image,font,media,stylesheet"
    )
    group = run.add_argument_group("output")
    group.add_argument(
        "--artifacts",
        type=Path,
        default=None,
        metavar="DIR",
        help="snapshot/screenshot directory (default ./nauto-artifacts)",
    )
    group.add_argument("--report", type=Path, metavar="FILE", help="write a JSON report")
    group.add_argument("--junit", type=Path, metavar="FILE", help="write a JUnit XML report")
    group.add_argument("-q", "--quiet", action="store_true", help="only print the summary line")

    validate = commands.add_parser("validate", help="parse and validate workflow files")
    validate.add_argument("files", nargs="+", type=Path, metavar="FILE")
    validate.add_argument("-f", "--format", choices=_FORMATS)

    compile_ = commands.add_parser("compile", help="print the compiled workflows as JSON")
    compile_.add_argument("file", type=Path, metavar="FILE")
    compile_.add_argument("-f", "--format", choices=_FORMATS)

    actions = commands.add_parser("actions", help="list actions or describe one")
    actions.add_argument("name", nargs="?", metavar="ACTION")

    serve = commands.add_parser("serve", help="run the HTTP job service (needs nauto[server])")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)

    worker = commands.add_parser("worker", help="run a queue worker (needs nauto[server])")
    worker.add_argument("--burst", action="store_true", help="exit when the queue is empty")
    return parser


# ---------------------------------------------------------------- helpers
def _load_all(files: Sequence[Path], fmt: Format | None) -> list[Workflow]:
    workflows: list[Workflow] = []
    for path in files:
        workflows.extend(load(path, format=fmt))
    names = [workflow.name for workflow in workflows]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ParseError(f"duplicate workflow name(s): {', '.join(duplicates)}")
    return workflows


def _config(args: argparse.Namespace) -> RunnerConfig:
    overrides: dict[str, Any] = {
        key: getattr(args, key)
        for key in (
            "browser",
            "channel",
            "concurrency",
            "pods",
            "contexts_per_pod",
            "job_retries",
            "step_timeout",
            "navigation_timeout",
            "job_timeout",
            "block_resources",
        )
        if getattr(args, key) is not None
    }
    if args.headed:
        overrides["headless"] = False
    if args.no_sandbox:
        overrides["chromium_sandbox"] = False
    overrides["artifacts_dir"] = args.artifacts or Path("nauto-artifacts")
    base = RunnerConfig.from_env()
    network = base.network.model_dump()
    if args.allow_host:
        network["allow_hosts"] = tuple(args.allow_host)
    if args.deny_host:
        network["deny_hosts"] = (*base.network.deny_hosts, *args.deny_host)
    if args.block_private_networks:
        network["block_private_networks"] = True
    overrides["network"] = network
    return RunnerConfig.from_env(**overrides)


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


def _print_report(report: RunReport, config: RunnerConfig, quiet: bool) -> None:
    if not quiet:
        width = max((len(job.name) for job in report.jobs), default=10)
        for job in report.jobs:
            line = f"{_symbol(job.status)}  {job.name:<{width}}  {job.duration_ms / 1000:6.2f}s"
            if job.status is not Status.PASSED:
                line += f"  {_failure_reason(job)}"
            print(line)
            for output in job.outputs:
                print(f"      > {output}")
    print(
        f"{report.passed} passed, {report.failed} failed, {report.skipped} skipped "
        f"in {report.duration_ms / 1000:.2f}s (concurrency {config.concurrency}, "
        f"{config.pod_count} pod(s))"
    )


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
            classname=".".join(["nauto", *envs]),
            name=job.name,
            time=f"{job.duration_ms / 1000:.3f}",
        )
        if job.status is Status.FAILED:
            reason = _failure_reason(job)
            failure = ET.SubElement(case, "failure", message=reason[:500])
            failure.text = reason
        elif job.status is Status.SKIPPED:
            ET.SubElement(case, "skipped", message=job.error or "skipped")
        if job.outputs:
            ET.SubElement(case, "system-out").text = "\n".join(job.outputs)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def dump_workflow(workflow: Workflow) -> dict[str, Any]:
    """Canonical JSON form of a workflow: defaults omitted, ``action`` always present."""
    data: dict[str, Any] = workflow.model_dump(
        mode="json", exclude_defaults=True, exclude={"steps"}
    )
    data["steps"] = [
        {
            "action": action_name(type(step)),
            **step.model_dump(mode="json", exclude_defaults=True, exclude={"action"}),
        }
        for step in workflow.steps
    ]
    return data


# ---------------------------------------------------------------- commands
def _cmd_run(args: argparse.Namespace) -> int:
    workflows = _load_all(args.files, args.format)
    config = _config(args)
    variables = dict(args.var)
    secrets = _secrets(args.secret)
    rows = load_rows(args.data) if args.data else [{}]
    jobs = Job.matrix(workflows, rows, chain=args.chain, variables=variables, secrets=secrets)
    report = asyncio.run(Runner(config).run(jobs, fail_fast=args.fail_fast))
    _print_report(report, config, args.quiet)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    if args.junit:
        write_junit(report, args.junit)
    return EXIT_OK if report.ok else EXIT_FAILED


def _cmd_validate(args: argparse.Namespace) -> int:
    status = EXIT_OK
    for path in args.files:
        try:
            workflows = load(path, format=args.format)
        except ParseError as exc:
            print(f"INVALID {exc}", file=sys.stderr)
            status = EXIT_INVALID
            continue
        steps = sum(len(workflow.steps) for workflow in workflows)
        names = ", ".join(workflow.name for workflow in workflows)
        print(f"OK      {path}: {len(workflows)} workflow(s) [{names}], {steps} step(s)")
    return status


def _cmd_compile(args: argparse.Namespace) -> int:
    workflows = load(args.file, format=args.format)
    document = {"workflows": [dump_workflow(workflow) for workflow in workflows]}
    print(json.dumps(document, indent=2, ensure_ascii=False))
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
    try:
        from nauto.server import cli as server_cli
    except ImportError as exc:  # pragma: no cover - depends on installed extras
        print(
            f"the job service needs the 'server' extra, e.g. pip install '.[server]' ({exc})",
            file=sys.stderr,
        )
        return EXIT_INVALID
    if args.command == "serve":
        return server_cli.serve(host=args.host, port=args.port)
    return server_cli.work(burst=args.burst)


_COMMANDS: Final = {
    "run": _cmd_run,
    "validate": _cmd_validate,
    "compile": _cmd_compile,
    "actions": _cmd_actions,
    "serve": _cmd_server,
    "worker": _cmd_server,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point of the ``nauto`` console script."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError):
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
    args = _parser().parse_args(argv)
    log_format = args.log_format or os.environ.get("NAUTO_LOG_FORMAT", "text")
    configure_logging(
        args.log_level or os.environ.get("NAUTO_LOG_LEVEL", "warning"),
        "json" if log_format == "json" else "text",
    )
    try:
        return _COMMANDS[args.command](args)
    except (ParseError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except NautoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
