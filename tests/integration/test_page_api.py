"""The Python automation API in a real browser, against the demo site.

Every test runs a task through the shared runner, exactly as ``nauto run`` and the job
service do; assertions inside the task fail the job with the script's traceback.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

import nauto
from nauto import Job, JobResult, Runner
from tests.integration.conftest import BROWSER, CHANNEL

pytestmark = [pytest.mark.integration]
async_test = pytest.mark.asyncio(loop_scope="session")


async def run(runner: Runner, task: nauto.Task[..., Any], **inputs: object) -> JobResult:
    report = await runner.run([Job.of_task(task, inputs)])
    return report.jobs[0]


def ok(result: JobResult) -> None:
    assert result.ok, f"{result.error}\n{result.traceback or ''}"


# ---------------------------------------------------------------- navigation
@nauto.task
def navigation(page: nauto.Page, base: str) -> dict[str, Any]:
    page.goto(f"{base}/index.html")
    assert page.title() == "nauto demo"
    page.assert_title("nauto demo", exact=True)
    page.click("#to-form")
    page.wait_for_url("*/form.html")
    page.assert_url(re.compile(r"/form\.html$"))
    page.back()
    page.assert_url("*/index.html")
    page.forward()
    page.reload(wait_until="domcontentloaded")
    page.goto(f"{base}/redirect?to=/mouse.html")
    page.assert_url("*/mouse.html")
    page.wait_for_load("networkidle")
    return {"url": page.url, "has_arena": "arena" in page.content()}


@async_test
async def test_navigation(runner: Runner, site: str) -> None:
    result = await run(runner, navigation, base=site)
    ok(result)
    assert result.value == {"url": f"{site}/mouse.html", "has_arena": True}
    actions = [step.action for step in result.workflows[0].steps]
    assert actions[:4] == ["goto", "assert_title", "click", "wait_for_url"]


# ---------------------------------------------------------------- forms
@nauto.task
def forms(page: nauto.Page, base: str) -> list[str]:
    page.goto(f"{base}/form.html")
    page.fill("#name", "temporary")
    page.clear("#name")
    page.assert_value("#name", "")
    page.type("#name", "Grace", delay=0.005)
    page.press("#name", "End")
    assert page.value("#name") == "Grace"
    picked = [
        *page.select("#country", "gb"),
        *page.select("#country", index=1),
        *page.select("#country", label="Japan"),
    ]
    page.check("#agree")
    assert page.is_checked("#agree")
    page.uncheck("#agree")
    page.assert_checked("#agree", False)
    page.set_checked("#agree", True)
    page.get_by_role("button", name="Sign up").click()
    page.assert_text("#result", "Welcome, Grace! (Japan)", exact=True)
    page.click("#clear-form")
    page.fill_form(
        {"#name": "Ada", "#email": "ada@example.com", "#country": "ca", "#agree": True},
        submit="#submit",
    )
    page.assert_text("#result", re.compile(r"Welcome, Ada! \(Canada\)"))
    assert page.get_by_label("Email").value() == "ada@example.com"
    return picked


@async_test
async def test_forms(runner: Runner, site: str) -> None:
    result = await run(runner, forms, base=site)
    ok(result)
    assert result.value == ["gb", "ca", "jp"]


# ---------------------------------------------------------------- reading and extraction
@nauto.task
def reading(page: nauto.Page, base: str) -> dict[str, Any]:
    page.goto(f"{base}/shop.html")
    cards = page.all(".product")
    first = cards[0]
    assert first.find("h2").text() == "Teapot"
    assert first.attr("data-sku") == "A1"
    assert first.count(".tag") == 1
    assert first.texts(".tag") == ["kitchen"]
    assert first.extract({"name": "h2"}) == {"name": "Teapot"}
    assert page.count(".product") == 3
    assert page.exists(".product")
    assert not page.exists(".missing")
    assert page.is_visible("#more")
    assert page.is_enabled("#more")
    assert page.attr("#report", "href") == "report.csv"
    assert page.attrs(".product", "data-sku") == ["A1", "B2", "C3"]
    assert "<h2>Mug</h2>" in page.html("[data-sku=C3]")
    # Selectors are strict: "Kettle" is both a product heading and a table cell.
    with pytest.raises(nauto.ActionError) as ambiguous:
        page.get_by_text("Kettle", exact=True).text()
    assert ambiguous.value.code == "AMBIGUOUS_LOCATOR"
    assert str(ambiguous.value).startswith("text text='Kettle': matches 2 elements")
    assert ambiguous.value.details["count"] == 2
    assert page.get_by_text("Kettle", exact=True).first.text() == "Kettle"
    assert page.find(".product").nth(1).find("h2").text() == "Kettle"
    assert page.find(".product").filter(has_text="Mug").attr("data-sku") == "C3"
    assert page.get_by_test_id("nothing").exists() is False
    return {
        "texts": page.texts(".product h2"),
        "links": page.links("#products a")[:1],
        "table": page.table("#stock"),
        "rows": page.table_rows("#stock")[:2],
        "extract": page.extract(
            {
                "title": "h1",
                "prices": [".price"],
                "missing": ".nothing",
                "first": {"sku": ".product::attr(data-sku)", "html": "h1::html"},
                "products": nauto.each(".product", {"name": "h2", "tags": [".tag"]}),
            }
        ),
    }


@async_test
async def test_reading_and_extracting(runner: Runner, site: str) -> None:
    result = await run(runner, reading, base=site)
    ok(result)
    value = result.value
    assert value["texts"] == ["Teapot", "Kettle", "Mug"]
    assert value["links"] == [{"text": "Details", "url": f"{site}/item.html?sku=A1"}]
    assert value["table"] == [
        {"Item": "Teapot", "Stock": "3", "Price": "$25.00"},
        {"Item": "Kettle", "Stock": "0", "Price": "$40.00"},
        {"Item": "Mug", "Stock": "12", "Price": "$8.50"},
    ]
    assert value["rows"] == [["Item", "Stock", "Price"], ["Teapot", "3", "$25.00"]]
    assert value["extract"] == {
        "title": "Demo shop",
        "prices": ["$25.00", "$40.00", "$8.50"],
        "missing": None,
        "first": {"sku": "A1", "html": "Demo shop"},
        "products": [
            {"name": "Teapot", "tags": ["kitchen"]},
            {"name": "Kettle", "tags": ["kitchen", "sale"]},
            {"name": "Mug", "tags": []},
        ],
    }


# ---------------------------------------------------------------- waiting
@nauto.task
def waiting(page: nauto.Page, base: str) -> str:
    page.goto(f"{base}/waits.html")
    page.wait_for("#late")
    page.wait_for("#spinner", "detached")
    assert page.exists("#late", timeout=2)
    page.click("#load")
    page.wait_for_text("loaded")
    page.wait_until(lambda: page.count(".item") == 3, timeout=5, message="three items")
    page.click("#go")
    page.wait_for_url("*?step=2")
    page.wait(0.05)
    return page.text("#data")


@async_test
async def test_waiting(runner: Runner, site: str) -> None:
    result = await run(runner, waiting, base=site)
    ok(result)
    assert result.value == "loaded"


# ---------------------------------------------------------------- mouse, keyboard, events
@nauto.task
def pointer_and_keys(page: nauto.Page, base: str) -> None:
    page.goto(f"{base}/mouse.html")
    page.click("#click-pad", modifiers=["Shift"])
    page.right_click("#right-pad")
    page.double_click("#double-pad")
    page.hover("#hover-pad")
    box = page.find("#press-pad").box()
    assert box is not None
    page.mouse_move(box["x"] + 10, box["y"] + 10)
    page.mouse_down()
    page.assert_text("#button-state", "down")
    page.mouse_up()
    page.drag_to("#card", "#done")
    page.scroll_into_view("#done")
    page.scroll_by(0, 100)
    page.goto(f"{base}/events.html")
    page.dispatch("#widget", "nauto:ping", "pong")
    page.focus("#field")
    page.type_text("typed")
    page.press_key("Tab")
    page.goto(f"{base}/form.html")
    page.focus("#bio")
    page.key_down("Shift")
    page.assert_text("#shift", "yes")
    page.key_up("Shift")


@async_test
async def test_pointer_keyboard_and_events(runner: Runner, site: str) -> None:
    result = await run(runner, pointer_and_keys, base=site)
    ok(result)


@nauto.task
def pointer_results(page: nauto.Page, base: str) -> dict[str, str]:
    page.goto(f"{base}/mouse.html")
    page.click("#click-pad", modifiers=["Shift"])
    page.right_click("#right-pad")
    page.double_click("#double-pad")
    page.hover("#hover-pad")
    page.drag_to("#card", "#done")
    page.find("#done").wait_for()
    out = {
        name: page.text(f"#{name}")
        for name in ("clicks", "right-clicks", "double-clicks", "hovered", "modifiers", "dropped")
    }
    page.goto(f"{base}/events.html")
    page.dispatch("#widget", "nauto:ping", "pong")
    page.find("#field").focus()
    page.find("#field").fill("changed")
    page.find("#field").blur()
    out["custom"] = page.text("#custom")
    out["changed"] = page.text("#changed")
    return out


@async_test
async def test_pointer_results(runner: Runner, site: str) -> None:
    result = await run(runner, pointer_results, base=site)
    ok(result)
    assert result.value == {
        "clicks": "1",
        "right-clicks": "1",
        "double-clicks": "1",
        "hovered": "yes",
        "modifiers": "shift",
        "dropped": "Write tests -> done",
        "custom": "ping pong",
        "changed": "yes",
    }


# ---------------------------------------------------------------- frames, tabs, dialogs, files
@nauto.task
def shop_features(page: nauto.Page, base: str, upload_dir: str) -> dict[str, Any]:
    page.goto(f"{base}/shop.html")
    checkout = page.frame("#checkout")
    checkout.fill("#card", "4242 4242 4242 4242")
    checkout.click("#pay")
    paid = checkout.text("#paid")

    page.click("#open-help")
    help_page = page.browser.next_page()
    help_title = help_page.text("#help")
    help_page.close()

    page.click("#coupon")  # dialogs are dismissed by default
    cancelled = page.text("#code")
    page.on_dialog("accept", text="SAVE10")
    page.click("#coupon")
    page.click("#empty")

    folder = Path(upload_dir)
    files = [folder / "a.txt", folder / "b.txt"]
    for file in files:
        file.write_text(file.name, encoding="utf-8")
    page.upload("#upload", [str(file) for file in files])

    download = page.download("#report")
    return {
        "paid": paid,
        "help": help_title,
        "cancelled": cancelled,
        "coupon": page.text("#code"),
        "emptied": page.text("#emptied"),
        "dialogs": page.dialogs,
        "files": page.text("#files"),
        "download": [download.kind, download.read_bytes().decode()],
        "pages": len(page.browser.pages),
    }


@async_test
async def test_frames_tabs_dialogs_and_files(runner: Runner, site: str, tmp_path: Path) -> None:
    result = await run(runner, shop_features, base=site, upload_dir=str(tmp_path))
    ok(result)
    assert result.value == {
        "paid": "paid with 4242",
        "help": "How to shop",
        "cancelled": "(cancelled)",
        "coupon": "SAVE10",
        "emptied": "yes",
        "dialogs": ["Coupon code?", "Coupon code?", "Empty the cart?"],
        "files": "a.txt, b.txt",
        "download": ["download", "item,stock\nTeapot,3\nKettle,0\nMug,12\n"],
        "pages": 1,
    }


# ---------------------------------------------------------------- network
@nauto.task
def network(page: nauto.Page, base: str) -> dict[str, Any]:
    page.goto(f"{base}/shop.html")
    page.capture_responses("*/products.json*")
    page.click("#more")
    captured = page.wait_for_response("*/products.json*")
    page.mock(
        "*/products.json*", json={"products": [{"sku": "Z9", "name": "Mocked", "price": "$1"}]}
    )
    page.click("#more")
    page.wait_for_text("Mocked")

    fetched = page.fetch(f"{base}/data.json")
    page.goto(f"{base}/set-cookie?value=abc")
    echoed = page.fetch(f"{base}/show-cookie").text()
    redirected = page.fetch(f"{base}/redirect?to=/data.json")

    page.goto(f"{base}/waits.html")
    page.block_urls("*/data.json")
    page.click("#load")
    page.wait(0.3)
    return {
        "captured": [captured.status, captured.json()["products"][0]["sku"], captured.ok],
        "fetched": fetched.json()["message"],
        "cookie": "token=abc" in echoed,
        "redirected": [redirected.status, redirected.url.endswith("/data.json")],
        "blocked": page.text("#data"),
        "responses": len(page.responses()),
    }


@async_test
async def test_network_tools(runner: Runner, site: str) -> None:
    result = await run(runner, network, base=site)
    ok(result)
    assert result.value == {
        "captured": [200, "D4", True],
        "fetched": "loaded",
        "cookie": True,
        "redirected": [200, True],
        "blocked": "none",
        "responses": 1,
    }


# ---------------------------------------------------------------- session, JS, artifacts
@nauto.task
def session_tools(page: nauto.Page, base: str, state: str) -> dict[str, Any]:
    browser = page.browser
    browser.add_init_script("window.injected = 'yes'")
    browser.add_cookies([{"name": "flavour", "value": "mint", "url": base}])
    page.goto(f"{base}/show-cookie")
    cookie_text = page.text("#cookie")
    saved = browser.save_state(state)
    extra = browser.new_page()
    extra.goto(f"{base}/index.html")
    count = len(browser.pages)
    extra.close()
    names = sorted(cookie["name"] for cookie in browser.cookies())
    browser.clear_cookies()
    shot = page.screenshot("whole", full_page=True)
    part = page.screenshot("heading", selector="#cookie")
    html = page.save_html()
    return {
        "cookie": cookie_text,
        "saved": Path(saved).exists(),
        "pages": count,
        "names": names,
        "after_clear": browser.cookies(),
        "injected": page.evaluate("window.injected"),
        "double": page.evaluate("x => x * 2", 21),
        "element": page.find("#cookie").evaluate("e => e.id"),
        "artifacts": [shot.kind, part.kind, html.kind, html.name.endswith(".html")],
    }


@async_test
async def test_session_javascript_and_artifacts(runner: Runner, site: str, tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    result = await run(runner, session_tools, base=site, state=str(state))
    ok(result)
    assert result.value == {
        "cookie": "flavour=mint",
        "saved": True,
        "pages": 2,
        "names": ["flavour"],
        "after_clear": [],
        "injected": "yes",
        "double": 42,
        "element": "cookie",
        "artifacts": ["screenshot", "screenshot", "snapshot", True],
    }
    assert "flavour" in state.read_text(encoding="utf-8")


@pytest.mark.skipif(BROWSER != "chromium", reason="PDFs are a Chromium feature")
@async_test
async def test_pdf(runner: Runner, site: str) -> None:
    @nauto.task
    def pdf(page: nauto.Page, base: str) -> list[object]:
        page.goto(f"{base}/index.html")
        artifact = page.pdf("home")
        return [artifact.kind, artifact.read_bytes()[:5].decode()]

    result = await run(runner, pdf, base=site)
    ok(result)
    assert result.value == ["pdf", "%PDF-"]


# ---------------------------------------------------------------- errors
@nauto.task
def errors(page: nauto.Page, base: str) -> dict[str, str]:
    page.goto(f"{base}/form.html")
    out: dict[str, str] = {}
    try:
        page.click("#missing", timeout=0.3)
    except nauto.TimeoutError as exc:
        out["timeout"] = str(exc)
    try:
        page.assert_text("#result", "never", timeout=0.3)
    except nauto.CheckError as exc:
        out["check"] = str(exc).split(":")[0]
    try:
        page.goto("file:///etc/passwd")
    except nauto.PolicyViolationError as exc:
        out["policy"] = str(exc)
    try:
        page.select("#country")
    except ValueError as exc:
        out["value"] = str(exc)
    return out


@async_test
async def test_errors_are_nautos_own(runner: Runner, site: str) -> None:
    result = await run(runner, errors, base=site)
    ok(result)
    assert result.value == {
        "timeout": "click #missing: timed out after 0.3s",
        "check": "assert_text #result",
        "policy": "URL scheme 'file' is not allowed: file:///etc/passwd",
        "value": "select() needs a value, label or index",
    }
    failed = [step for step in result.workflows[0].steps if step.status.value == "failed"]
    assert [step.action for step in failed] == ["click", "assert_text", "goto", "select"]


# ---------------------------------------------------------------- outside the runner
def test_standalone_browser_session(site: str, tmp_path: Path) -> None:
    with nauto.browser(
        headless=True, browser=BROWSER, channel=CHANNEL, artifacts_dir=tmp_path
    ) as browser:
        page = browser.page
        page.goto(f"{site}/index.html")
        title = page.title()
        shot = page.screenshot("home")
        nauto.log("logged inside a session")
    assert title == "nauto demo"
    assert shot.path is not None
    assert shot.path.is_file()
    assert shot.path.parent.parent == tmp_path


@async_test
async def test_async_browser_session(site: str) -> None:
    async with nauto.async_browser(
        headless=True, browser=BROWSER, channel=CHANNEL, artifacts_dir=None
    ) as browser:
        await browser.page.goto(f"{site}/shop.html")
        names = await browser.page.texts(".product h2")
    assert names == ["Teapot", "Kettle", "Mug"]
