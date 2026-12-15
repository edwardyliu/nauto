"""``${variable}`` substitution.

Rules:

* ``${name}`` is replaced by the value of variable ``name`` (``[A-Za-z_][A-Za-z0-9_]*``);
* ``$$`` produces a literal ``$`` (so ``$${name}`` renders as the text ``${name}``);
* an undefined variable, an invalid name or an unterminated ``${`` raises
  :class:`~nauto.core.errors.TemplateError`;
* substitution is a **single pass**: a value that itself contains ``${...}`` is inserted
  verbatim and never expanded again, so data scraped from a page or supplied by a user
  cannot inject further references.

Rendering is pure string manipulation; it never evaluates expressions or touches the
browser.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final, TypeVar

from nauto.core.errors import TemplateError
from nauto.workflows.ir import BaseStep, templated_fields

__all__ = ["references", "render", "render_step"]

_TOKEN: Final = re.compile(r"\$(\$|\{[^{}]*\}|\{)")
_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

StepT = TypeVar("StepT", bound=BaseStep)


def _name_of(piece: str) -> str:
    """Validate a ``{...}`` placeholder body and return the variable name."""
    if piece == "{":
        raise TemplateError("unterminated '${' (write '$$' for a literal '$')")
    name = piece[1:-1].strip()
    if not _NAME.fullmatch(name):
        raise TemplateError(f"invalid variable reference '${{{name}}}'")
    return name


def render(template: str, variables: Mapping[str, str]) -> str:
    """Substitute every ``${name}`` in ``template`` with ``variables[name]``."""
    if "$" not in template:
        return template

    def substitute(match: re.Match[str]) -> str:
        piece = match.group(1)
        if piece == "$":
            return "$"
        name = _name_of(piece)
        try:
            return variables[name]
        except KeyError:
            known = ", ".join(sorted(variables)) or "none"
            raise TemplateError(f"undefined variable '{name}' (defined: {known})") from None

    return _TOKEN.sub(substitute, template)


def references(template: str) -> set[str]:
    """Return the variable names referenced by ``template`` (validating the syntax)."""
    names: set[str] = set()
    for match in _TOKEN.finditer(template):
        piece = match.group(1)
        if piece != "$":
            names.add(_name_of(piece))
    return names


def render_step[StepT: BaseStep](step: StepT, variables: Mapping[str, str]) -> StepT:
    """Return ``step`` with all templated fields rendered and the result re-validated.

    Re-validation guarantees that values produced by substitution still satisfy the
    field constraints (length limits, required non-empty selectors, ...).
    """
    updates: dict[str, str] = {}
    for name in templated_fields(type(step)):
        value = getattr(step, name)
        if isinstance(value, str) and "$" in value:
            updates[name] = render(value, variables)
    if not updates:
        return step
    data = step.model_dump(exclude_unset=False)
    data.update(updates)
    return type(step).model_validate(data)
