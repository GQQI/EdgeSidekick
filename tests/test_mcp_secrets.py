# -*- coding: utf-8 -*-
"""Masked MCP headers must become the stored Authorization before a real call."""

from __future__ import annotations

from metateam.extensions.mcp.mcp_config import McpServerConfig, McpSetup, hydrate_server
from metateam.services import mcp_runtime as rt


def test_runtime_facade_exposes_health_for_tests():
    assert hasattr(rt, "_unhealthy_until")
    assert hasattr(rt, "_preflight_server")
    assert hasattr(rt, "_stdio_command_args")
    rt._unhealthy_until.clear()


def test_hydrate_restores_masked_authorization(monkeypatch):
    stored = McpServerConfig(
        id="remote",
        name="remote",
        transport="http",
        url="https://mcp.example.com/mcp",
        headers={"Authorization": "Bearer stored-token"},
        env={"API_KEY": "stored-key"},
    )
    monkeypatch.setattr(
        "metateam.extensions.mcp.mcp_config.load_mcp_config",
        lambda user_id=None: McpSetup(servers=[stored]),
    )
    incoming = McpServerConfig(
        id="remote",
        name="remote",
        transport="http",
        url="https://mcp.example.com/mcp",
        headers={"Authorization": "***"},
        env={"API_KEY": "***"},
    )
    out = hydrate_server(incoming)
    assert out.headers["Authorization"] == "Bearer stored-token"
    assert out.env["API_KEY"] == "stored-key"


def test_hydrate_keeps_a_newly_typed_authorization(monkeypatch):
    stored = McpServerConfig(
        id="remote",
        name="remote",
        transport="http",
        url="https://mcp.example.com/mcp",
        headers={"Authorization": "Bearer stored-token"},
    )
    monkeypatch.setattr(
        "metateam.extensions.mcp.mcp_config.load_mcp_config",
        lambda user_id=None: McpSetup(servers=[stored]),
    )
    incoming = McpServerConfig(
        id="remote",
        name="remote",
        transport="http",
        url="https://mcp.example.com/mcp",
        headers={"Authorization": "Bearer typed-token"},
    )
    out = hydrate_server(incoming)
    assert out.headers["Authorization"] == "Bearer typed-token"
