"""The agent skills, generated references and plugin manifest stay correct and current."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import mcp
import pytest

import nauto
from nauto import docgen
from nauto.cli import main
from nauto.core.errors import ErrorCode
from nauto.mcp.server import ServerOptions, build_server
from nauto.skills import Skill, install, read_skills, skills_dir

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
NAMES = ["nauto", "nauto-browser-agent", "nauto-cluster", "nauto-contributing", "nauto-testing"]
LINK = re.compile(r"\]\((?P<target>[^)\s]+)\)")
JSON_BLOCK = re.compile(r"```json\n(?P<body>.*?)```", re.S)
LINKED = [
    *sorted(SKILLS.rglob("*.md")),
    ROOT / "AGENTS.md",
    ROOT / "CLAUDE.md",
    ROOT / "llms.txt",
    ROOT / "docs" / "MIGRATING.md",
]


def test_the_skills_are_found() -> None:
    assert skills_dir() == SKILLS
    assert [skill.name for skill in read_skills()] == NAMES


@pytest.mark.parametrize("skill", read_skills(SKILLS), ids=lambda skill: skill.name)
def test_front_matter_follows_the_skill_format(skill: Skill) -> None:
    assert skill.name == skill.path.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", skill.name)
    assert len(skill.name) <= 64
    assert 100 <= len(skill.description) <= 1024
    assert "<" not in skill.description
    assert ">" not in skill.description
    assert "Use when" in skill.description  # says when an agent should load it
    lines = (skill.path / "SKILL.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 500, "keep SKILL.md short; move detail to references/"


@pytest.mark.parametrize("path", LINKED, ids=lambda path: path.relative_to(ROOT).as_posix())
def test_relative_links_resolve(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for match in LINK.finditer(text):
        target = match["target"].split("#", 1)[0]
        if not target or re.match(r"[a-z]+:", target):
            continue
        assert (path.parent / target).exists(), f"{path.name} links to missing {target}"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(match["body"], id=f"{path.parent.name}-{number}")
        for path in sorted(SKILLS.glob("*/SKILL.md"))
        for number, match in enumerate(JSON_BLOCK.finditer(path.read_text("utf-8")), start=1)
    ],
)
def test_json_examples_are_valid(body: str) -> None:
    data = json.loads(body)
    if isinstance(data, dict) and "steps" in data:
        assert nauto.loads(body, format="json")


def test_the_generated_references_are_current() -> None:
    assert not docgen.stale(ROOT), "run: uv run nauto docs --write"


def test_every_error_code_is_explained() -> None:
    codes = {v for k, v in vars(ErrorCode).items() if not k.startswith("_") and isinstance(v, str)}
    assert codes == set(docgen.ERROR_GUIDE)


def test_the_api_reference_lists_every_member() -> None:
    page = docgen.api_page()
    for cls in (nauto.Page, nauto.Element, nauto.Frame, nauto.Browser):
        for name in vars(cls):
            if not name.startswith("_"):
                assert f"- `{name}" in page, f"{cls.__name__}.{name}"
    assert "- `to_have_count(count: int, *, timeout: float | None = None) -> None`" in page


def test_the_plugin_manifest_matches_the_package() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert plugin["name"] == project["name"] == "nauto"
    assert plugin["version"] == project["version"]
    assert plugin["mcpServers"]["nauto"]["command"] == "nauto"
    assert plugin["mcpServers"]["nauto"]["args"][0] == "mcp"
    assert [entry["name"] for entry in market["plugins"]] == ["nauto"]
    assert (ROOT / market["plugins"][0]["source"] / "skills" / "nauto" / "SKILL.md").is_file()


def test_the_wheel_ships_the_skills() -> None:
    build = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = build["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["force-include"] == {"skills": "nauto/_skills"}


# ---------------------------------------------------------------- installing
def test_install_copies_and_protects_skills(tmp_path: Path) -> None:
    target = tmp_path / ".claude" / "skills"
    first = install(target)
    assert [(skill.name, state) for skill, state in first] == [(n, "installed") for n in NAMES]
    assert (target / "nauto" / "references" / "api.md").is_file()
    assert {state for _, state in install(target)} == {"unchanged"}
    (target / "nauto" / "SKILL.md").write_text("changed", encoding="utf-8")
    with pytest.raises(nauto.ConfigError, match="already exist"):
        install(target, ["nauto"])
    assert install(target, ["nauto"], force=True)[0][1] == "updated"
    assert (target / "nauto" / "SKILL.md").read_text(encoding="utf-8").startswith("---")
    with pytest.raises(nauto.ConfigError, match="no skill called"):
        install(target, ["nope"])


def test_the_skills_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["skills", "install", "--project", str(tmp_path), "nauto-testing"]) == 0
    assert (tmp_path / ".claude" / "skills" / "nauto-testing" / "SKILL.md").is_file()
    assert "installed nauto-testing" in capsys.readouterr().out
    assert main(["skills", "list"]) == 0
    assert "nauto-browser-agent: Drive live browsers" in capsys.readouterr().out


def test_the_docs_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["docs"]) == 0
    assert "tools" in capsys.readouterr().out
    assert main(["docs", "errors"]) == 0
    assert "| `AMBIGUOUS_LOCATOR` |" in capsys.readouterr().out
    assert main(["docs", "--check"]) == 0
    assert main(["docs", "nope"]) == 2


# ---------------------------------------------------------------- MCP resources
async def test_the_mcp_server_serves_skills_and_references() -> None:
    options = ServerOptions(config=nauto.RunnerConfig(driver="fake"))
    async with mcp.Client(build_server(options)) as client:
        uris = {str(resource.uri) for resource in (await client.list_resources()).resources}
        assert {f"nauto://skills/{name}" for name in NAMES} <= uris
        assert {"nauto://reference/api", "nauto://reference/errors"} <= uris
        skill = await client.read_resource("nauto://skills/nauto-browser-agent")
        assert "page_snapshot" in skill.contents[0].text  # type: ignore[union-attr]
