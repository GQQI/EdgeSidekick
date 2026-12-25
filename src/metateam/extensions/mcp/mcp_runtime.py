"""MCP client facade.

Connection, launch checks, health, and tool registration live in sibling
modules. This module re-exports them so existing imports keep working,
including the private names tests reset between cases.
"""

from __future__ import annotations

from .bind import register_mcp_tools, tools_public_list
from .health import (
    _clear_unhealthy,
    _is_unhealthy,
    _mark_unhealthy,
    _unhealthy_announced,
    _unhealthy_reason,
    _unhealthy_until,
    get_server_health,
)
from .launch import _preflight_server, _stdio_command_args
from .session import (
    McpToolInfo,
    _call_tool_async,
    _format_mcp_exc,
    _list_tools_async,
    _mcp_available,
    _open_session,
    _run_coro,
    call_tool,
    list_enabled_tools,
    mcp_tool_name,
    test_server,
)

__all__ = [
    "McpToolInfo",
    "call_tool",
    "get_server_health",
    "list_enabled_tools",
    "mcp_tool_name",
    "register_mcp_tools",
    "test_server",
    "tools_public_list",
]
