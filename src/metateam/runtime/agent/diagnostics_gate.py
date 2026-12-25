"""Type diagnostics as post-write feedback and a completion gate.

The gate only blocks on ``error`` severity from a real language server. If no
server is installed, or diagnostics time out, the agent finishes normally —
we never pretend an unavailable check passed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_SUPPORTED = {
    ".py",
    ".pyi",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
}
_MAX_FILES = 6


def _enabled(name: str, default: str = "1") -> bool:
    value = os.environ.get(name, default).strip().lower()
    return value not in {"0", "false", "off", "no"}


def verify_mode() -> str:
    """off / hint / strict — how much post-write checking the user allows.

    ``SIDEKICK_CODE_VERIFY`` wins when set; ``SIDEKICK_LSP_DIAG_GATE=0`` stays
    a hard off switch for existing installs. Otherwise the account preference
    decides, and the default is ``hint``: report, never block.
    """
    raw = os.environ.get("SIDEKICK_CODE_VERIFY", "").strip().lower()
    if raw in {"off", "hint", "strict"}:
        return raw
    if not _enabled("SIDEKICK_LSP_DIAG_GATE"):
        return "off"
    try:
        from ...services.app_prefs import code_verify_mode

        return code_verify_mode()
    except Exception:  # noqa: BLE001
        return "hint"


def _candidate_paths(
    workspace: Path | str, raw_paths: list[Any], limit: int
) -> list[tuple[str, Path]]:
    ws = Path(workspace).resolve()
    out: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for raw in raw_paths:
        value = str(raw or "").strip()
        if not value:
            continue
        p = Path(value)
        if not p.is_absolute():
            p = ws / p
        try:
            p = p.resolve()
            rel = p.relative_to(ws).as_posix()
        except (OSError, ValueError):
            continue
        if p.suffix.lower() not in _SUPPORTED or not p.is_file():
            continue
        if rel in seen:
            continue
        seen.add(rel)
        out.append((rel, p))
        if len(out) >= limit:
            break
    return out


_SEVERITY = {1: "error", 2: "warning", 3: "info", 4: "hint"}


def _normalize(item: dict[str, Any], path: str) -> dict[str, Any]:
    """Accept both raw LSP diagnostics and diagnostics_for_path output."""
    out = dict(item)
    out["path"] = path
    if "line" in out or "range" not in out:
        out["severity"] = str(out.get("severity") or "info")
        return out
    rng = out.get("range") or {}
    start = rng.get("start") or {}
    end = rng.get("end") or {}
    severity = out.get("severity")
    out.update(
        {
            "line": int(start.get("line", 0)) + 1,
            "col": int(start.get("character", 0)) + 1,
            "end_line": int(end.get("line", 0)) + 1,
            "end_col": int(end.get("character", 0)) + 1,
            "severity": _SEVERITY.get(severity, "info")
            if isinstance(severity, int)
            else str(severity or "info"),
            "message": str(out.get("message") or ""),
            "source": str(out.get("source") or ""),
            "code": "" if out.get("code") is None else str(out.get("code")),
        }
    )
    return out


def _format(items: list[dict[str, Any]], *, limit: int = 20) -> str:
    lines: list[str] = []
    for item in items[:limit]:
        source = f" ({item['source']})" if item.get("source") else ""
        lines.append(
            f"- {item['path']}:{item['line']} {item['message']}{source}"
        )
    if len(items) > limit:
        lines.append(f"- … {len(items) - limit} more")
    return "\n".join(lines)


def collect(
    workspace: Path | str,
    raw_paths: list[Any],
    *,
    timeout: float = 3.0,
    only_running: bool = False,
    limit: int = _MAX_FILES,
    _skip_syntax: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[str, str]]]:
    ws = Path(workspace).resolve()
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    unavailable: list[tuple[str, str]] = []
    # LSP-independent syntax check first: works even with no language server.
    if not _skip_syntax:
        try:
            from ...workspace.syntax_check import check_paths

            errors.extend(check_paths(ws, raw_paths, limit=limit))
        except Exception:
            pass
    from ...workspace.codebase import lsp

    for rel, path in _candidate_paths(ws, raw_paths, limit):
        if only_running:
            client = lsp.running_client(ws, path)
            if client is None:
                continue
            try:
                items, source = client.diagnostics(path, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                unavailable.append((rel, str(exc)))
                continue
            result: dict[str, Any] = {
                "ok": True,
                "diagnostics": items,
                "source": source,
            }
        else:
            result = lsp.diagnostics_for_path(ws, path, timeout=timeout)
        if not result.get("ok"):
            unavailable.append((rel, str(result.get("reason") or "")))
            continue
        for diagnostic in result.get("diagnostics") or []:
            item = _normalize(diagnostic, rel)
            severity = str(item.get("severity") or "")
            if severity == "error":
                errors.append(item)
            elif severity == "warning":
                warnings.append(item)
    return errors, warnings, unavailable


def quick_section(
    workspace: Path | str, raw_paths: list[Any], *, limit: int = 5
) -> str:
    """Short block appended to a write tool result when a server is warm."""
    if verify_mode() == "off":
        return ""
    errors: list[dict[str, Any]] = []
    if _enabled("SIDEKICK_SYNTAX_CHECK", "1"):
        try:
            from ...workspace.syntax_check import check_paths

            errors.extend(check_paths(workspace, raw_paths, limit=limit))
        except Exception:
            pass
    if _enabled("SIDEKICK_LSP_QUICK"):
        lsp_errors, _warnings, _unavailable = collect(
            workspace,
            raw_paths,
            timeout=1.0,
            only_running=True,
            limit=limit,
            _skip_syntax=True,
        )
        # Deduplicate by (path, line) — a syntax error usually also surfaces
        # through the language server.
        seen = {(e.get("path"), e.get("line")) for e in errors}
        for item in lsp_errors:
            key = (item.get("path"), item.get("line"))
            if key not in seen:
                seen.add(key)
                errors.append(item)
    if not errors:
        return ""
    return (
        "\n\n[diagnostics] 刚修改的文件有语法/类型错误：\n"
        + _format(errors, limit=8)
        + "\n先修复这些错误，再继续。"
    )


def stop_message(
    workspace: Path | str, raw_paths: list[Any], *, nudge: int = 0
) -> str:
    """Blocking message for the completion gate, or ''."""
    if verify_mode() != "strict":
        return ""
    errors, warnings, _unavailable = collect(
        workspace, raw_paths, timeout=3.0, limit=_MAX_FILES
    )
    if not errors:
        return ""
    tail = "\n必须先用 str_replace/write_file 修复，并调用 codebase_diagnostics 确认通过；修复前不要输出结果表、总结或声称完成。"
    if warnings:
        tail += f"\n（另有 {len(warnings)} 条警告。）"
    return (
        "[系统强制检查·这不是工具结果]\n"
        "你刚刚尝试结束，但本轮修改的文件仍有语法/类型/编译错误：\n"
        + _format(errors, limit=20)
        + tail
    )


def residual_section(
    workspace: Path | str, raw_paths: list[Any], *, limit: int = _MAX_FILES
) -> str:
    """User-visible note when errors remain after the gate exhausted nudges."""
    errors, _warnings, _unavailable = collect(
        workspace,
        raw_paths,
        timeout=1.0,
        only_running=True,
        limit=limit,
    )
    if not errors:
        return ""
    return (
        "\n\n---\n类型诊断仍显示错误：\n"
        + _format(errors, limit=20)
        + "\n"
    )


def syntax_block_message(
    workspace: Path | str, raw_paths: list[Any], *, limit: int = _MAX_FILES
) -> str:
    """Auto-fix nudge for syntax errors even when verify_mode is only 'hint'."""
    try:
        from ...workspace.syntax_check import check_paths

        errors = check_paths(workspace, raw_paths, limit=limit)
    except Exception:
        errors = []
    if not errors:
        return ""
    return (
        "[系统强制检查·这不是工具结果]\n"
        "你刚修改的文件存在语法错误：\n"
        + _format(errors, limit=20)
        + "\n先用 str_replace/write_file 修复这些语法错误，修复前不要声称完成或继续输出总结。"
    )
