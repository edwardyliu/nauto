"""Linear-time wildcard matching (no regular expressions, so no ReDoS).

``*`` matches any run of characters (including none); every other character is literal,
so ``?`` and ``[`` in URLs need no escaping. Matching splits the pattern on ``*`` and
finds the literal segments left to right, which is correct for this wildcard language
and runs in O(len(text) * segments) using ``str.find``.
"""

from __future__ import annotations

__all__ = ["glob_match"]


def glob_match(pattern: str, text: str) -> bool:
    """Return True if ``text`` matches ``pattern`` in full."""
    parts = pattern.split("*")
    if len(parts) == 1:
        return text == pattern
    head, *middle, tail = parts
    if len(text) < len(head) + len(tail):
        return False
    if not text.startswith(head) or not text.endswith(tail):
        return False
    position, end = len(head), len(text) - len(tail)
    for segment in middle:
        if not segment:
            continue
        found = text.find(segment, position, end)
        if found < 0:
            return False
        position = found + len(segment)
    return True
