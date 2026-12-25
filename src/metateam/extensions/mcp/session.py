"""Open an MCP session and list or call its tools.

Stdio, SSE, and streamable HTTP share one entry point. Remote headers and
stdio env values that the settings API masks as ``***`` are restored from the
saved config before the client connects.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional

from .health import _clear_unhealthy, _is_unhealthy, _mark_unhealthy
from .launch import _preflight_server, _stdio_command_args, mcp_child_env
from .mcp_config import McpServerConfig, McpSetup, hydrate_server, load_mcp_config

_log = logging.getLogger("metateam.mcp")

_SAFE_NAME = re.compile(r"[^a-zA-Z0-9_]+")


def _is_benign_stdio_pipe_error(exc: BaseException | None) -> bool:
    """True for Windows Proactor pipe resets when an MCP stdio child dies."""
    if exc is None:
        return False
    if isinstance(exc, ConnectionResetError):
        return True
    if isinstance(exc, BrokenPipeError):
        return True
    if isinstance(exc, OSError):
        winerr = getattr(exc, "winerror", None)
        if winerr == 10054:  # WSAECONNRESET
            return True
        if getattr(exc, "errno", None) in (104, 54):
            return True
    sub = getattr(exc, "exceptions", None)
    if sub:
        try:
            return all(_is_benign_stdio_pipe_error(e) for e in sub)
        except Exception:  # noqa: BLE001
            return False
    return False


def _install_quiet_stdio_pipe_handler() -> None:
    """Swallow benign pipe-reset callbacks for the current running loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    prev = loop.get_exception_handler()

    def _handler(loop: asyncio.AbstractEventLoop, context: dict) -> None:
        exc = context.get("exception")
        if _is_benign_stdio_pipe_error(exc if isinstance(exc, BaseException) else None):
            _log.debug("MCP stdio pipe closed (ignored): %s", exc)
            return
        msg = str(context.get("message") or "")
        if exc is None and "_call_connection_lost" in msg:
            _log.debug("MCP stdio connection_lost (ignored): %s", msg)
            return
        if prev is not None:
            prev(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(_handler)


def _format_mcp_exc(exc: BaseException) -> str:
    """Flatten ExceptionGroup / TaskGroup errors into a readable one-liner."""
    parts: list[str] = []

    def _walk(e: BaseException) -> None:
        sub = getattr(e, "exceptions", None)
        if sub:
            for child in sub:
                if isinstance(child, BaseException):
                    _walk(child)
            return
        parts.append(f"{type(e).__name__}: {e}")

    try:
        _walk(exc)
    except Exception:  # noqa: BLE001
        parts = [str(exc)]
    msg = "; ".join(parts) if parts else str(exc)
    if "list_resources" in msg or "has no attribute 'list_resources'" in msg:
        msg = (
            f"{msg} — mcp-server-sqlite is incompatible with the mcp 2.x SDK. "
            "Use uvx --with 'mcp<2' mcp-server-sqlite (catalog default), then re-test."
        )
    return msg[:500]


def _run_coro(coro: Any, timeout: float = 120.0) -> Any:
    """Run an async MCP coroutine from sync code with a hard timeout.

    FastAPI sync routes and Agent.__init__ often have no running event loop.
    A daemon thread keeps a hung stdio MCP (npx install / EPERM) from pinning
    the caller's thread pool.
    """

    box: dict[str, Any] = {}
    done = threading.Event()

    def _runner() -> None:
        async def _wrapped() -> Any:
            _install_quiet_stdio_pipe_handler()
            return await coro

        try:
            box["value"] = asyncio.run(_wrapped())
        except BaseException as exc:  # noqa: BLE001
            box["exc"] = exc
        finally:
            done.set()

    threading.Thread(target=_runner, name="sidekick-mcp", daemon=True).start()
    if not done.wait(timeout=timeout):
        raise TimeoutError(f"MCP operation timed out after {timeout:.0f}s")
    if "exc" in box:
        raise box["exc"]
    return box.get("value")


def mcp_tool_name(server_id: str, tool_name: str) -> str:
    sid = _SAFE_NAME.sub("_", server_id).strip("_") or "srv"
    tname = _SAFE_NAME.sub("_", tool_name).strip("_") or "tool"
    return f"mcp_{sid}_{tname}"[:64]


@dataclass
class McpToolInfo:
    server_id: str
    server_name: str
    name: str
    qualified: str
    description: str
    input_schema: dict[str, Any]


def _mcp_available() -> bool:
    try:
        import mcp  # noqa: F401

        return True
    except ImportError:
        return False


@asynccontextmanager
async def _open_session(server: McpServerConfig) -> AsyncIterator[Any]:
    from mcp import ClientSession

    server = hydrate_server(server)
    transport = server.normalized_transport()
    if transport in ("http", "sse"):
        from ...core.netguard import blocked_http_reason

        reason = blocked_http_reason(server.url, allow_loopback=False)
        if reason:
            raise ValueError(
                f"MCP remote URL blocked ({reason}); use stdio for local servers"
            )

    if transport == "stdio":
        from mcp import StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = mcp_child_env(server)
        launch_cmd, launch_args = _stdio_command_args(server)
        params = StdioServerParameters(
            command=launch_cmd,
            args=list(launch_args),
            env=env,
        )
        _install_quiet_stdio_pipe_handler()
        yielded = False
        try:
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yielded = True
                    yield session
        except BaseException as exc:  # noqa: BLE001
            if yielded and _is_benign_stdio_pipe_error(exc):
                _log.debug("MCP stdio cleanup pipe reset for %s: %s", server.id, exc)
                return
            raise
        return

    headers = {k: v for k, v in dict(server.headers or {}).items() if v and v != "***"}

    if transport == "sse":
        from mcp.client.sse import sse_client

        async with sse_client(server.url, headers=headers or None) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
        return

    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    http_client = create_mcp_http_client(headers=headers or None)
    async with http_client:
        async with streamable_http_client(server.url, http_client=http_client) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def _list_tools_async(
    server: McpServerConfig, *, timeout: float = 18.0
) -> list[McpToolInfo]:
    async def _inner() -> list[McpToolInfo]:
        tools: list[McpToolInfo] = []
        async with _open_session(server) as session:
            result = await session.list_tools()
            for t in result.tools or []:
                schema = (
                    t.inputSchema
                    if isinstance(getattr(t, "inputSchema", None), dict)
                    else {"type": "object", "properties": {}}
                )
                tools.append(
                    McpToolInfo(
                        server_id=server.id,
                        server_name=server.name,
                        name=t.name,
                        qualified=mcp_tool_name(server.id, t.name),
                        description=(t.description or f"MCP:{server.name}/{t.name}")[:500],
                        input_schema=schema,
                    )
                )
        return tools

    return await asyncio.wait_for(_inner(), timeout=max(5.0, float(timeout)))


async def _call_tool_async(
    server: McpServerConfig, tool_name: str, arguments: dict[str, Any]
) -> str:
    async with _open_session(server) as session:
        result = await session.call_tool(tool_name, arguments=arguments or {})
        parts: list[str] = []
        for block in result.content or []:
            text = getattr(block, "text", None)
            if text:
                parts.append(str(text))
            else:
                parts.append(str(block))
        out = "\n".join(parts).strip() or "(empty MCP result)"
        if getattr(result, "isError", False):
            return f"ERROR: MCP tool failed\n{out}"
        if len(out) > 14_000:
            out = out[:14_000] + "\n...[truncated]"
        return out


def list_enabled_tools(
    setup: Optional[McpSetup] = None,
    *,
    server_ids: Optional[list[str]] = None,
) -> list[McpToolInfo]:
    """List tools from enabled MCP servers.

    ``server_ids``: None = all enabled; [] = none; list = subset.
    """
    if not _mcp_available():
        _log.warning("mcp package not installed - MCP tools disabled")
        return []
    cfg = setup or load_mcp_config()
    if server_ids is None:
        allow = None
    else:
        allow = {str(x).strip() for x in server_ids if str(x).strip()}
    out: list[McpToolInfo] = []
    for server in cfg.servers:
        if not server.enabled:
            continue
        if allow is not None and server.id not in allow:
            continue
        transport = server.normalized_transport()
        if transport == "stdio" and not (server.command or "").strip():
            continue
        if transport in ("http", "sse") and not (server.url or "").strip():
            continue
        unhealthy = _is_unhealthy(server.id)
        if unhealthy:
            _log.debug("MCP skip unhealthy %s: %s", server.id, unhealthy)
            continue
        reason = _preflight_server(server)
        if reason:
            _mark_unhealthy(server.id, reason)
            continue
        try:
            tools = _run_coro(_list_tools_async(server, timeout=18.0), timeout=20.0)
            _clear_unhealthy(server.id)
            out.extend(tools)
        except BaseException as exc:  # noqa: BLE001
            msg = _format_mcp_exc(exc)
            if "Could not locate the bindings file" in msg or "node-v137" in msg:
                msg = (
                    f"{msg} - native sqlite3/better-sqlite3 missing for this Node ABI; "
                    "use uvx --with 'mcp<2' mcp-server-sqlite or Node 20 LTS."
                )
            if "timed out" in msg.lower() or "TimeoutError" in msg:
                msg = f"连接超时：{msg}"
            _mark_unhealthy(server.id, msg)
            _log.warning("MCP list_tools failed for %s: %s", server.id, msg)
    return out


def call_tool(server: McpServerConfig, tool_name: str, arguments: dict[str, Any]) -> str:
    if not _mcp_available():
        return "ERROR: mcp package not installed (pip install mcp)"
    try:
        return _run_coro(_call_tool_async(server, tool_name, arguments), timeout=120.0)
    except BaseException as exc:  # noqa: BLE001
        return f"ERROR: MCP call failed: {exc}"


def _test_budget(server: McpServerConfig) -> float:
    """Time budget for one test. First-run package downloads are slow."""
    transport = server.normalized_transport()
    if transport != "stdio":
        return 45.0
    cmd = os.path.basename((server.command or "").strip().lower())
    name = cmd
    for ext in (".exe", ".cmd", ".bat", ".ps1"):
        if name.endswith(ext):
            name = name[: -len(ext)]
            break
    if name in ("uvx", "uv"):
        return 150.0
    if name in ("npx", "npm", "node", "pnpm", "yarn", "bun"):
        return 120.0
    return 60.0


def _command_line(server: McpServerConfig) -> str:
    try:
        cmd, args = _stdio_command_args(server)
    except Exception:  # noqa: BLE001
        cmd, args = (server.command or "").strip(), list(server.args or [])
    parts = [cmd, *[str(a) for a in args]]
    return " ".join(p for p in parts if p)


def test_server(server: McpServerConfig) -> dict[str, Any]:
    if not _mcp_available():
        return {"ok": False, "error": "未安装 mcp 包（pip install mcp）"}
    _clear_unhealthy(server.id)
    reason = _preflight_server(server, check_command=True)
    if reason:
        _mark_unhealthy(server.id, reason)
        return {"ok": False, "error": reason}
    budget = _test_budget(server)
    try:
        tools = _run_coro(
            _list_tools_async(server, timeout=max(15.0, budget - 5.0)),
            timeout=budget,
        )
        _clear_unhealthy(server.id)
        return {
            "ok": True,
            "tool_count": len(tools),
            "tools": [{"name": t.name, "qualified": t.qualified} for t in tools[:40]],
        }
    except BaseException as exc:  # noqa: BLE001
        msg = _format_mcp_exc(exc)
        if "timed out" in msg.lower() or "TimeoutError" in msg:
            detail = msg.strip()
            if detail in ("", "TimeoutError:", "TimeoutError"):
                detail = "超时（服务端未返回进一步信息）"
            if server.normalized_transport() != "stdio":
                msg = (
                    f"连接超时（{int(budget)}s）。远程 MCP 地址：{server.url or '(未填写)'}\n"
                    "请检查 URL 是否可访问、网络/代理是否放行，以及鉴权头是否正确。\n"
                    f"原始错误：{detail}"
                )
            else:
                msg = (
                    f"连接超时（{int(budget)}s）。命令：{_command_line(server)}\n"
                    "首次运行需要联网下载依赖（npm / uvx 缓存为空时会比较慢），"
                    "或代理/镜像不可达。\n"
                    "- uvx：确认已安装 uv/uvx；uv 默认 HTTP 超时只有 30s，"
                    "可用 UV_HTTP_TIMEOUT=180 放宽；国内网络可设置 UV_DEFAULT_INDEX 镜像。\n"
                    "- npx：确认 Node/npm 可用；可先在终端手动运行上面的命令预热缓存，"
                    "国内网络可设置 npm_config_registry（如 https://registry.npmmirror.com）。\n"
                    "- 本地库：检查 --db-path / --repository 是否指向有效路径。\n"
                    f"原始错误：{detail}"
                )
        if "Could not locate the bindings file" in msg or "node-v137" in msg:
            msg = (
                f"{msg} — 原生 sqlite3 与当前 Node ABI 不兼容；"
                "请改用目录中的 SQLite（uvx --with 'mcp<2' mcp-server-sqlite）或 Node 20 LTS。"
            )
        _mark_unhealthy(server.id, msg)
        return {"ok": False, "error": msg}
