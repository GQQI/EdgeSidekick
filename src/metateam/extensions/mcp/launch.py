"""Stdio launch preparation: workspace paths, git/sqlite preflight, command pinning."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from .mcp_config import McpServerConfig

_log = logging.getLogger("metateam.mcp")

_node_major_cache: Optional[int] = None
_node_major_checked = False


def _node_major() -> Optional[int]:
    """Best-effort Node.js major version (cached)."""
    global _node_major_cache, _node_major_checked
    if _node_major_checked:
        return _node_major_cache
    _node_major_checked = True
    node = shutil.which("node")
    if not node:
        _node_major_cache = None
        return None
    try:
        proc = subprocess.run(
            [node, "-p", "process.versions.node"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        ver = (proc.stdout or "").strip().split(".")[0]
        _node_major_cache = int(ver) if ver.isdigit() else None
    except Exception:  # noqa: BLE001
        _node_major_cache = None
    return _node_major_cache


def _arg_after_flag(args: list[str], flag: str) -> str:
    try:
        idx = list(args).index(flag)
    except ValueError:
        return ""
    if idx + 1 >= len(args):
        return ""
    return str(args[idx + 1]).strip()


def _set_arg_after_flag(args: list[str], flag: str, value: str) -> list[str]:
    out = list(args)
    try:
        idx = out.index(flag)
    except ValueError:
        return out
    if idx + 1 >= len(out):
        out.append(value)
    else:
        out[idx + 1] = value
    return out


def _workspace_root() -> object:
    from ...core.config import get_settings

    return get_settings().workspace.resolve()


def _looks_like_git_repo(path: str) -> bool:
    from pathlib import Path as _P

    try:
        p = _P(path).expanduser()
        if not p.exists():
            return False
        cur = p.resolve() if p.is_dir() else p.parent.resolve()
        for _ in range(6):
            if (cur / ".git").exists():
                return True
            if cur.parent == cur:
                break
            cur = cur.parent
    except Exception:  # noqa: BLE001
        return False
    return False


def _resolve_relative_path_args(args: list[str]) -> list[str]:
    """Map '.' / relative --repository and --db-path onto the active workspace."""
    from pathlib import Path as _P

    out = [str(a) for a in args]
    try:
        ws = _workspace_root()
    except Exception:  # noqa: BLE001
        return out

    repo = _arg_after_flag(out, "--repository")
    if repo in ("", ".", ".."):
        out = _set_arg_after_flag(out, "--repository", str(ws))
    elif repo and not _P(repo).expanduser().is_absolute():
        out = _set_arg_after_flag(out, "--repository", str((ws / repo).resolve()))

    db = _arg_after_flag(out, "--db-path")
    if db and not _P(db).expanduser().is_absolute():
        resolved = (ws / db).resolve()
        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
        except Exception:  # noqa: BLE001
            pass
        out = _set_arg_after_flag(out, "--db-path", str(resolved))
    return out


def resolve_command(command: str) -> Optional[str]:
    """Resolve a stdio command to an executable path, or None when missing."""
    cmd = (command or "").strip().strip('"')
    if not cmd:
        return None
    found = shutil.which(cmd)
    if found:
        return found
    # Absolute/relative paths with separators are not looked up on PATH.
    if os.sep in cmd or (os.altsep and os.altsep in cmd):
        p = Path(cmd).expanduser()
        return str(p) if p.exists() else None
    return None


def missing_command_reason(command: str) -> Optional[str]:
    """A precise, actionable message when the launch command is not installed."""
    cmd = (command or "").strip().strip('"')
    if not cmd:
        return "未配置 MCP 启动命令。请在 MCP 设置里填写 command（如 uvx / npx）。"
    if resolve_command(cmd):
        return None
    base = os.path.basename(cmd).lower()
    name = base
    for ext in (".exe", ".cmd", ".bat", ".ps1"):
        if name.endswith(ext):
            name = name[: -len(ext)]
            break
    if name in ("uvx", "uv"):
        return (
            "未检测到 uv/uvx。请先安装 uv（Windows: winget install astral-sh.uv；"
            "或 pip install uv），安装后重开应用再测试。"
        )
    if name in ("npx", "npm", "node", "pnpm", "yarn", "bun"):
        return (
            f"未检测到命令「{cmd}」。请安装 Node.js（含 npx）并确认它在 PATH 中，"
            "然后重开应用再测试。"
        )
    return (
        f"未检测到命令「{cmd}」。请确认已安装并在 PATH 中，"
        "或在 MCP 设置里填写可执行文件的绝对路径。"
    )


def mcp_child_env(server: McpServerConfig) -> dict[str, str]:
    """Env for the MCP child: inherit the app's proxy/mirror settings and widen
    the package-fetch timeouts.

    uv's default HTTP timeout is 30s, which is easily exceeded on a slow or
    mirrored network while it downloads the server package. npm has similar
    defaults. These are defaults only — explicit user config always wins.
    """
    env: dict[str, str] = {**os.environ, **(server.env or {})}
    # Reuse the app's pip mirror for uv (uv ignores PIP_INDEX_URL).
    pip_index = (os.environ.get("PIP_INDEX_URL") or "").strip()
    if pip_index:
        env.setdefault("UV_DEFAULT_INDEX", pip_index)
        env.setdefault("UV_INDEX_URL", pip_index)
    env.setdefault("UV_HTTP_TIMEOUT", "180")
    # npm's own fetch timeout is already generous; only add retries.
    env.setdefault("npm_config_fetch_retries", "3")
    # Non-interactive: never block an MCP launch on an npm/npx prompt.
    env.setdefault("npm_config_yes", "true")
    return env


def _preflight_server(
    server: McpServerConfig, *, check_command: bool = False
) -> Optional[str]:
    """Return a human-readable skip reason, or None if OK to launch.

    Soft-fails known broken configs (git non-repo path, Node24+sqlite3 native)
    instead of spawning processes that crash-loop. Relative '.' paths are
    rewritten to the active workspace before the check.

    ``check_command`` adds an executable-on-PATH check. It is opt-in because
    tool discovery may run in an environment whose PATH differs from the user's
    interactive shell; the explicit "test" action wants the faster error.
    """
    transport = server.normalized_transport()
    if transport != "stdio":
        return None
    if check_command:
        missing = missing_command_reason(server.command)
        if missing:
            return missing
    args = _resolve_relative_path_args([str(a) for a in (server.args or [])])
    joined = " ".join(args).lower()
    cmd = (server.command or "").strip().lower()

    db = _arg_after_flag(args, "--db-path")
    if "--db-path" in args:
        if not db:
            return "SQLite 的 --db-path 为空。请填写一个 .db 文件路径（相对路径会按当前工作区解析）。"
        db_path = Path(db).expanduser()
        if db_path.exists() and db_path.is_dir():
            return f"SQLite 的 --db-path 指向了目录：{db_path}。请填写 .db 文件路径。"
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            return f"无法创建 SQLite 数据库目录：{db_path.parent}（{exc}）。"

    is_git = (
        server.id == "git"
        or "mcp-server-git" in joined
        or any(a == "mcp-server-git" for a in args)
    )
    if is_git:
        repo = _arg_after_flag(args, "--repository")
        if not repo and args:
            last = args[-1]
            if last and last != "mcp-server-git" and not last.startswith("-"):
                repo = last
        if not repo:
            return "Git 仓库路径未配置。请在 MCP 设置里为 --repository 填写真实本地仓库路径。"
        if not _looks_like_git_repo(repo):
            return (
                f"Git 路径不是有效仓库：{repo}。"
                "请在 MCP 设置中改为含 .git 的目录，或禁用该服务器。"
            )

    uses_exec_sqlite = (
        "@executeautomation/database-server" in joined
        or "@executeautomation/database-server" in " ".join(args)
    )
    if uses_exec_sqlite and (cmd in ("npx", "npm", "node") or cmd.endswith("npx") or cmd.endswith("npm.cmd")):
        major = _node_major()
        if major is not None and major >= 24:
            return (
                f"SQLite MCP（@executeautomation/database-server）依赖原生 sqlite3，"
                f"当前 Node.js {major} 无预编译包。请改用目录中的 "
                "「SQLite / Database」（uvx mcp-server-sqlite），或换 Node 20 LTS。"
            )

    return None


def _stdio_command_args(server: McpServerConfig) -> tuple[str, list[str]]:
    """Return (command, args), resolving workspace paths + pinning mcp<2 for sqlite.

    mcp-server-sqlite (archived official) still calls Server.list_resources, which
    was removed in mcp 2.x. Without --with mcp<2, uvx resolves mcp 2.3+ and the
    child crashes — tools never register while Settings still show enabled.
    """
    cmd = (server.command or "").strip()
    args = _resolve_relative_path_args([str(a) for a in (server.args or [])])
    cmd_l = cmd.lower()
    if cmd_l not in ("uvx", "uv") and not cmd_l.endswith("uvx.exe") and not cmd_l.endswith("uv.exe"):
        return cmd, args
    if "mcp-server-sqlite" not in args:
        return cmd, args
    for i, a in enumerate(args):
        if a == "--with" and i + 1 < len(args) and "mcp" in str(args[i + 1]).lower():
            return cmd, args
    out: list[str] = []
    inserted = False
    for a in args:
        if not inserted and a == "mcp-server-sqlite":
            out.extend(["--with", "mcp<2"])
            inserted = True
        out.append(a)
    if inserted:
        _log.info(
            "MCP %s: auto-inserted uvx --with mcp<2 for mcp-server-sqlite compatibility",
            server.id,
        )
    return cmd, out if inserted else args
