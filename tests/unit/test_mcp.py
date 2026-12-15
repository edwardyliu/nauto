"""The MCP server's tools, gates and errors, with the in-memory fake driver."""

from __future__ import annotations

import json
from pathlib import Path

import mcp
import pytest

from nauto import RunnerConfig
from nauto.mcp.server import ServerOptions, build_server

TOOLS = [
    "browser_close",
    "browser_open",
    "browser_sessions",
    "browser_tabs",
    "check",
    "click",
    "drag",
    "expect",
    "export_script",
    "extract",
    "fill_form",
    "handle_dialog",
    "hover",
    "navigate",
    "navigate_back",
    "page_snapshot",
    "press_key",
    "read_text",
    "reload",
    "run_steps",
    "screenshot",
    "select_option",
    "type",
    "upload_file",
    "validate_script",
    "wait_for",
]


def fake(**options: object) -> ServerOptions:
    config = RunnerConfig(driver="fake", screenshot_on_failure=False)
    return ServerOptions(config=config, **options)  # type: ignore[arg-type]


def text(result: object) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)  # type: ignore[attr-defined]


async def test_the_tool_list_is_stable() -> None:
    async with mcp.Client(build_server(fake())) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert sorted(tools) == TOOLS
    assert tools["click"].input_schema["required"] == ["session", "target"]
    assert tools["page_snapshot"].annotations is not None
    assert tools["page_snapshot"].annotations.read_only_hint is True
    assert "ref" in (tools["click"].input_schema["properties"]["target"]["description"] or "")


async def test_code_tools_need_flags() -> None:
    async with mcp.Client(build_server(fake(allow_code=True, allow_evaluate=True))) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert {"run_script", "evaluate"} <= names


async def test_sessions_and_structured_errors() -> None:
    async with mcp.Client(build_server(fake())) as client:
        opened = json.loads(text(await client.call_tool("browser_open", {"name": "one"})))
        assert opened["id"] == "s1"
        assert "pdf" in opened["capabilities"]
        missing = await client.call_tool("navigate", {"session": "nope", "url": "https://a.test"})
        assert missing.is_error
        error = json.loads(text(missing).split(": ", 1)[1])
        assert error["code"] == "SESSION_NOT_FOUND"
        assert error["hint"]
        page = await client.call_tool("navigate", {"session": "one", "url": "https://a.test/x"})
        assert json.loads(text(page))["url"] == "https://a.test/x"
        blocked = await client.call_tool(
            "navigate", {"session": "one", "url": "file:///etc/passwd"}
        )
        assert json.loads(text(blocked).split(": ", 1)[1])["code"] == "POLICY_BLOCKED"
        listed = json.loads(text(await client.call_tool("browser_sessions", {})))
        assert [s["name"] for s in (listed if isinstance(listed, list) else [listed])] == ["one"]
        await client.call_tool("browser_close", {"session": "one"})


async def test_uploads_are_confined(tmp_path: Path) -> None:
    allowed = tmp_path / "ok"
    allowed.mkdir()
    (allowed / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("s", encoding="utf-8")
    async with mcp.Client(build_server(fake(allow_paths=(allowed,)))) as client:
        await client.call_tool("browser_open", {"name": "u"})
        ok = await client.call_tool(
            "upload_file", {"session": "u", "target": "#f", "paths": [str(allowed / "a.txt")]}
        )
        assert not ok.is_error, text(ok)
        refused = await client.call_tool(
            "upload_file", {"session": "u", "target": "#f", "paths": [str(tmp_path / "secret.txt")]}
        )
        assert refused.is_error
        assert "outside the directories" in text(refused)


async def test_page_content_is_marked_untrusted() -> None:
    async with mcp.Client(build_server(fake())) as client:
        await client.call_tool("browser_open", {"name": "t"})
        read = text(await client.call_tool("read_text", {"session": "t", "target": "h1"}))
    assert read.startswith('<page-content untrusted="true">')


async def test_resources_and_script_checks() -> None:
    async with mcp.Client(build_server(fake())) as client:
        uris = {str(r.uri) for r in (await client.list_resources()).resources}
        assert {
            "nauto://reference/actions",
            "nauto://reference/api",
            "nauto://reference/errors",
            "nauto://browsers",
        } <= uris
        assert {uri for uri in uris if uri.startswith("nauto://skills/")}
        api = (await client.read_resource("nauto://reference/api")).contents[0]
        assert "snapshot" in api.text  # type: ignore[union-attr]
        checked = await client.call_tool(
            "validate_script",
            {"source": "import nauto\n\n@nauto.task\ndef go(page, url: str = 'x') -> None: ...\n"},
        )
        assert json.loads(text(checked))["tasks"] == [{"name": "go", "inputs": ["url"]}]
        broken = await client.call_tool("validate_script", {"source": "def (:"})
        assert broken.is_error
        assert "PARSE_ERROR" in text(broken)


@pytest.mark.parametrize("host", ["0.0.0.0", "10.0.0.5"])
def test_http_needs_a_token_beyond_loopback(host: str) -> None:
    from nauto import ConfigError
    from nauto.mcp.server import serve

    with pytest.raises(ConfigError, match="without --token"):
        serve(fake(), transport="http", host=host)
