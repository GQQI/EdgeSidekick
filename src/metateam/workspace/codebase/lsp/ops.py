"""High-level LSP operations used by agent tools.

References, diagnostics, and rename plans. Rename is always previewed as a
WorkspaceEdit and applied through the workspace's normal write/undo path.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from .. import store
from .protocol import (
    LspEditError,
    apply_text_edits,
    normalize_workspace_edit,
    symbol_position_at_line,
    unified_diff,
    uri_to_path,
)
from .manager import client_for

_IDENT_RE = re.compile(r"^(?:[^\W\d]|\$)[\w$]*$")
_SEVERITY = {1: "error", 2: "warning", 3: "info", 4: "hint"}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _natural_language(suffix: str) -> bool:
    from .servers import kind_for_suffix

    return kind_for_suffix(suffix) is not None


def _definitions(
    workspace: Path,
    symbol: str,
    *,
    path_hint: str = "",
    container: str = "",
    limit: int = 10,
) -> list[dict[str, Any]]:
    conn = store.connect(workspace)
    if conn is None:
        return []
    clauses = ["name=?"]
    params: list[Any] = [symbol]
    if path_hint:
        clauses.append("path=?")
        params.append(path_hint)
    if container:
        clauses.append("container=?")
        params.append(container)
    sql = (
        "SELECT name, path, kind, start_line, end_line, signature, container "
        "FROM symbols WHERE "
        + " AND ".join(clauses)
        + " ORDER BY CASE WHEN container='' THEN 0 ELSE 1 END, path, start_line "
        "LIMIT ?"
    )
    params.append(max(1, limit))
    try:
        rows = conn.execute(sql, params).fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _normalize_hint(workspace: Path, path_hint: str) -> str:
    raw = (path_hint or "").strip().strip('"').strip("'")
    if not raw:
        return ""
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = workspace / candidate
    try:
        rel = candidate.resolve().relative_to(workspace.resolve())
    except (ValueError, OSError) as exc:
        raise LspEditError(f"path is outside the workspace: {path_hint}") from exc
    return rel.as_posix()


def _location_range(location: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if "targetUri" in location:
        uri = str(location.get("targetUri") or "")
        rng = location.get("targetSelectionRange") or location.get("targetRange") or {}
    else:
        uri = str(location.get("uri") or "")
        rng = location.get("range") or {}
    return uri, rng


def _resolve_partial(workspace: Path, symbol: str) -> str:
    conn = store.connect(workspace)
    if conn is None:
        return ""
    try:
        escaped = symbol.lower().replace("%", "\\%").replace("_", "\\_")
        row = conn.execute(
            "SELECT name FROM symbols WHERE lower(name) LIKE ? ESCAPE '\\' "
            "ORDER BY length(name), name LIMIT 1",
            (f"%{escaped}%",),
        ).fetchone()
    except Exception:
        row = None
    finally:
        conn.close()
    return str(row["name"]) if row else ""


def _warm_project(
    client: Any, workspace: Path, symbol: str, definition_path: Path
) -> None:
    """Open index-known files that mention the symbol before asking for refs.

    Pyright and typescript-language-server resolve references only for files
    they have analyzed. Opening the handful of files the index says mention the
    symbol makes the first references request complete instead of partial.
    """
    from .servers import kind_for_suffix

    kind = kind_for_suffix(definition_path.suffix)
    if kind not in {"python", "typescript"}:
        return
    try:
        client.sync_document(definition_path)
    except Exception:
        pass
    conn = store.connect(workspace)
    if conn is None:
        return
    try:
        rows = conn.execute(
            "SELECT path FROM idents WHERE name=? ORDER BY count DESC LIMIT 80",
            (symbol,),
        ).fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    paths = [str(row["path"]) for row in rows]
    for rel in dict.fromkeys(paths):
        path = workspace / rel
        if not path.is_file():
            continue
        if kind_for_suffix(path.suffix) != kind:
            continue
        try:
            client.sync_document(path)
        except Exception:
            pass


def try_references(
    workspace: Path,
    index: Any,
    symbol: str,
    *,
    limit: int = 40,
    path_hint: str = "",
    container: str = "",
) -> Optional[list[dict[str, Any]]]:
    """Exact LSP references, or None when LSP cannot answer (caller falls back)."""
    ws = Path(workspace).resolve()
    if "/" in symbol or "\\" in symbol:
        return None
    try:
        rel_hint = _normalize_hint(ws, path_hint)
    except LspEditError:
        return None
    defs = [
        d
        for d in _definitions(
            ws, symbol, path_hint=rel_hint, container=container, limit=5
        )
        if _natural_language(Path(d["path"]).suffix)
    ]
    if not defs:
        resolved = _resolve_partial(ws, symbol)
        if resolved and resolved != symbol:
            symbol = resolved
            defs = [
                d
                for d in _definitions(
                    ws,
                    symbol,
                    path_hint=rel_hint,
                    container=container,
                    limit=5,
                )
                if _natural_language(Path(d["path"]).suffix)
            ]
    defs = [d for d in defs if (ws / d["path"]).is_file()]
    if not defs:
        return None

    definition_sites = {(str(d["path"]), int(d["start_line"])) for d in defs}
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    used_server = False
    warmed = False

    for definition in defs:
        path = str(definition["path"])
        fp = ws / path
        try:
            text = _read(fp)
        except OSError:
            continue
        position = symbol_position_at_line(text, int(definition["start_line"]), symbol)
        if position is None:
            continue
        client, _reason = client_for(ws, fp)
        if client is None:
            if not used_server:
                return None
            continue
        used_server = True
        if not warmed:
            _warm_project(client, ws, symbol, fp)
            warmed = True
        try:
            locations = client.references(
                fp, position["line"], position["character"]
            )
        except Exception:
            continue
        for location in locations:
            uri, rng = _location_range(location)
            target = uri_to_path(uri)
            if target is None:
                continue
            try:
                rel = target.relative_to(ws).as_posix()
            except ValueError:
                continue
            if rel.startswith(".sidekick/"):
                continue
            start = rng.get("start") or {}
            try:
                line0 = int(start.get("line", 0))
            except (TypeError, ValueError):
                continue
            key = (rel, line0 + 1)
            if key in seen:
                continue
            seen.add(key)
            try:
                line_text = _read(ws / rel).splitlines()
                snippet = (
                    line_text[line0].strip()[:200] if 0 <= line0 < len(line_text) else ""
                )
            except OSError:
                snippet = ""
            kind = "definition" if key in definition_sites else "reference"
            hits.append(
                {
                    "path": rel,
                    "line": line0 + 1,
                    "text": snippet,
                    "kind": kind,
                    "symbol": symbol,
                    "engine": "lsp",
                }
            )

    if not used_server:
        return None
    hits.sort(key=lambda h: (0 if h["kind"] == "definition" else 1, h["path"], h["line"]))
    return hits[: max(1, limit)] or None


def diagnostics_for_path(
    workspace: Path, path: str | Path, *, timeout: float = 5.0
) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = ws / candidate
    try:
        fp = candidate.resolve()
        rel = fp.relative_to(ws).as_posix()
    except (ValueError, OSError):
        return {"ok": False, "reason": f"path is outside the workspace: {path}"}
    if not fp.is_file():
        return {"ok": False, "reason": f"not a file: {rel}"}
    if not _natural_language(fp.suffix):
        return {"ok": False, "reason": f"no language server for {fp.suffix}"}
    client, reason = client_for(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason}
    try:
        items, source = client.diagnostics(fp, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"diagnostics failed: {exc}"}

    out: list[dict[str, Any]] = []
    for item in items:
        rng = item.get("range") or {}
        start = rng.get("start") or {}
        end = rng.get("end") or {}
        code = item.get("code")
        out.append(
            {
                "line": int(start.get("line", 0)) + 1,
                "col": int(start.get("character", 0)) + 1,
                "end_line": int(end.get("line", 0)) + 1,
                "end_col": int(end.get("character", 0)) + 1,
                "severity": _SEVERITY.get(item.get("severity"), "info"),
                "message": str(item.get("message") or ""),
                "source": str(item.get("source") or ""),
                "code": "" if code is None else str(code),
            }
        )
    if source == "none" and not out:
        return {
            "ok": False,
            "engine": "lsp",
            "server": client.server_label(),
            "path": rel,
            "source": source,
            "reason": (
                f"no diagnostics received within {timeout:.0f}s; the server may "
                "still be indexing"
            ),
            "diagnostics": [],
        }
    return {
        "ok": True,
        "engine": "lsp",
        "server": client.server_label(),
        "path": rel,
        "source": source,
        "diagnostics": out,
    }


def preview_rename(
    workspace: Path,
    symbol: str,
    new_name: str,
    *,
    path_hint: str = "",
    container: str = "",
) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    symbol = (symbol or "").strip()
    new_name = (new_name or "").strip()
    if not symbol or not _IDENT_RE.match(symbol):
        return {"ok": False, "reason": f"invalid symbol name: {symbol!r}"}
    if not new_name or not _IDENT_RE.match(new_name):
        return {"ok": False, "reason": f"invalid new name: {new_name!r}"}
    try:
        rel_hint = _normalize_hint(ws, path_hint)
    except LspEditError as exc:
        return {"ok": False, "reason": str(exc)}

    defs = [
        d
        for d in _definitions(
            ws, symbol, path_hint=rel_hint, container=container, limit=20
        )
        if _natural_language(Path(d["path"]).suffix)
    ]
    if not defs:
        return {
            "ok": False,
            "reason": f"no definition of {symbol!r} found in the workspace index",
        }
    if len(defs) > 1:
        return {
            "ok": False,
            "reason": (
                f"{symbol!r} has {len(defs)} definitions; pass path (and "
                "container when needed) to disambiguate"
            ),
            "candidates": [
                {
                    "path": d["path"],
                    "line": d["start_line"],
                    "kind": d["kind"],
                    "container": d["container"],
                    "signature": d["signature"],
                }
                for d in defs[:12]
            ],
        }

    definition = defs[0]
    fp = ws / str(definition["path"])
    try:
        text = _read(fp)
    except OSError as exc:
        return {"ok": False, "reason": f"cannot read definition file: {exc}"}
    position = symbol_position_at_line(text, int(definition["start_line"]), symbol)
    if position is None:
        return {
            "ok": False,
            "reason": f"could not locate {symbol!r} on the definition line",
        }
    client, reason = client_for(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason}

    try:
        edit = client.rename(
            fp, position["line"], position["character"], new_name
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"language server rename failed: {exc}"}
    if not edit:
        return {"ok": False, "reason": "language server returned no edits"}
    try:
        changes = normalize_workspace_edit(edit, ws)
    except LspEditError as exc:
        return {"ok": False, "reason": str(exc)}
    if not changes:
        return {"ok": False, "reason": "language server returned an empty edit"}

    files: list[dict[str, Any]] = []
    total_edits = 0
    for rel, edits in changes.items():
        target = ws / rel
        try:
            old = _read(target)
        except OSError as exc:
            return {"ok": False, "reason": f"cannot read {rel}: {exc}"}
        try:
            new, summary = apply_text_edits(old, edits)
        except LspEditError as exc:
            return {"ok": False, "reason": f"{rel}: {exc}"}
        total_edits += len(edits)
        files.append(
            {
                "path": rel,
                "edit_count": len(edits),
                "edits": summary,
                "old_text": old,
                "new_text": new,
                "diff": unified_diff(old, new, path=rel),
            }
        )

    files.sort(key=lambda f: f["path"])
    return {
        "ok": True,
        "engine": "lsp",
        "server": client.server_label(),
        "symbol": symbol,
        "new_name": new_name,
        "definition": {
            "path": definition["path"],
            "line": definition["start_line"],
            "kind": definition["kind"],
            "container": definition["container"],
            "signature": definition["signature"],
        },
        "total_edits": total_edits,
        "files": files,
    }


def apply_rename(
    workspace: Path,
    symbol: str,
    new_name: str,
    *,
    path_hint: str = "",
    container: str = "",
) -> dict[str, Any]:
    ws = Path(workspace).resolve()
    plan = preview_rename(
        ws, symbol, new_name, path_hint=path_hint, container=container
    )
    if not plan.get("ok"):
        return plan

    from ...fs_api import bind_active_workspace, reset_active_workspace, write_text

    written: list[dict[str, Any]] = []
    token = bind_active_workspace(ws)
    try:
        for item in plan["files"]:
            if item["old_text"] == item["new_text"]:
                continue
            write_text(item["path"], item["new_text"])
            written.append(item)
    except Exception as exc:  # noqa: BLE001
        for item in reversed(written):
            try:
                write_text(item["path"], item["old_text"])
            except Exception:
                pass
        return {
            "ok": False,
            "reason": f"rename failed and was rolled back: {exc}",
        }
    finally:
        reset_active_workspace(token)

    from ..build import invalidate_index

    invalidate_index(ws, [item["path"] for item in plan["files"]])
    public = {
        "ok": True,
        "applied": True,
        "engine": plan["engine"],
        "server": plan["server"],
        "symbol": plan["symbol"],
        "new_name": plan["new_name"],
        "definition": plan["definition"],
        "total_edits": plan["total_edits"],
        "files": [
            {
                "path": item["path"],
                "edit_count": item["edit_count"],
                "diff": item["diff"],
            }
            for item in plan["files"]
        ],
    }
    return public


def public_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Strip full file bodies before returning a preview to the model."""
    if not plan.get("ok"):
        return plan
    out = dict(plan)
    out["applied"] = False
    out["files"] = [
        {
            "path": item["path"],
            "edit_count": item["edit_count"],
            "diff": item["diff"],
        }
        for item in plan.get("files") or []
    ]
    return out
