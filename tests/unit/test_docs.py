"""Keep README.md and docs/SCRIPTING.md synchronized with the code they document."""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

import pytest

import nauto
from nauto.api import _generate, sync
from nauto.cli import _parser
from nauto.cluster.settings import ClusterSettings
from nauto.core.config import NetworkPolicy, RunnerConfig
from nauto.workflows.ir import ACTIONS, ALIASES

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
SCRIPTING = (ROOT / "docs" / "SCRIPTING.md").read_text(encoding="utf-8")
EXAMPLE = re.compile(r"<!-- example: (?P<path>[^ ]+) -->\n```[a-z]*\n(?P<body>.*?)```", re.S)
PYTHON_BLOCK = re.compile(r"```python\n(?P<body>.*?)```", re.S)
BLOCKS = [
    pytest.param(match["body"], id=f"{name}-{number}")
    for name, text in (("readme", README), ("guide", SCRIPTING))
    for number, match in enumerate(PYTHON_BLOCK.finditer(text), start=1)
]
# Names the examples use for objects of each class.
OWNERS: dict[str, type] = {
    "page": sync.Page,
    "help_page": sync.Page,
    "other": sync.Page,
    "browser": sync.Browser,
    "card": sync.Element,
    "first": sync.Element,
    "checkout": sync.Frame,
}
ATTRIBUTE = re.compile(rf"\b({'|'.join(OWNERS)})\.([a-z_]+)")
FOREIGN_FLAGS = frozenset(
    {
        "--add-host",
        "--all-extras",
        "--build",
        "--directory",
        "--dns",
        "--init",
        "--rm",
        "--scale",
        "--shm-size",
        "--with-deps",
    }
)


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
    assert len(BLOCKS) >= 20


@pytest.mark.parametrize("body", BLOCKS)
def test_python_examples_parse(body: str) -> None:
    ast.parse(body)


@pytest.mark.parametrize("body", BLOCKS)
def test_examples_only_use_api_that_exists(body: str) -> None:
    for owner, member in ATTRIBUTE.findall(body):
        assert hasattr(OWNERS[owner], member), f"{owner}.{member} does not exist"
    for member in re.findall(r"\bnauto\.(\w+)", body):
        assert hasattr(nauto, member), f"nauto.{member} does not exist"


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
    for text in (README, SCRIPTING):
        for flag in set(re.findall(r"(?<![\w-])--[a-z][a-z-]*[a-z]", text)):
            assert flag in known or flag in FOREIGN_FLAGS, f"{flag} is not a nauto option"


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
