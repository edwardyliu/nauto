"""The dependency rule, enforced: each layer imports only the layers below it.

    core  <-  drivers, workflows  <-  api  <-  engine  <-  scripting, mcp, cli, client, cluster

Only the Playwright driver imports Playwright, and the API reaches browsers only through
the driver port (``nauto.drivers.base``), so another driver can never require changes to
the API. Every import counts, including those inside functions and ``TYPE_CHECKING``.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
PACKAGE = SRC / "nauto"


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _modules() -> dict[str, Path]:
    return {
        _module_name(path): path
        for path in PACKAGE.rglob("*.py")
        if "catalog" not in path.relative_to(PACKAGE).parts  # operator data, not modules
    }


def _imports(module: str, path: Path) -> Iterator[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import
                base = package.split(".")
                base = base[: len(base) - node.level + 1]
                yield ".".join([*base, node.module] if node.module else base)
            elif node.module:
                yield node.module


def _within(name: str, *prefixes: str) -> bool:
    return any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)


MODULES = _modules()

# A module matching a key may import, from nauto, only the prefixes in its value.
ALLOWED: dict[str, tuple[str, ...]] = {
    "nauto.core": ("nauto.core",),
    "nauto.drivers.base": ("nauto.core",),
    "nauto.drivers": ("nauto.core", "nauto.drivers"),
    "nauto.workflows": ("nauto.core", "nauto.workflows"),
    "nauto.api": ("nauto.core", "nauto.drivers.base", "nauto.api"),
    "nauto.engine": (
        "nauto.core",
        "nauto.drivers",
        "nauto.workflows",
        "nauto.api",
        "nauto.engine",
        "nauto.scripting.task",
        "nauto.scripting.secrets",
    ),
}


def _rule(module: str) -> tuple[str, ...] | None:
    matches = [prefix for prefix in ALLOWED if _within(module, prefix)]
    return ALLOWED[max(matches, key=len)] if matches else None


def test_the_layers_are_known() -> None:
    for layer in ("nauto.core", "nauto.drivers.base", "nauto.drivers.playwright", "nauto.api"):
        assert layer in MODULES


@pytest.mark.parametrize("module", sorted(MODULES))
def test_imports_point_down(module: str) -> None:
    allowed = _rule(module)
    problems = []
    for name in _imports(module, MODULES[module]):
        if name.split(".")[0] == "playwright" and not _within(module, "nauto.drivers.playwright"):
            problems.append(f"{name} (only nauto.drivers.playwright may import Playwright)")
        web = name.split(".")[0] in {"starlette", "uvicorn"}
        if web and not _within(module, "nauto.cluster.gateway", "nauto.cluster.cli", "nauto.mcp"):
            problems.append(f"{name} (only the gateway and the MCP server's HTTP mode serve HTTP)")
        if not _within(name, "nauto"):
            continue
        if allowed is not None and not _within(name, *allowed):
            problems.append(f"{name} (allowed: {', '.join(allowed)})")
        framework = ("nauto.cluster", "nauto.cli", "nauto.client")
        # nauto.main() imports the CLI lazily, and the reference generator documents its
        # options; nothing else in the library may.
        importers = (*framework, "nauto.docgen")
        if _within(name, *framework) and not _within(module, *importers) and module != "nauto":
            problems.append(f"{name} (the library never imports the CLI or the cluster)")
    assert not problems, f"{module} imports " + "; ".join(problems)
