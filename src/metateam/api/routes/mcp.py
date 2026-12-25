"""MCP configuration, catalog, and connectivity."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ...services import mcp_catalog
from ...services.mcp_config import McpServerConfig, load_mcp_config, update_mcp_config
from ...services.mcp_runtime import test_server as mcp_test_server
from ...services.mcp_runtime import tools_public_list as mcp_tools_public_list
from ..schemas import (
    McpCatalogInstallBody,
    McpCatalogUninstallBody,
    McpTestBody,
    McpUpdateBody,
)

router = APIRouter(tags=["mcp"])


@router.get("/api/mcp")
def api_mcp_get() -> dict[str, Any]:
    from ...services.mcp_runtime import get_server_health

    data = load_mcp_config().public_dict()
    health = get_server_health()
    for s in data.get("servers") or []:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "")
        info = health.get(sid) if isinstance(health, dict) else None
        if isinstance(info, dict) and not info.get("ok", True):
            s["ok"] = False
            s["error"] = info.get("error")
            s["health"] = "unhealthy"
        else:
            s["ok"] = True
            s["error"] = None
            s["health"] = "ok"
    data["health"] = health
    return data


@router.put("/api/mcp")
def api_mcp_put(body: McpUpdateBody) -> dict[str, Any]:
    try:
        setup = update_mcp_config(body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"status": "ok", **setup.public_dict()}


@router.post("/api/mcp/test")
def api_mcp_test(body: McpTestBody) -> dict[str, Any]:
    server = McpServerConfig(
        id=body.id or "test",
        name=body.name or body.id or "test",
        transport=body.transport or "stdio",
        command=body.command or "",
        args=list(body.args or []),
        env=dict(body.env or {}),
        url=body.url or "",
        headers=dict(body.headers or {}),
        enabled=True,
    )
    return mcp_test_server(server)


@router.get("/api/mcp/tools")
def api_mcp_tools() -> dict[str, Any]:
    """List tools from enabled MCP servers (does not require chat binding)."""
    try:
        tools = mcp_tools_public_list()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"MCP list_tools failed: {exc}") from exc
    return {"tools": tools, "count": len(tools)}


@router.get("/api/mcp/catalog")
def api_mcp_catalog() -> dict[str, Any]:
    return mcp_catalog.list_catalog()


@router.post("/api/mcp/catalog/install")
def api_mcp_catalog_install(body: McpCatalogInstallBody) -> dict[str, Any]:
    try:
        return mcp_catalog.install_from_catalog(
            body.id,
            args=body.args,
            env=dict(body.env or {}),
        )
    except ValueError as exc:
        raise HTTPException(404 if "没有" in str(exc) else 400, str(exc)) from exc


@router.post("/api/mcp/catalog/uninstall")
def api_mcp_catalog_uninstall(body: McpCatalogUninstallBody) -> dict[str, Any]:
    try:
        return mcp_catalog.uninstall_from_catalog(body.id)
    except ValueError as exc:
        raise HTTPException(404 if "没有" in str(exc) else 400, str(exc)) from exc
