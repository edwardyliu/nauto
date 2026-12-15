"""nauto's MCP server (``nauto mcp``): live browser sessions as tools for AI agents.

Install with ``pip install 'nauto[mcp]'``. See :mod:`nauto.mcp.server` and docs/MCP.md.
"""

from __future__ import annotations

__all__ = ["ServerOptions", "build_server"]


def __getattr__(name: str) -> object:
    if name in __all__:
        from nauto.mcp import server

        return getattr(server, name)
    raise AttributeError(f"module 'nauto.mcp' has no attribute {name!r}")
