"""Exception hierarchy.

Every error raised deliberately by nauto derives from :class:`NautoError`, so library
users can catch one type. In Python scripts, a failed browser action raises
:class:`ActionError` (or its subclass :class:`TimeoutError`) and a failed ``assert_*``
check raises :class:`CheckError`; a browser driver's own exceptions never reach scripts.
In JSON/XML/CSV workflows the executor records failures on the step result instead.

Every error carries a stable :attr:`~NautoError.code` (``ELEMENT_NOT_FOUND``,
``AMBIGUOUS_LOCATOR``, ``POLICY_BLOCKED`` ...), an optional :attr:`~NautoError.hint` that
says what to do about it, and structured :attr:`~NautoError.details`. Programs and AI
agents should branch on ``code``, never on the message text::

    try:
        page.click("#save")
    except nauto.ActionError as exc:
        print(exc.code, exc.hint, exc.to_dict())
"""

from __future__ import annotations

import builtins
import copy
from collections.abc import Mapping
from typing import Any, ClassVar, Final, Self

__all__ = [
    "ActionError",
    "BrowserCrashedError",
    "BrowserLaunchError",
    "CheckError",
    "ConfigError",
    "ErrorCode",
    "InputError",
    "NautoError",
    "ParseError",
    "PolicyViolationError",
    "ScriptError",
    "SessionError",
    "TaskCancelledError",
    "TaskFailedError",
    "TemplateError",
    "TimeoutError",
    "UnsupportedError",
    "describe_error",
]

_MAX_ERROR_LENGTH: Final = 600


class ErrorCode:
    """The stable error codes. Each exception class has a default code; a driver may set
    a more specific one on an instance (a :class:`TimeoutError` with ``ELEMENT_NOT_FOUND``)."""

    ERROR: Final = "NAUTO_ERROR"
    INVALID_CONFIG: Final = "INVALID_CONFIG"
    PARSE_ERROR: Final = "PARSE_ERROR"
    TEMPLATE_ERROR: Final = "TEMPLATE_ERROR"
    POLICY_BLOCKED: Final = "POLICY_BLOCKED"
    BROWSER_LAUNCH_FAILED: Final = "BROWSER_LAUNCH_FAILED"
    BROWSER_NOT_INSTALLED: Final = "BROWSER_NOT_INSTALLED"
    BROWSER_CRASHED: Final = "BROWSER_CRASHED"
    ACTION_FAILED: Final = "ACTION_FAILED"
    ELEMENT_NOT_FOUND: Final = "ELEMENT_NOT_FOUND"
    ELEMENT_NOT_ACTIONABLE: Final = "ELEMENT_NOT_ACTIONABLE"
    AMBIGUOUS_LOCATOR: Final = "AMBIGUOUS_LOCATOR"
    NAVIGATION_FAILED: Final = "NAVIGATION_FAILED"
    PAGE_CLOSED: Final = "PAGE_CLOSED"
    TIMEOUT: Final = "TIMEOUT"
    CHECK_FAILED: Final = "CHECK_FAILED"
    INVALID_INPUT: Final = "INVALID_INPUT"
    SCRIPT_ERROR: Final = "SCRIPT_ERROR"
    TASK_FAILED: Final = "TASK_FAILED"
    UNSUPPORTED: Final = "UNSUPPORTED"
    SESSION_NOT_FOUND: Final = "SESSION_NOT_FOUND"
    SESSION_LIMIT: Final = "SESSION_LIMIT"
    SESSION_EXISTS: Final = "SESSION_EXISTS"


class NautoError(Exception):
    """Base class for all nauto errors.

    ``message`` is one line meant for people; ``code`` a stable identifier meant for
    programs; ``hint`` (optional) what to do about it; ``details`` structured facts (the
    candidates an ambiguous locator matched, the capability a driver lacks ...).
    """

    default_code: ClassVar[str] = ErrorCode.ERROR

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        hint: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code: str = code or self.default_code
        self.hint = hint
        self.details: dict[str, Any] = dict(details or {})

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        """The error as JSON-ready data: ``error`` (the class), ``code``, ``message``,
        ``hint`` and ``details``."""
        return {
            "error": type(self).__name__,
            "code": self.code,
            "message": str(self),
            "hint": self.hint,
            "details": dict(self.details),
        }

    def with_message(self, message: str) -> Self:
        """A copy of this error with another message (same class, code, hint, details)."""
        clone = copy.copy(self)
        clone.message = message
        clone.args = (message,)
        return clone


class ConfigError(NautoError):
    """Invalid runner, server or CLI configuration."""

    default_code = ErrorCode.INVALID_CONFIG


class ParseError(NautoError):
    """A workflow document could not be parsed or failed validation.

    ``source`` is the file name (or ``<string>``), ``line``/``column`` are 1-based when the
    format can report them, and ``location`` is a dotted path into the document
    (``workflows.0.steps.3.selector``) for structured formats.
    """

    default_code = ErrorCode.PARSE_ERROR

    def __init__(
        self,
        message: str,
        *,
        source: str | None = None,
        line: int | None = None,
        column: int | None = None,
        location: str | None = None,
    ) -> None:
        self.source = source
        self.line = line
        self.column = column
        self.location = location
        details = {"source": source, "line": line, "column": column, "location": location}
        super().__init__(message, details={k: v for k, v in details.items() if v is not None})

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

    default_code = ErrorCode.TEMPLATE_ERROR


class PolicyViolationError(NautoError):
    """A URL was blocked by the configured :class:`~nauto.core.config.NetworkPolicy`."""

    default_code = ErrorCode.POLICY_BLOCKED


class BrowserLaunchError(NautoError):
    """A browser pod could not be started (code ``BROWSER_NOT_INSTALLED`` when the browser
    is missing)."""

    default_code = ErrorCode.BROWSER_LAUNCH_FAILED


class BrowserCrashedError(NautoError):
    """The browser pod hosting a job disconnected while the job was running."""

    default_code = ErrorCode.BROWSER_CRASHED


class UnsupportedError(NautoError):
    """The browser driver in use cannot do this. ``details`` names the missing
    ``capability``, the ``driver`` and ``browser``."""

    default_code = ErrorCode.UNSUPPORTED


class SessionError(NautoError):
    """A browser session cannot be used: no such session (``SESSION_NOT_FOUND``), too
    many are open (``SESSION_LIMIT``), or the name is taken (``SESSION_EXISTS``)."""

    default_code = ErrorCode.SESSION_NOT_FOUND


class ActionError(NautoError):
    """A browser action failed: the element never became actionable, a navigation
    failed, the page closed, ...

    Codes: ``ELEMENT_NOT_FOUND``, ``ELEMENT_NOT_ACTIONABLE``, ``AMBIGUOUS_LOCATOR``,
    ``NAVIGATION_FAILED``, ``PAGE_CLOSED`` or ``ACTION_FAILED``.
    """

    default_code = ErrorCode.ACTION_FAILED


class TimeoutError(ActionError, builtins.TimeoutError):
    """A browser action or wait did not finish within its timeout.

    It is also a built-in :class:`TimeoutError`, so ``except TimeoutError`` catches it.
    Its code says why when the driver knows: ``ELEMENT_NOT_FOUND`` (nothing matched),
    ``ELEMENT_NOT_ACTIONABLE`` (hidden, disabled or covered), otherwise ``TIMEOUT``.
    """

    default_code = ErrorCode.TIMEOUT


class CheckError(NautoError, AssertionError):
    """An ``assert_*`` check was still false when its timeout ran out.

    It is also an :class:`AssertionError`.
    """

    default_code = ErrorCode.CHECK_FAILED


class InputError(NautoError, ValueError):
    """A task input is missing, unknown, or cannot be converted to the parameter's type."""

    default_code = ErrorCode.INVALID_INPUT


class ScriptError(NautoError):
    """A Python script could not be loaded, or has no task to run."""

    default_code = ErrorCode.SCRIPT_ERROR


class TaskFailedError(NautoError):
    """Raised by :attr:`~nauto.core.results.RunReport.value` when the task run failed."""

    default_code = ErrorCode.TASK_FAILED


class TaskCancelledError(BaseException):
    """Raised inside a running task when its job was stopped (timeout, Ctrl+C, fail-fast).

    Like :class:`KeyboardInterrupt` it derives from :class:`BaseException`, so a broad
    ``except Exception`` in a script does not swallow it and the task stops promptly.
    """


def describe_error(exc: BaseException) -> str:
    """One-line, bounded description of a failure (driver call logs dropped)."""
    message = str(exc).strip()
    head = message.split("\nCall log:", 1)[0]
    lines = [line.strip() for line in head.splitlines() if line.strip()]
    text = " | ".join(lines)
    if isinstance(exc, AssertionError):
        text = f"assertion failed: {text or 'condition not met'}"
    elif isinstance(exc, builtins.TimeoutError) and not text:
        text = "timed out"
    elif not text:
        text = type(exc).__name__
    return text[:_MAX_ERROR_LENGTH]
