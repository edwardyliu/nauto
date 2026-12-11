"""Keep README.md and docs/SCRIPTING.md synchronized with the code they document."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import nauto
from nauto.config import NetworkPolicy, RunnerConfig
from nauto.errors import ParseError
from nauto.ir import ACTIONS, ALIASES
from nauto.parsers import Limits
from nauto.parsers.dsl import BUILTIN_NAMES, METHOD_NAMES
from nauto.server.settings import ServerSettings, SmtpSettings

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
EXAMPLE = re.compile(r"<!-- example: (?P<path>[^ ]+) -->\n```[a-z]*\n(?P<body>.*?)```", re.S)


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
    for name in ServerSettings.model_fields:
        if name != "smtp":
            assert f"`NAUTO_{name.upper()}`" in README, name
    for name in SmtpSettings.model_fields:
        assert f"NAUTO_SMTP_{name.upper()}" in README, name


# ---------------------------------------------------------------- docs/SCRIPTING.md
SCRIPTING = (ROOT / "docs" / "SCRIPTING.md").read_text(encoding="utf-8")
GUIDE_BLOCK = re.compile(
    r"(?:<!-- (?P<marker>error|fragment)(?:: (?P<message>[^>]*?))? -->\n)?"
    r"```python\n(?P<body>.*?)```",
    re.S,
)
GUIDE_BLOCKS = [
    pytest.param(match["marker"], match["message"], match["body"], id=f"block{number}")
    for number, match in enumerate(GUIDE_BLOCK.finditer(SCRIPTING), start=1)
]


def test_the_guide_has_examples() -> None:
    assert len(GUIDE_BLOCKS) >= 15


@pytest.mark.parametrize(("marker", "message", "body"), GUIDE_BLOCKS)
def test_guide_examples_compile(marker: str | None, message: str | None, body: str) -> None:
    if marker == "fragment":
        return
    if marker == "error":
        with pytest.raises(ParseError, match=re.escape(message or "")):
            nauto.loads(body, format="dsl", source="guide")
    else:
        assert nauto.loads(body, format="dsl", source="guide")


def test_guide_lists_every_action_alias_builtin_and_method() -> None:
    for action in ACTIONS:
        assert f"`{action}(" in SCRIPTING, action
    for alias in ALIASES:
        assert f"`{alias}`" in SCRIPTING, alias
    for builtin in BUILTIN_NAMES:
        assert f"`{builtin}(" in SCRIPTING, builtin
    for kind, methods in METHOD_NAMES.items():
        row = next(line for line in SCRIPTING.splitlines() if line.startswith(f"| `{kind}` |"))
        assert set(methods) <= set(row.replace("`", " ").split()), kind


def test_guide_limits_match_the_defaults() -> None:
    limits = Limits()
    for value in (
        limits.max_steps,
        limits.max_workflows,
        limits.max_loop_iterations,
        limits.max_operations,
        limits.max_string_length,
    ):
        assert f"{value:,}" in SCRIPTING, value
    assert f"| Function call depth | {limits.max_call_depth} |" in SCRIPTING
    assert f"| Script size | {limits.max_bytes // (1024 * 1024)} MiB |" in SCRIPTING
