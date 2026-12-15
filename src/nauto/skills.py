"""The agent skills that ship with nauto, and installing them for an agent.

A skill is a directory with a ``SKILL.md`` (YAML front matter with ``name`` and
``description``, then instructions) and optional ``references/``. nauto's skills live in
``skills/`` of the source tree and in the wheel. ``nauto skills install`` copies them to
``.claude/skills/`` of a project (default) or of the user's home directory, where Claude
Code and other agents that read the Agent Skills format find them.
"""

from __future__ import annotations

import filecmp
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nauto.core.errors import ConfigError

__all__ = ["Skill", "install", "read_skills", "skills_dir"]


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path
    """The skill's directory."""


def skills_dir() -> Path:
    """Where this nauto's skills are: inside the installed package, or ``skills/`` of a
    source checkout."""
    package = Path(__file__).resolve().parent
    for candidate in (package / "_skills", package.parents[1] / "skills"):
        if (candidate / "nauto" / "SKILL.md").is_file():
            return candidate
    raise ConfigError(
        "nauto's skills are not installed with this copy of nauto",
        hint="reinstall nauto from a wheel or a source checkout",
    )


def _front_matter(text: str, path: Path) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ConfigError(f"{path} does not start with YAML front matter (---)")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if sep and key.strip():
            fields[key.strip()] = value.strip().strip('"')
    raise ConfigError(f"{path}: the front matter is not closed with ---")


def read_skills(directory: Path | None = None) -> list[Skill]:
    """The skills in ``directory`` (default: :func:`skills_dir`), sorted by name."""
    root = directory or skills_dir()
    skills = []
    for skill_file in sorted(root.glob("*/SKILL.md")):
        fields = _front_matter(skill_file.read_text(encoding="utf-8"), skill_file)
        skills.append(
            Skill(
                name=fields.get("name", ""),
                description=fields.get("description", ""),
                path=skill_file.parent,
            )
        )
    return skills


def _same(left: Path, right: Path) -> bool:
    compared = filecmp.dircmp(left, right)
    if compared.left_only or compared.right_only or compared.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(left, right, compared.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(_same(left / name, right / name) for name in compared.common_dirs)


def install(
    destination: Path, names: Sequence[str] = (), *, force: bool = False
) -> list[tuple[Skill, str]]:
    """Copy skills (all, or those in ``names``) into ``destination`` (a ``skills``
    directory such as ``.claude/skills``). Returns each skill with what happened:
    ``installed``, ``updated`` or ``unchanged``. A skill directory that exists with
    other content is replaced only with ``force``."""
    available = {skill.name: skill for skill in read_skills()}
    unknown = sorted(set(names) - set(available))
    if unknown:
        raise ConfigError(
            f"no skill called {', '.join(unknown)}",
            hint=f"available: {', '.join(available)}",
        )
    chosen = [available[name] for name in (names or available)]
    target_of = {skill.name: destination / skill.name for skill in chosen}
    conflicts = [
        name
        for name, target in target_of.items()
        if target.exists() and not _same(available[name].path, target)
    ]
    if conflicts and not force:
        raise ConfigError(
            f"{', '.join(str(target_of[name]) for name in conflicts)} already exist with "
            "other content",
            hint="pass --force to replace them",
        )
    outcome = []
    for skill in chosen:
        target = target_of[skill.name]
        if target.exists():
            if skill.name not in conflicts:
                outcome.append((skill, "unchanged"))
                continue
            shutil.rmtree(target)
            state = "updated"
        else:
            state = "installed"
        shutil.copytree(skill.path, target, ignore=shutil.ignore_patterns("__pycache__"))
        outcome.append((skill, state))
    return outcome
