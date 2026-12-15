from __future__ import annotations

import pytest
from pydantic import ValidationError

from nauto.core.errors import TemplateError
from nauto.workflows import ir
from nauto.workflows.template import references, render, render_step


def test_render_substitutes_and_escapes() -> None:
    assert render("Hi ${name}!", {"name": "Ada"}) == "Hi Ada!"
    assert render("${ a }${b}", {"a": "1", "b": "2"}) == "12"
    assert render("cost: $5 and $$${x}", {"x": "7"}) == "cost: $5 and $7"
    assert render("literal $${name}", {}) == "literal ${name}"
    assert render("no placeholders", {}) == "no placeholders"


def test_render_is_single_pass() -> None:
    # A value that looks like a template is inserted verbatim, never expanded again.
    assert render("${a}", {"a": "${b}", "b": "secret"}) == "${b}"


@pytest.mark.parametrize(
    ("template", "message"),
    [
        ("${missing}", r"undefined variable 'missing' \(defined: a\)"),
        ("${1abc}", "invalid variable reference"),
        ("${a.b}", "invalid variable reference"),
        ("broken ${a", "unterminated"),
    ],
)
def test_render_errors(template: str, message: str) -> None:
    with pytest.raises(TemplateError, match=message):
        render(template, {"a": "x"})


def test_references() -> None:
    assert references("${a} and ${b} and $${c}") == {"a", "b"}


def test_render_step_only_touches_templated_fields_and_revalidates() -> None:
    step = ir.Fill(selector="#${field}", value="${value}", label="${not templated}")
    rendered = render_step(step, {"field": "name", "value": "Ada"})
    assert (rendered.selector, rendered.value, rendered.label) == (
        "#name",
        "Ada",
        "${not templated}",
    )
    unchanged = ir.Click(selector="#a")
    assert render_step(unchanged, {}) is unchanged
    with pytest.raises(ValidationError):
        render_step(ir.Click(selector="${empty}"), {"empty": ""})
