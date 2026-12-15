"""``nauto.log``: messages from scripts.

Inside a task the message goes to the job's log (shown live in the job service and by
``nauto run``) and to its ``outputs``; secrets are masked. Outside a run it is written
to the ``nauto.script`` logger.
"""

from __future__ import annotations

import logging
from typing import Final, Literal

from nauto.automation.context import current

__all__ = ["Log", "log"]

Level = Literal["debug", "info", "warning", "error"]

_LEVELS: Final = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
_logger = logging.getLogger("nauto.script")


class Log:
    """Write to the job's log: ``nauto.log("text")``, ``nauto.log.warning("text")``."""

    __slots__ = ()

    def __call__(self, message: object, *, level: Level = "info") -> None:
        """Log ``message`` (any object; it is converted with ``str()``)."""
        if level not in _LEVELS:
            raise ValueError(f"unknown log level {level!r}; use debug, info, warning or error")
        context = current()
        if context is not None:
            context.log(level, message)
        else:
            _logger.log(_LEVELS[level], "%s", message)

    def debug(self, message: object) -> None:
        """Log a debugging detail."""
        self(message, level="debug")

    def info(self, message: object) -> None:
        """Log progress or a result."""
        self(message, level="info")

    def warning(self, message: object) -> None:
        """Log something unexpected that did not stop the task."""
        self(message, level="warning")

    def error(self, message: object) -> None:
        """Log a problem."""
        self(message, level="error")


log: Final = Log()
