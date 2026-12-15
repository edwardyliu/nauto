"""The synchronous API is generated from the asynchronous one and must match it."""

from __future__ import annotations

import inspect
import shutil

import pytest

from nauto.api import _generate, aio, sync


def test_checked_in_sync_module_is_up_to_date() -> None:
    if shutil.which("ruff") is None:
        pytest.skip("ruff is needed to format the generated module")
    expected = _generate.render()
    actual = _generate.TARGET.read_text(encoding="utf-8")
    assert actual == expected, "run: python -m nauto.api._generate"


@pytest.mark.parametrize(("async_name", "sync_name"), list(_generate.CLASSES.items()))
def test_every_public_member_has_a_twin_with_the_same_signature(
    async_name: str, sync_name: str
) -> None:
    async_cls = getattr(aio, async_name)
    sync_cls = getattr(sync, sync_name)
    for name, member in _generate._members(async_cls):
        twin = getattr(sync_cls, name, None)
        assert twin is not None, f"{sync_name}.{name} is missing"
        if isinstance(member, property):
            assert isinstance(inspect.getattr_static(sync_cls, name), property)
            continue
        expected = [
            (p.name, p.kind, p.default) for p in inspect.signature(member).parameters.values()
        ]
        actual = [(p.name, p.kind, p.default) for p in inspect.signature(twin).parameters.values()]
        assert actual == expected, f"{sync_name}.{name} signature differs"
        assert inspect.getdoc(twin), f"{sync_name}.{name} has no documentation"


def test_sync_page_has_a_threaded_wait_until() -> None:
    assert "wait_until" in vars(sync.Page.__mro__[1])  # SyncPageExtras
    async_doc = inspect.getdoc(aio.AsyncPage.wait_until)
    assert inspect.getdoc(sync.Page.wait_until) == async_doc


def test_escape_hatches_exist_only_in_the_async_api() -> None:
    assert hasattr(aio.AsyncPage, "native")
    assert hasattr(aio.AsyncBrowser, "native")
    assert not hasattr(sync.Page, "native")
    assert not hasattr(sync.Browser, "native")
    assert hasattr(sync.Element, "locator"), "locators are plain values, fine in sync code"
