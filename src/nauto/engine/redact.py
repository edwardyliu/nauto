"""Secret redaction for anything that leaves the executor (outputs, errors, logs)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

__all__ = ["MASK", "Redactor"]

MASK: Final = "***"


class Redactor:
    """Replaces every occurrence of known secret values with ``***``.

    Longer secrets are replaced first so a secret containing another is fully masked.
    """

    __slots__ = ("_secrets",)

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = sorted({value for value in secrets if value}, key=len, reverse=True)

    def __bool__(self) -> bool:
        return bool(self._secrets)

    def add(self, value: str) -> None:
        """Start masking ``value`` too (safe to call from any thread)."""
        if value and value not in self._secrets:
            self._secrets = sorted({*self._secrets, value}, key=len, reverse=True)

    def __call__(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, MASK)
        return text

    def optional(self, text: str | None) -> str | None:
        return None if text is None else self(text)
