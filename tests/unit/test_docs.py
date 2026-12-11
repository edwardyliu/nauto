"""Keep README.md synchronized with the code it documents."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from nauto.config import NetworkPolicy, RunnerConfig
from nauto.ir import ACTIONS, ALIASES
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
