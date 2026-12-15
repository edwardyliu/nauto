from __future__ import annotations

import pytest
from pydantic import ValidationError

from nauto.workflows import ir


def test_registry_is_complete_and_consistent() -> None:
    assert len(ir.ACTIONS) == len(ir.STEP_TYPES) == 40
    for name, step_type in ir.ACTIONS.items():
        assert ir.action_name(step_type) == name
        assert step_type.__doc__, f"{name} needs a docstring (shown by `nauto actions`)"
        fields = step_type.model_fields
        for param in step_type.positional:
            assert param.rstrip("?") in fields, f"{name}: positional {param!r} is not a field"
        if step_type.body is not None:
            assert step_type.body in fields
        for field_name, info in fields.items():
            if field_name != "action":
                assert info.description, f"{name}.{field_name} needs a description"
    for alias, (target, fixed) in ir.ALIASES.items():
        assert alias not in ir.ACTIONS
        assert target in ir.ACTIONS
        assert set(fixed) <= set(ir.ACTIONS[target].model_fields)


def test_templated_fields_include_optional_fields() -> None:
    assert ir.templated_fields(ir.Click) == ("selector",)
    assert set(ir.templated_fields(ir.SelectOption)) == {"selector", "value", "text"}
    assert ir.templated_fields(ir.MouseMove) == ()
    assert "into" not in ir.templated_fields(ir.Extract)


def test_step_validation_rules() -> None:
    adapter = ir.STEP_ADAPTER
    click = adapter.validate_python({"action": "click", "x": 1, "y": 2})
    assert isinstance(click, ir.Click)
    assert click.selector is None
    with pytest.raises(ValidationError, match="x and y must be given together"):
        adapter.validate_python({"action": "click", "selector": "#a", "x": 1})
    with pytest.raises(ValidationError, match="give a selector"):
        adapter.validate_python({"action": "click"})
    with pytest.raises(ValidationError, match="exactly one of value, text or index"):
        adapter.validate_python({"action": "select", "selector": "#s", "value": "a", "index": 1})
    with pytest.raises(ValidationError, match="non-zero"):
        adapter.validate_python({"action": "scroll"})
    with pytest.raises(ValidationError):
        adapter.validate_python({"action": "goto", "url": "x", "unknown": 1})
    with pytest.raises(ValidationError):
        adapter.validate_python({"action": "extract", "selector": "#a", "into": "1bad"})
    with pytest.raises(ValidationError):
        adapter.validate_python({"action": "sleep", "seconds": 601})


def test_text_formats_coercions() -> None:
    click = ir.STEP_ADAPTER.validate_python(
        {"action": "click", "selector": "#a", "modifiers": "Shift+Control", "optional": "true"}
    )
    assert isinstance(click, ir.Click)
    assert click.modifiers == ("Shift", "Control")
    assert click.optional is True
    dispatch = ir.STEP_ADAPTER.validate_python(
        {"action": "dispatch", "selector": "#w", "event": "x", "init": '{"detail": 1}'}
    )
    assert isinstance(dispatch, ir.Dispatch)
    assert dispatch.init == {"detail": 1}
    with pytest.raises(ValidationError, match="expected a JSON object"):
        ir.STEP_ADAPTER.validate_python(
            {"action": "dispatch", "selector": "#w", "event": "x", "init": "{nope"}
        )


def test_workflow_model() -> None:
    workflow = ir.Workflow(
        name="w",
        variables={"count": 3, "flag": True, "text": "x"},
        steps=[{"action": "goto", "url": "https://example.com"}],
    )
    assert workflow.variables == {"count": "3", "flag": "true", "text": "x"}
    assert isinstance(workflow.steps, tuple)
    with pytest.raises(ValidationError):
        workflow.name = "other"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        ir.Workflow(name="w", steps=[])
    with pytest.raises(ValidationError):
        ir.Workflow(name="w", variables={"bad name": "x"}, steps=[ir.Reload()])
    with pytest.raises(ValidationError):
        ir.Workflow(name="w", variables={"nested": {"a": 1}}, steps=[ir.Reload()])
