"""Every action group against the demo site in a real browser."""

from __future__ import annotations

import pytest

from nauto import Runner, Status
from tests.integration.conftest import failures, run_script

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]


async def test_navigation_and_history(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/index.html")
assert_title("nauto demo", exact=True)
click("#to-form")
wait_for_url("*/form.html")
assert_url("${base}/form.html")
back()
assert_url("*/index.html")
forward()
assert_title("Sign-up form")
reload(wait_until="domcontentloaded")
goto("${base}/redirect?to=/mouse.html")
assert_url("*/mouse.html")
""",
    )
    assert result.ok, failures(result)


async def test_form_inputs(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/form.html")
fill("#name", "temporary")
clear("#name")
assert_value("#name", "")
type("#name", "Grace", delay=0.01)
focus("#email")
type("grace@example.com")
select("#country", "gb")
assert_value("#country", "gb")
select("#country", index=1)
assert_value("#country", "ca")
select("#country", text="Japan")
check("#agree")
uncheck("#agree")
click("#submit")
assert_text("#result", "Please accept the terms")
check("#agree")
press("#name", "Enter")
assert_text("#result", "Welcome, Grace! (Japan)", exact=True)
click("#clear-form")
assert_value("#name", "")
""",
    )
    assert result.ok, failures(result)


async def test_keyboard(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/form.html")
press("#name", "Shift+KeyA")
type("#name", "da")
assert_value("#name", "Ada")
press("#name", "Backspace")
assert_value("#name", "Ad")
press("#name", "Control+A")
press("#name", "Delete")
assert_value("#name", "")
key_down("Shift")
assert_text("#shift", "yes")
assert_text("#last-key", "Shift")
key_up("Shift")
assert_text("#shift", "no")
press("ArrowDown")
assert_text("#last-key", "ArrowDown")
""",
    )
    assert result.ok, failures(result)


async def test_mouse(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/mouse.html")
click("#click-pad")
click("#click-pad", x=5, y=5, modifiers="Alt")
assert_text("#modifiers", "alt")
click("#click-pad", click_count=2)
assert_text("#clicks", "4", exact=True)
right_click("#right-pad")
click("#right-pad", button="right")
assert_text("#right-clicks", "2", exact=True)
double_click("#double-pad")
assert_text("#double-clicks", "1", exact=True)
hover("#hover-pad", x=10, y=10)
assert_text("#hovered", "yes")
mouse_down("#press-pad")
assert_text("#button-state", "down")
mouse_up()
assert_text("#button-state", "up")
drag("#box", 50, 30, steps=5)
assert_text("#box-pos", "70,50", exact=True)
mouse_move(10, 10)
drag_and_drop("#card", "#done")
assert_text("#dropped", "Write tests -> done")
assert_count("#done #card", 1)
""",
    )
    assert result.ok, failures(result)


async def test_waits(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/waits.html", wait_until="commit")
wait_for_load_state("domcontentloaded")
wait_for("#late", "visible")
wait_for("#spinner", "detached")
assert_hidden("#spinner")
click("#load")
wait_for_load_state("networkidle")
assert_count("li.item", 3)
click("#go")
wait_for_url("*?step=2", timeout=3)
sleep(0.1)
goto("${base}/slow?ms=400")
assert_text("body", "slept")
""",
    )
    assert result.ok, failures(result)


async def test_failed_waits_and_assertions_report_clearly(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/form.html")
wait_for("#never", timeout=0.3, optional=True)
assert_text("h1", "Nope", timeout=0.3, optional=True)
assert_url("*/other.html", timeout=0.3, optional=True)
assert_title("Other", timeout=0.3, optional=True)
assert_count("input", 99, timeout=0.3, optional=True)
click("#never", timeout=0.3)
log("not reached")
""",
    )
    steps = result.workflows[0].steps
    assert result.status is Status.FAILED
    assert [s.status for s in steps[1:6]] == [Status.IGNORED] * 5
    assert "timed out after 0.3s" in (steps[1].error or "")
    assert steps[1].code == "ELEMENT_NOT_FOUND"
    assert steps[1].hint is not None
    assert (steps[2].error or "").startswith("assertion failed:")
    assert "does not match '*/other.html'" in (steps[3].error or "")
    assert steps[6].status is Status.FAILED
    assert steps[7].status is Status.SKIPPED
    assert result.outputs == ()


async def test_events_and_scrolling(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/events.html")
dispatch("#widget", "nauto:ping", init={"detail": "hello"})
assert_text("#custom", "ping hello")
dispatch("#widget", "nauto:ping")
assert_text("#custom", "ping", exact=True)
focus("#field")
assert_text("#focused", "yes")
fill("#field", "x")
dispatch("#field", "change")
assert_text("#changed", "yes")
dispatch("#widget", "click")
scroll(dy=600)
scroll("#footer")
assert_visible("#footer")
""",
    )
    assert result.ok, failures(result)


async def test_extract_and_artifacts(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/waits.html")
click("#load")
assert_count("li.item", 3)
extract("li.item", "first")
extract("li.item", "every", all=True, separator="|")
extract("#load", "kind", attribute="id")
extract("li.item", "classes", attribute="class", all=True, separator=",")
log("${first} ${every} ${kind} ${classes}")
snapshot()
screenshot("page", full_page=True)
screenshot("button", selector="#load")
""",
    )
    assert result.ok, failures(result)
    assert result.outputs == ("alpha alpha|beta|gamma load item,item,item",)
    names = [artifact.name for artifact in result.artifacts]
    assert names == ["001-Waiting-games.html", "002-page.png", "003-button.png"]
    snapshot, page, button = result.artifacts
    assert snapshot.data is not None
    assert b"Waiting games" in snapshot.data
    assert page.data is not None
    assert page.data.startswith(b"\x89PNG")
    assert button.size < page.size


async def test_legacy_xpath_selectors(runner: Runner, site: str) -> None:
    result = await run_script(
        runner,
        site,
        """
goto("${base}/mouse.html")
click("//div[@id='click-pad']")
click("xpath=//div[@id='click-pad']")
click("(//div[contains(@class, 'pad')])[1]")
assert_text("/html/body//span[@id='clicks']", "3", exact=True)
""",
    )
    assert result.ok, failures(result)
