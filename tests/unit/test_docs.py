"""Keep README.md, the guides, AGENTS.md and the agent skills in step with the code."""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

import pytest

import nauto
from nauto.api import _generate
from nauto.cli import _parser
from nauto.cluster.settings import ClusterSettings
from nauto.core.config import NetworkPolicy, RunnerConfig
from nauto.workflows.ir import ACTIONS, ALIASES
from tests.unit.apicheck import problems

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
SCRIPTING = (ROOT / "docs" / "SCRIPTING.md").read_text(encoding="utf-8")
EXAMPLE = re.compile(r"<!-- example: (?P<path>[^ ]+) -->\n```[a-z]*\n(?P<body>.*?)```", re.S)
PYTHON_BLOCK = re.compile(r"```python\n(?P<body>.*?)```", re.S)
# Every document whose Python examples and command-line flags are checked.
DOCUMENTS: dict[str, str] = {
    path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
    for path in (
        ROOT / "README.md",
        ROOT / "AGENTS.md",
        *sorted(
            path
            for path in (ROOT / "docs").glob("*.md")
            if path.name not in {"DESIGN.md", "V3-ARCHITECTURE.md"}  # design history and plans
        ),
        *sorted((ROOT / "skills").glob("*/SKILL.md")),
    )
}
BLOCKS = [
    pytest.param(match["body"], id=f"{name}-{number}")
    for name, text in DOCUMENTS.items()
    for number, match in enumerate(PYTHON_BLOCK.finditer(text), start=1)
]
FOREIGN_FLAGS = frozenset(
    {
        "--add-host",
        "--all-extras",
        "--build",
        "--count",
        "--directory",
        "--dns",
        "--group",
        "--init",
        "--junitxml",
        "--locked",
        "--rm",
        "--scale",
        "--shm-size",
        "--strict",
        "--with-deps",
    }
)

# Options of nauto 2 that the migration guide says are gone.
REMOVED_FLAGS = frozenset({"--burst"})


# ---------------------------------------------------------------- README
def test_embedded_examples_match_the_files() -> None:
    blocks = list(EXAMPLE.finditer(README))
    assert len(blocks) >= 5
    for block in blocks:
        path = ROOT / block["path"]
        assert block["body"] == path.read_text(encoding="utf-8"), f"{path} differs from README"


@pytest.mark.parametrize("action", sorted(ACTIONS))
def test_every_action_is_in_the_reference(action: str) -> None:
    assert f"| `{action}` |" in README


def test_every_alias_is_documented() -> None:
    for alias in ALIASES:
        assert f"`{alias}`" in README


def test_every_setting_is_documented() -> None:
    for name in RunnerConfig.model_fields:
        if name != "network":
            assert f"`NAUTO_{name.upper()}`" in README, name
    for name in NetworkPolicy.model_fields:
        assert f"`NAUTO_NETWORK__{name.upper()}`" in README, name
    cluster = (ROOT / "docs" / "CLUSTER.md").read_text(encoding="utf-8")
    for name in ClusterSettings.model_fields:
        assert f"`NAUTO_{name.upper()}`" in README, name
        assert f"| `{name}` | `NAUTO_{name.upper()}` |" in cluster, name


# ---------------------------------------------------------------- examples in both documents
def test_there_are_examples() -> None:
    assert len(BLOCKS) >= 30


@pytest.mark.parametrize("body", BLOCKS)
def test_python_examples_parse(body: str) -> None:
    ast.parse(body)


@pytest.mark.parametrize("body", BLOCKS)
def test_examples_only_use_api_that_exists(body: str) -> None:
    assert not problems(body)


def test_the_api_check_catches_mistakes() -> None:
    wrong = (
        "page.goto('/', wait='load')\n"
        "page.find('.a').filter(text='x').click()\n"
        "expect(page.find('#r')).to_have_txt('x')\n"
        "nauto.run(task, headles=True)\n"
        "browser.page.clik('#a')\n"
    )
    assert problems(wrong) == [
        "Element.filter() takes no keyword 'text'",
        "Page.clik does not exist",
        "Page.goto() takes no keyword 'wait'",
        "expect(...).to_have_txt does not exist",
    ]
    assert problems("nauto.run(task, headless=True, slow_mo=100)") == []


# ---------------------------------------------------------------- docs/SCRIPTING.md
@pytest.mark.parametrize(("async_name", "sync_name"), list(_generate.CLASSES.items()))
def test_the_guide_documents_every_method(async_name: str, sync_name: str) -> None:
    from nauto.api import aio

    names = [name for name, _ in _generate._members(getattr(aio, async_name))]
    if sync_name == "Page":
        names.append("wait_until")
    missing = [name for name in names if f"`{name}`" not in SCRIPTING]
    assert not missing, f"{sync_name} methods missing from the guide's reference: {missing}"


def test_the_guide_lists_the_nauto_functions() -> None:
    for name in ("task", "log", "secret", "each", "run", "main", "browser", "async_browser"):
        assert f"`nauto.{name}" in SCRIPTING, name


def test_documented_command_line_options_exist() -> None:
    known: set[str] = set()
    parsers = [_parser()]
    while parsers:
        parser = parsers.pop()
        for action in parser._actions:
            known.update(action.option_strings)
            if isinstance(action, argparse._SubParsersAction):
                parsers.extend(action.choices.values())
    plugin = (ROOT / "src" / "nauto" / "testing" / "plugin.py").read_text(encoding="utf-8")
    known.update(re.findall(r'addoption\(\s*"(--[a-z-]+)"', plugin))  # the pytest plugin's
    for name, text in DOCUMENTS.items():
        for flag in set(re.findall(r"(?<![\w-])--[a-z][a-z-]*[a-z]", text)):
            removed = name == "docs/MIGRATING.md" and flag in REMOVED_FLAGS
            assert flag in known or flag in FOREIGN_FLAGS or removed, (
                f"{name}: {flag} is not a nauto option"
            )


def test_the_conversion_table_matches_the_code() -> None:
    @nauto.task
    def typed(page: object, flag: bool, count: int, tags: list[str], when: str | None) -> None:
        return None

    assert typed.bind({"flag": "on", "count": "42", "tags": "a, b", "when": "null"}) == {
        "flag": True,
        "count": 42,
        "tags": ["a", "b"],
        "when": None,
    }
    for word in ("`true`/`false`", "`yes`/`no`", "`on`/`off`", "`1`/`0`"):
        assert word in SCRIPTING


def test_the_capability_matrix_is_current() -> None:
    from nauto.drivers import capability_matrix

    browsers = (ROOT / "docs" / "BROWSERS.md").read_text(encoding="utf-8")
    section = browsers.split("<!-- capabilities -->\n", 1)[1].split("<!-- /capabilities -->")[0]
    assert section == capability_matrix(), (
        "run: python -c 'from nauto.drivers import capability_matrix; print(capability_matrix())'"
    )


# ---------------------------------------------------------------- the documentation site
API_PAGES = sorted((ROOT / "docs" / "api").glob("*.rst"))
DOCUMENTED = re.compile(
    r"^\.\. (?:auto(?:class|function|exception|data)|py:(?:function|data))::\s+(\w+)", re.M
)


def test_the_api_reference_documents_every_public_name() -> None:
    documented = {
        name for page in API_PAGES for name in DOCUMENTED.findall(page.read_text("utf-8"))
    }
    missing = set(nauto.__all__) - {"__version__"} - documented
    assert not missing, f"add these to a page in docs/api: {sorted(missing)}"


def test_the_site_has_every_generated_reference() -> None:
    from nauto import docgen

    conf = (ROOT / "docs" / "conf.py").read_text(encoding="utf-8")
    for name in set(docgen.PAGES) - {"api"}:  # docs/api replaces the one-page summary
        assert (ROOT / "docs" / "reference" / f"{name}.md").is_file(), name
        assert f'"reference/{name}": "{name}"' in conf, name
