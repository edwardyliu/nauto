"""Exception hierarchy.

Every error raised deliberately by nauto derives from :class:`NautoError`, so library
users can catch one type. In Python scripts, a failed browser action raises
:class:`ActionError` (or its subclass :class:`TimeoutError`) and a failed ``assert_*``
check raises :class:`CheckError`; Playwright's own exceptions never reach scripts. In
JSON/XML/CSV workflows the executor records failures on the step result instead.
"""

from __future__ import annotations

import builtins

__all__ = [
    "ActionError",
    "BrowserCrashedError",
    "BrowserLaunchError",
    "CheckError",
    "ConfigError",
    "InputError",
    "NautoError",
    "ParseError",
    "PolicyViolationError",
    "ScriptError",
    "TaskCancelledError",
    "TaskFailedError",
    "TemplateError",
    "TimeoutError",
]


class NautoError(Exception):
    """Base class for all nauto errors."""


class ConfigError(NautoError):
    """Invalid runner, server or CLI configuration."""


class ParseError(NautoError):
    """A workflow document could not be parsed or failed validation.

    ``source`` is the file name (or ``<string>``), ``line``/``column`` are 1-based when the
    format can report them, and ``location`` is a dotted path into the document
    (``workflows.0.steps.3.selector``) for structured formats.
    """

    def __init__(
        self,
        message: str,
        *,
        source: str | None = None,
        line: int | None = None,
        column: int | None = None,
        location: str | None = None,
    ) -> None:
        self.message = message
        self.source = source
        self.line = line
        self.column = column
        self.location = location
        super().__init__(str(self))

    def __str__(self) -> str:
        prefix = self.source or "<input>"
        if self.line is not None:
            prefix += f":{self.line}"
            if self.column is not None:
                prefix += f":{self.column}"
        if self.location:
            prefix += f" [{self.location}]"
        return f"{prefix}: {self.message}"

    def with_source(self, source: str) -> ParseError:
        """Return a copy that names ``source`` when the original did not."""
        if self.source is not None:
            return self
        return ParseError(
            self.message,
            source=source,
            line=self.line,
            column=self.column,
            location=self.location,
        )


class TemplateError(NautoError):
    """A ``${variable}`` reference could not be resolved."""


class PolicyViolationError(NautoError):
    """A URL was blocked by the configured :class:`~nauto.config.NetworkPolicy`."""


class BrowserLaunchError(NautoError):
    """A browser pod could not be started."""


class BrowserCrashedError(NautoError):
    """The browser pod hosting a job disconnected while the job was running."""


class ActionError(NautoError):
    """A browser action failed: the element never became actionable, a navigation
    failed, the page closed, ..."""


class TimeoutError(ActionError, builtins.TimeoutError):
    """A browser action or wait did not finish within its timeout.

    It is also a built-in :class:`TimeoutError`, so ``except TimeoutError`` catches it.
    """


class CheckError(NautoError, AssertionError):
    """An ``assert_*`` check was still false when its timeout ran out.

    It is also an :class:`AssertionError`.
    """


class InputError(NautoError, ValueError):
    """A task input is missing, unknown, or cannot be converted to the parameter's type."""


class ScriptError(NautoError):
    """A Python script could not be loaded, or has no task to run."""


class TaskFailedError(NautoError):
    """Raised by :attr:`~nauto.results.RunReport.value` when the task run failed."""


class TaskCancelledError(BaseException):
    """Raised inside a running task when its job was stopped (timeout, Ctrl+C, fail-fast).

    Like :class:`KeyboardInterrupt` it derives from :class:`BaseException`, so a broad
    ``except Exception`` in a script does not swallow it and the task stops promptly.
    """
