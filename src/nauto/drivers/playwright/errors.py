"""Turn Playwright's exceptions into nauto's, with a short message and a precise code.

Playwright reports a failed action as a first line (``Locator.click: Timeout 5000ms
exceeded.``) plus a call log that says what it was waiting for. The call log tells
whether nothing matched (``ELEMENT_NOT_FOUND``), the element was there but hidden,
disabled or covered (``ELEMENT_NOT_ACTIONABLE``), or the selector matched several elements
(``AMBIGUOUS_LOCATOR``); the message keeps only what a person needs.
"""

from __future__ import annotations

import re
from typing import Final

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from nauto.core.errors import (
    ActionError,
    CheckError,
    ErrorCode,
    NautoError,
    describe_error,
)
from nauto.core.errors import TimeoutError as NautoTimeoutError

__all__ = ["translate"]

_API_PREFIX: Final = re.compile(
    r"^(?:Locator|Page|Frame|FrameLocator|ElementHandle|BrowserContext|Browser|BrowserType"
    r"|APIRequestContext|Keyboard|Mouse|Download|Route|Dialog|Tracing)\.\w+: "
)
_TIMEOUT: Final = re.compile(r"^Timeout (\d+(?:\.\d+)?)ms exceeded\.?")
_STRICT: Final = re.compile(r"strict mode violation: .*? resolved to (\d+) elements")
_CANDIDATE: Final = re.compile(r"^\d+\)\s+(.*)$")
_NOT_READY: Final = (
    (
        "intercepts pointer events",
        "another element covers it ({reason}); close or move it "
        "first, or pass force=True to skip the actionability checks",
    ),
    (
        "element is not visible",
        "the element exists but is not visible; wait for it to be "
        "shown, or scroll or open what contains it",
    ),
    ("element is not enabled", "the element is disabled"),
    ("element is disabled", "the element is disabled"),
    ("element is not editable", "the element is not editable (read-only or not a field)"),
    ("element is not stable", "the element keeps moving (an animation?)"),
    ("element is outside of the viewport", "the element cannot be scrolled into view"),
)
_NOT_FOUND_HINT: Final = (
    "no element matched before the timeout: check the selector, wait for the content to "
    "load first, or use page.frame(...) for content inside an <iframe>"
)
_NETWORK_HINTS: Final = (
    ("CONNECTION_REFUSED", "nothing accepted the connection; is the server running?"),
    ("NAME_NOT_RESOLVED", "the host name does not resolve"),
    ("UNKNOWN_HOST", "the host name does not resolve"),
    (
        "TUNNEL_CONNECTION_FAILED",
        "nauto's egress proxy refused the connection (network "
        "policy), or the proxy could not reach the host",
    ),
    ("PROXY_CONNECTION_FAILED", "the browser could not reach its proxy"),
    (
        "CERT_",
        "the TLS certificate is not trusted; ignore_https_errors=True accepts it "
        "(test environments only)",
    ),
)


def translate(exc: BaseException) -> BaseException:
    """The nauto exception for a Playwright one; anything else is returned unchanged."""
    if not isinstance(exc, Exception) or isinstance(exc, NautoError):
        return exc
    if isinstance(exc, PlaywrightTimeoutError):
        return _timeout(str(exc))
    if isinstance(exc, AssertionError):  # raised by Playwright's expect()
        return _check(str(exc))
    if isinstance(exc, PlaywrightError):
        return _action(str(exc))
    return exc


def _head_and_log(raw: str) -> tuple[list[str], list[str]]:
    head, _, log = raw.partition("\nCall log:")
    lines = [line.strip() for line in head.splitlines() if line.strip()]
    if lines:
        lines[0] = _API_PREFIX.sub("", lines[0])
    steps = [line.strip().lstrip("-").strip() for line in log.splitlines() if line.strip()]
    return lines, steps


def _seconds(text: str) -> str:
    match = _TIMEOUT.match(text)
    if match is None:
        return text
    seconds = float(match[1]) / 1000
    return f"timed out after {seconds:g}s" + text[match.end() :]


def _timeout(raw: str) -> NautoError:
    lines, log = _head_and_log(raw)
    message = _seconds(" | ".join(lines)) if lines else "timed out"
    for needle, advice in _NOT_READY:
        reason = next((step for step in reversed(log) if needle in step), None)
        if reason is not None:
            reason = reason.removeprefix("retrying click action, attempt #").strip()
            return NautoTimeoutError(
                f"{message}: {reason}"[:600],
                code=ErrorCode.ELEMENT_NOT_ACTIONABLE,
                hint=advice.format(reason=reason),
                details={"reason": reason},
            )
    waiting = next((step for step in log if step.startswith("waiting for")), None)
    resolved = any("resolved to" in step for step in log)
    if waiting is not None and not resolved and "locator" in waiting:
        return NautoTimeoutError(
            message,
            code=ErrorCode.ELEMENT_NOT_FOUND,
            hint=_NOT_FOUND_HINT,
            details={"waiting_for": waiting},
        )
    return NautoTimeoutError(message)


def _ambiguous(lines: list[str], error: type[ActionError] | type[CheckError]) -> NautoError | None:
    text = " ".join(lines)
    match = _STRICT.search(text)
    if match is None:
        return None
    count = int(match[1])
    candidates = [m[1] for line in lines if (m := _CANDIDATE.match(line))][:5]
    hint = "use .first or .nth(i), or a more specific selector"
    if candidates:
        hint += "; it matched: " + "; ".join(candidates)
    return error(
        f"matches {count} elements, but this needs exactly one",
        code=ErrorCode.AMBIGUOUS_LOCATOR,
        hint=hint,
        details={"count": count, "candidates": candidates},
    )


def _check(raw: str) -> NautoError:
    lines, _ = _head_and_log(raw)
    ambiguous = _ambiguous(lines, CheckError)
    if ambiguous is not None:
        return ambiguous
    if lines:
        lines[0] = re.sub(r"^(?:Locator|Page) (?=expected)", "", lines[0])
    message = " | ".join(lines) if lines else "condition not met"
    return CheckError(_seconds(message)[:600])


def _action(raw: str) -> NautoError:
    lines, _ = _head_and_log(raw)
    ambiguous = _ambiguous(lines, ActionError)
    if ambiguous is not None:
        return ambiguous
    message = describe_error(PlaywrightError(" \n".join(lines))) if lines else "action failed"
    message = _seconds(message)
    if "has been closed" in message or "Target closed" in message:
        return ActionError(message, code=ErrorCode.PAGE_CLOSED)
    if "net::ERR_" in message or "NS_ERROR_" in message or "Could not connect" in message:
        hint = next((advice for needle, advice in _NETWORK_HINTS if needle in message), None)
        return ActionError(message, code=ErrorCode.NAVIGATION_FAILED, hint=hint)
    return ActionError(message)
