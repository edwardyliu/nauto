"""The MCP server end to end: an MCP client over stdio drives a real browser through the
demo site, then the script it exports runs on its own with ``nauto run``."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import mcp
import pytest
from mcp.client.stdio import StdioServerParameters

from tests.integration.conftest import BROWSER, CHANNEL
from tests.support import REPO

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="function")]

NAME = CHANNEL or BROWSER


def text(result: object) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)  # type: ignore[attr-defined]


async def test_an_agent_fills_the_form_and_exports_a_script(site: str, tmp_path: Path) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "nauto.cli", "mcp", "--browser", NAME],
        env={**os.environ, "NAUTO_HEADLESS": "1"},
        cwd=str(REPO),
    )
    async with mcp.Client(server) as client:
        assert "page_snapshot" in {tool.name for tool in (await client.list_tools()).tools}
        await client.call_tool("browser_open", {"name": "agent"})
        await client.call_tool("navigate", {"session": "agent", "url": f"{site}/form.html"})
        snapshot = text(await client.call_tool("page_snapshot", {"session": "agent"}))
        assert snapshot.startswith('<page-content untrusted="true">')

        def ref(label: str) -> str:
            match = re.search(rf"{re.escape(label)}.*?\[ref=(e\d+)\]", snapshot)
            assert match is not None, snapshot
            return match[1]

        filled = await client.call_tool(
            "fill_form",
            {
                "session": "agent",
                "fields": [
                    {"target": ref('textbox "Name"'), "value": "Grace"},
                    {"target": ref('combobox "Country"'), "value": "Canada"},
                    {"target": ref('checkbox "I agree to the terms"'), "value": True},
                ],
                "submit": ref('button "Sign up"'),
            },
        )
        assert not filled.is_error, text(filled)
        checked = await client.call_tool(
            "expect",
            {
                "session": "agent",
                "condition": "text",
                "target": "#result",
                "value": "Welcome, Grace! (Canada)",
            },
        )
        assert text(checked) == "ok"
        wrong = await client.call_tool(
            "expect",
            {
                "session": "agent",
                "condition": "text",
                "target": "#result",
                "value": "Nope",
                "timeout": 0.5,
            },
        )
        assert wrong.is_error
        assert json.loads(text(wrong).split(": ", 1)[1])["code"] == "CHECK_FAILED"
        script = text(
            await client.call_tool("export_script", {"session": "agent", "name": "sign up"})
        )
        await client.call_tool("browser_close", {"session": "agent"})

    path = tmp_path / "sign_up.py"
    path.write_text(script, encoding="utf-8")
    assert "page.ref" not in script
    replay = await asyncio.to_thread(_replay, path)
    assert replay.returncode == 0, replay.stdout + replay.stderr
    assert "1 passed" in replay.stdout


def _replay(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own interpreter and arguments
        [sys.executable, "-m", "nauto.cli", "run", str(path), "--headless", "--browser", NAME],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
        cwd=path.parent,
    )
