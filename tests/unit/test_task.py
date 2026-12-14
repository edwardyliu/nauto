"""@nauto.task: signatures, options and conversion of text inputs."""

from __future__ import annotations

import datetime as dt
import enum
from pathlib import Path
from typing import Literal

import pytest

import nauto
from nauto.core.errors import ConfigError, InputError
from nauto.scripting.task import Task, coerce


class Size(enum.Enum):
    SMALL = "s"
    LARGE = "l"


@nauto.task
def order(
    page: object,
    sku: str,
    qty: int = 1,
    price: float = 0.0,
    gift: bool = False,
    tags: list[str] | None = None,
    size: Size = Size.SMALL,
    mode: Literal["fast", "careful"] = "fast",
    when: dt.date | None = None,
    folder: Path = Path("out"),
    options: dict[str, int] | None = None,
) -> str:
    """Order something.

    More details that are not part of the description."""
    return f"{sku}x{qty}"


def test_decorator_keeps_the_function_usable() -> None:
    assert isinstance(order, Task)
    assert order.name == "order"
    assert order.description == "Order something."
    assert order(object(), "A1", qty=2) == "A1x2", "calling a task calls the function"
    assert order.__name__ == "order"
    assert order.__doc__ is not None
    assert [param.name for param in order.params][:3] == ["sku", "qty", "price"]
    assert order.param("sku") is not None
    assert order.param("sku").required  # type: ignore[union-attr]
    assert not order.param("qty").required  # type: ignore[union-attr]
    assert order.param("tags").type_name == "list[str] | None"  # type: ignore[union-attr]
    assert "order(sku" in repr(order)


def test_options_and_validation() -> None:
    @nauto.task(name="buy-now", retries=2, timeout=30)
    async def buy(page: object) -> None:
        return None

    assert (buy.name, buy.retries, buy.timeout, buy.is_async) == ("buy-now", 2, 30.0, True)
    with pytest.raises(ConfigError, match="first parameter receives the page"):
        nauto.task(lambda: None)
    with pytest.raises(ConfigError, match=r"\*args"):

        @nauto.task
        def spread(page: object, *items: str) -> None: ...

    with pytest.raises(ConfigError, match="retries"):
        nauto.task(name="r", retries=11)(lambda page: None)
    with pytest.raises(ConfigError, match="invalid task name"):
        nauto.task(name="has space")(lambda page: None)
    with pytest.raises(ConfigError, match="a lambda task needs a name"):
        nauto.task(lambda page: None)


def test_bind_converts_text_to_the_annotated_types() -> None:
    bound = order.bind(
        {
            "sku": "A1",
            "qty": "3",
            "price": "9.5",
            "gift": "yes",
            "tags": "red, blue",
            "size": "LARGE",
            "mode": "careful",
            "when": "2026-12-11",
            "folder": "exports",
            "options": '{"retries": 2}',
        }
    )
    assert bound == {
        "sku": "A1",
        "qty": 3,
        "price": 9.5,
        "gift": True,
        "tags": ["red", "blue"],
        "size": Size.LARGE,
        "mode": "careful",
        "when": dt.date(2026, 12, 11),
        "folder": Path("exports"),
        "options": {"retries": 2},
    }
    assert order.bind({"sku": "A1", "tags": "", "when": "none"}) == {
        "sku": "A1",
        "tags": None,
        "when": None,
    }, "empty or 'none' gives None for optional inputs"
    assert coerce("", list[str], name="tags") == []
    assert order.bind({"sku": "A1", "tags": '["a,b", "c"]'})["tags"] == ["a,b", "c"]
    assert order.bind({"sku": "A1", "qty": 5})["qty"] == 5, "typed values pass through"


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        ({}, "needs a value for sku"),
        ({"sku": "A1", "quantity": "2"}, "no input named 'quantity'; its inputs are: sku, qty=1"),
        ({"sku": "A1", "qty": "two"}, "'qty' must be an integer"),
        ({"sku": "A1", "gift": "maybe"}, "'gift' must be true or false"),
        ({"sku": "A1", "mode": "slow"}, "'mode' must be one of 'fast', 'careful'"),
        ({"sku": "A1", "size": "medium"}, "'size' must be one of s, l"),
        ({"sku": "A1", "when": "11/12/2026"}, "ISO date"),
        ({"sku": "A1", "options": "[1]"}, "a JSON object"),
    ],
)
def test_bind_reports_bad_inputs(inputs: dict[str, object], message: str) -> None:
    with pytest.raises(InputError, match=message):
        order.bind(inputs)


def test_kwargs_accepts_any_input() -> None:
    @nauto.task
    def anything(page: object, **extra: str) -> None: ...

    assert anything.accepts_any
    assert anything.bind({"whatever": "x"}) == {"whatever": "x"}


def test_unresolvable_annotations_fall_back_gracefully() -> None:
    namespace: dict[str, object] = {}
    exec(  # noqa: S102 - defines a test function with forward references
        "from __future__ import annotations\n"
        "import nauto\n"
        "@nauto.task\n"
        "def t(page: Missing, count: int, other: Unknown = None):\n"
        "    return count\n",
        namespace,
    )
    task = namespace["t"]
    assert isinstance(task, Task)
    assert task.bind({"count": "4", "other": "x"}) == {"count": 4, "other": "x"}


def test_coerce_tuples_and_sets() -> None:
    assert coerce("1,2", tuple[int, int], name="pair") == (1, 2)
    assert coerce("1,2,3", tuple[int, ...], name="many") == (1, 2, 3)
    assert coerce("a,a,b", set[str], name="unique") == {"a", "b"}
    with pytest.raises(InputError, match="needs 2 values"):
        coerce("1", tuple[int, int], name="pair")
