"""Exception hierarchy.

Every error raised deliberately by nauto derives from :class:`NautoError`, so library
users can catch one type. Browser-level failures raised by Playwright are caught by the
executor and recorded on the step result rather than propagated.
"""

from __future__ import annotations

__all__ = [
    "BrowserCrashedError",
    "BrowserLaunchError",
    "ConfigError",
    "NautoError",
    "ParseError",
    "PolicyViolationError",
    "TemplateError",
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
