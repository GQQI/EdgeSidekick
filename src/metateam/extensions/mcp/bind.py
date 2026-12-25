"""Register discovered MCP tools on the agent tool registry."""

from __future__ import annotations

from typing import Any, Callable, Optional

from .mcp_config import McpServerConfig, McpSetup, load_mcp_config
from .session import call_tool, list_enabled_tools


def register_mcp_tools(
    registry: Any,
    *,
    Tool: Any,
    setup: Optional[McpSetup] = None,
    server_ids: Optional[list[str]] = None,
) -> int:
    """Register MCP tools into the agent ToolRegistry.

    Always Ask-First for MCP (external side effects). Callers pass
    ``server_ids`` to bind a subset of enabled servers for this session.
    """
    if hasattr(registry, "drop_prefix"):
        registry.drop_prefix("mcp_")
    cfg = setup or load_mcp_config()
    by_id = {s.id: s for s in cfg.servers}
    tools = list_enabled_tools(cfg, server_ids=server_ids)
    count = 0
    for info in tools:
        server = by_id.get(info.server_id)
        if not server:
            continue

        def _make(srv: McpServerConfig, tname: str) -> Callable[..., str]:
            def _fn(**kwargs: Any) -> str:
                return call_tool(srv, tname, dict(kwargs))

            return _fn

        schema = info.input_schema if isinstance(info.input_schema, dict) else {
            "type": "object",
            "properties": {},
        }
        if schema.get("type") != "object":
            schema = {"type": "object", "properties": {}, "description": info.description}

        registry.register(
            Tool(
                info.qualified,
                f"[MCP:{info.server_name}] {info.description}",
                schema,
                _make(server, info.name),
                parallel_safe=False,
                requires_approval=True,
                readonly=False,
            )
        )
        count += 1
    return count


def tools_public_list(
    setup: Optional[McpSetup] = None,
    *,
    server_ids: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Serialize enabled MCP tools for /api/mcp/tools."""
    return [
        {
            "server_id": t.server_id,
            "server_name": t.server_name,
            "name": t.name,
            "qualified": t.qualified,
            "description": t.description,
            "input_schema": t.input_schema,
        }
        for t in list_enabled_tools(setup, server_ids=server_ids)
    ]
