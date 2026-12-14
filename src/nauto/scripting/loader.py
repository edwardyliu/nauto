"""Loading a script file to run its tasks.

Loading **executes the script's top-level code**, exactly like ``python script.py`` would
(except that ``__name__`` is not ``"__main__"``, so an ``if __name__ == "__main__":``
block does not run). Only load scripts you trust; to inspect a script without running it,
use :func:`nauto.scripting.analyze.analyze`.
"""

from __future__ import annotations

import contextlib
import importlib.util
import re
import sys
import traceback
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from nauto.core.errors import ScriptError
from nauto.scripting.task import Task

__all__ = ["LoadedScript", "choose_task", "find_tasks", "load_script"]

_UNSAFE: Final = re.compile(r"[^A-Za-z0-9_]")


def find_tasks(namespace: Mapping[str, object]) -> dict[str, Task[..., Any]]:
    """The tasks defined in a module namespace, by task name."""
    tasks: dict[str, Task[..., Any]] = {}
    for value in namespace.values():
        if not isinstance(value, Task):
            continue
        existing = tasks.get(value.name)
        if existing is not None and existing is not value:
            raise ScriptError(f"two tasks are named {value.name!r}")
        tasks[value.name] = value
    return tasks


def choose_task(
    tasks: Mapping[str, Task[..., Any]], name: str | None, source: str
) -> Task[..., Any]:
    """The task called ``name``, or the only task when ``name`` is ``None``."""
    if name is not None:
        found = tasks.get(name)
        if found is None:
            known = ", ".join(sorted(tasks)) or "none"
            raise ScriptError(f"{source} has no task named {name!r} (tasks: {known})")
        return found
    if not tasks:
        raise ScriptError(
            f"{source} defines no task: decorate a function with @nauto.task to run it"
        )
    if len(tasks) > 1:
        raise ScriptError(
            f"{source} defines several tasks ({', '.join(sorted(tasks))}); choose one by name"
        )
    return next(iter(tasks.values()))


@dataclass(frozen=True)
class LoadedScript:
    """A script that has been executed, with the tasks it defines."""

    path: Path
    module: ModuleType
    tasks: Mapping[str, Task[..., Any]]

    def task(self, name: str | None = None) -> Task[..., Any]:
        """The task called ``name``, or the only one."""
        return choose_task(self.tasks, name, self.path.name)


@contextlib.contextmanager
def _search_path(front: Sequence[Path], back: Sequence[Path]) -> Iterator[None]:
    added_front = [str(path) for path in front if str(path) not in sys.path]
    added_back = [str(path) for path in back if str(path) not in sys.path]
    sys.path[:0] = added_front
    sys.path.extend(added_back)
    try:
        yield
    finally:
        for entry in added_front + added_back:
            with contextlib.suppress(ValueError):
                sys.path.remove(entry)


def load_script(
    path: str | Path,
    *,
    search_path: Sequence[Path] = (),
    script_dir_first: bool = True,
) -> LoadedScript:
    """Execute the script at ``path`` and collect its tasks.

    Like ``python script.py``, the script's directory is put first on ``sys.path`` while
    it loads (``script_dir_first``), so it can import modules next to it; ``search_path``
    entries are appended after the standard library and installed packages.
    Raises :class:`~nauto.core.errors.ScriptError` with the script's part of the traceback when
    the script cannot be compiled or raises while loading.
    """
    file = Path(path).resolve()
    if not file.is_file():
        raise ScriptError(f"no such script: {path}")
    name = f"_nauto_script_{_UNSAFE.sub('_', file.stem)}"
    spec = importlib.util.spec_from_file_location(name, file)
    if spec is None or spec.loader is None:  # pragma: no cover - .py files always have one
        raise ScriptError(f"cannot load {file.name}")
    module = importlib.util.module_from_spec(spec)
    front = [file.parent] if script_dir_first else []
    sys.modules[name] = module
    try:
        with _search_path(front, list(search_path)):
            spec.loader.exec_module(module)
    except SyntaxError as exc:
        sys.modules.pop(name, None)
        where = f"{file.name}:{exc.lineno}" if exc.lineno else file.name
        raise ScriptError(f"{where}: {exc.msg}") from None
    except Exception as exc:
        sys.modules.pop(name, None)
        frames = traceback.extract_tb(exc.__traceback__)
        mine = [f for f in frames if f.filename == str(file)]
        location = f"{file.name}:{mine[-1].lineno}" if mine else file.name
        raise ScriptError(
            f"loading {file.name} failed at {location}: {type(exc).__name__}: {exc}"
        ) from exc
    return LoadedScript(file, module, find_tasks(vars(module)))
