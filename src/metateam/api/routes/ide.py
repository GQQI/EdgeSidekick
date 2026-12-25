"""IDE support endpoints: LSP diagnostics/completion/hover/definition, outline and file tree."""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException

from ...services import fs_api
from ...workspace.codebase import lsp
from ...workspace.codebase.lsp.protocol import (
    LspEditError,
    apply_text_edits,
    normalize_workspace_edit,
    unified_diff,
    uri_to_path,
)
from ..http import workspace_override
from ..schemas import (
    IdeApplyBody,
    IdeFileBody,
    IdeFormatBody,
    IdePositionBody,
    IdeRangeBody,
    IdeRenameBody,
    IdeTestRunBody,
    IdeWorkspaceSymbolsBody,
)

router = APIRouter(prefix="/api/ide", tags=["ide"])

_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "dist",
    "build",
    "out",
    "target",
    ".next",
    ".nuxt",
    ".idea",
    ".vscode",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".sidekick",
    "coverage",
    ".turbo",
}

_COMPLETION_KINDS = {
    1: "text",
    2: "method",
    3: "function",
    4: "constructor",
    5: "field",
    6: "variable",
    7: "class",
    8: "interface",
    9: "module",
    10: "property",
    11: "unit",
    12: "value",
    13: "enum",
    14: "keyword",
    15: "snippet",
    16: "color",
    17: "file",
    18: "reference",
    19: "folder",
    20: "enummember",
    21: "constant",
    22: "struct",
    23: "event",
    24: "operator",
    25: "typeparameter",
}

_SYMBOL_KINDS = {
    1: "file",
    2: "module",
    3: "namespace",
    4: "package",
    5: "class",
    6: "method",
    7: "property",
    8: "field",
    9: "constructor",
    10: "enum",
    11: "interface",
    12: "function",
    13: "variable",
    14: "constant",
    15: "string",
    16: "number",
    17: "boolean",
    18: "array",
    19: "object",
    20: "key",
    21: "null",
    22: "enummember",
    23: "struct",
    24: "event",
    25: "operator",
    26: "typeparameter",
}

_SEVERITY = {1: "error", 2: "warning", 3: "info", 4: "hint"}
_IDENT_RE = re.compile(r"^[A-Za-z_$][\w$]*$")


def _resolve_target(body: Any) -> tuple[Path, Path]:
    try:
        with workspace_override(body.workspace):
            ws = fs_api.workspace_root().resolve()
            fp = fs_api.safe_resolve(body.path).resolve()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not fp.is_file():
        raise HTTPException(404, f"file not found: {body.path}")
    return ws, fp


def _rel(ws: Path, target: Path) -> str:
    try:
        return target.resolve().relative_to(ws).as_posix()
    except (ValueError, OSError):
        return str(target)


def _client(ws: Path, fp: Path):
    try:
        return lsp.client_for(ws, fp), ""
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def _doc_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("value") or value.get("text") or "")
    if isinstance(value, list):
        return "\n".join(_doc_text(x) for x in value if x is not None)
    return str(value)


def _severity(value: Any) -> str:
    if isinstance(value, int):
        return _SEVERITY.get(value, "info")
    raw = str(value or "").strip().lower()
    return raw if raw in {"error", "warning", "info", "hint"} else "info"


def _norm_diag(item: dict[str, Any]) -> dict[str, Any]:
    rng = item.get("range") if isinstance(item.get("range"), dict) else {}
    start = rng.get("start") if isinstance(rng.get("start"), dict) else {}
    end = rng.get("end") if isinstance(rng.get("end"), dict) else {}
    code = item.get("code")
    return {
        "line": int(start.get("line", 0) or 0),
        "character": int(start.get("character", 0) or 0),
        "end_line": int(end.get("line", start.get("line", 0)) or 0),
        "end_character": int(end.get("character", start.get("character", 0)) or 0),
        "severity": _severity(item.get("severity")),
        "message": str(item.get("message") or ""),
        "source": str(item.get("source") or ""),
        "code": "" if code is None else str(code),
    }


def _word_at(text: str, line0: int, character: int) -> str:
    lines = text.splitlines()
    if line0 < 0 or line0 >= len(lines):
        return ""
    line = lines[line0]
    col = max(0, min(int(character), len(line)))
    before = re.search(r"[\w$]+$", line[:col])
    after = re.match(r"[\w$]+", line[col:])
    return (before.group(0) if before else "") + (after.group(0) if after else "")


def _index_references(
    ws: Path, fp: Path, body: IdePositionBody
) -> list[dict[str, Any]]:
    try:
        text = (
            body.content
            if body.content is not None
            else fp.read_text(encoding="utf-8", errors="ignore")
        )
    except OSError:
        return []
    word = _word_at(text, body.line, body.character)
    if not word:
        return []
    try:
        from ...services import codebase_memory as cbm

        index = cbm.get_or_build_index(ws)
        hits = cbm.find_references(
            ws, index, word, limit=80, path_hint=_rel(ws, fp)
        )
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for hit in hits:
        path = str(hit.get("path") or "")
        line = int(hit.get("line") or 1)
        if not path:
            continue
        key = (path, line)
        if key in seen:
            continue
        seen.add(key)
        out.append({"path": path, "line": max(0, line - 1), "character": 0})
    return out


def _run_formatter(argv: list[str], text: str, cwd: Path, timeout: float = 20.0) -> Optional[str]:
    if os.name == "nt" and argv and argv[0].lower().endswith((".cmd", ".bat")):
        argv = ["cmd.exe", "/d", "/s", "/c", *argv]
    try:
        proc = subprocess.run(
            argv,
            input=text,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _find_prettier(ws: Path) -> Optional[str]:
    found = shutil.which("prettier")
    if found:
        return found
    bin_dir = ws / "node_modules" / ".bin"
    for name in ("prettier.cmd", "prettier") if os.name == "nt" else ("prettier",):
        candidate = bin_dir / name
        if candidate.is_file():
            return str(candidate)
    return None


def _norm_locations(ws: Path, raw: Any) -> list[dict[str, Any]]:
    locs = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
    out: list[dict[str, Any]] = []
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        uri = str(loc.get("uri") or loc.get("targetUri") or "")
        target = uri_to_path(uri)
        if target is None:
            continue
        rng = (
            loc.get("range")
            or loc.get("targetSelectionRange")
            or loc.get("targetRange")
            or {}
        )
        start = (
            rng.get("start")
            if isinstance(rng, dict) and isinstance(rng.get("start"), dict)
            else {}
        )
        out.append(
            {
                "path": _rel(ws, target),
                "line": int(start.get("line", 0) or 0),
                "character": int(start.get("character", 0) or 0),
            }
        )
    return out


def _edit_plan(
    ws: Path,
    edit: Any,
    *,
    active_path: str,
    active_text: Optional[str],
) -> list[dict[str, Any]]:
    """Apply a WorkspaceEdit in memory and return per-file old/new/diff plans."""
    try:
        changes = normalize_workspace_edit(edit, ws)
    except LspEditError:
        return []
    files: list[dict[str, Any]] = []
    for rel, edits in changes.items():
        target = ws / rel
        if rel == active_path and active_text is not None:
            old = active_text
        else:
            try:
                old = target.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
        try:
            new, _summary = apply_text_edits(old, edits)
        except LspEditError:
            continue
        if new == old:
            continue
        files.append(
            {
                "path": rel,
                "old_text": old,
                "new_text": new,
                "edit_count": len(edits),
                "diff": unified_diff(old, new, path=rel),
            }
        )
    files.sort(key=lambda item: item["path"])
    return files


@router.post("/diagnostics")
def api_ide_diagnostics(body: IdeFileBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    client, reason = _client(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason, "diagnostics": [], "server": ""}
    try:
        items, source = client.diagnostics(fp, text=body.content, timeout=4.0)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "reason": str(exc),
            "diagnostics": [],
            "server": client.server_label(),
        }
    return {
        "ok": True,
        "server": client.server_label(),
        "source": source,
        "diagnostics": [_norm_diag(d) for d in items if isinstance(d, dict)],
    }


@router.post("/completion")
def api_ide_completion(body: IdePositionBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    client, reason = _client(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason, "items": [], "server": ""}
    try:
        raw = client.completion(
            fp, body.line, body.character, text=body.content, timeout=5.0
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "items": [], "server": client.server_label()}
    items_raw = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(items_raw, list):
        items_raw = []
    items: list[dict[str, Any]] = []
    for item in items_raw[:300]:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "")
        if not label:
            continue
        text_edit = item.get("textEdit") if isinstance(item.get("textEdit"), dict) else {}
        insert = str(
            text_edit.get("newText")
            or item.get("insertText")
            or label
        )
        kind_num = item.get("kind")
        items.append(
            {
                "label": label,
                "kind": _COMPLETION_KINDS.get(kind_num, "text")
                if isinstance(kind_num, int)
                else str(kind_num or "text"),
                "detail": str(item.get("detail") or ""),
                "documentation": _doc_text(item.get("documentation")),
                "insertText": insert,
                "sortText": str(item.get("sortText") or label),
            }
        )
    return {"ok": True, "server": client.server_label(), "items": items}


@router.post("/hover")
def api_ide_hover(body: IdePositionBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    client, reason = _client(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason, "contents": ""}
    try:
        raw = client.hover(fp, body.line, body.character, text=body.content, timeout=4.0)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "contents": ""}
    if not isinstance(raw, dict):
        return {"ok": True, "contents": ""}
    return {"ok": True, "contents": _doc_text(raw.get("contents"))}


@router.post("/definition")
def api_ide_definition(body: IdePositionBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    client, reason = _client(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason, "locations": []}
    try:
        raw = client.definition(fp, body.line, body.character, text=body.content, timeout=5.0)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "locations": []}
    locs = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
    out: list[dict[str, Any]] = []
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        uri = str(loc.get("uri") or loc.get("targetUri") or "")
        target = uri_to_path(uri)
        if target is None:
            continue
        rng = (
            loc.get("range")
            or loc.get("targetSelectionRange")
            or loc.get("targetRange")
            or {}
        )
        start = rng.get("start") if isinstance(rng, dict) and isinstance(rng.get("start"), dict) else {}
        out.append(
            {
                "path": _rel(ws, target),
                "line": int(start.get("line", 0) or 0),
                "character": int(start.get("character", 0) or 0),
            }
        )
    return {"ok": True, "locations": out}


@router.post("/references")
def api_ide_references(body: IdePositionBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    client, reason = _client(ws, fp)
    if client is not None:
        try:
            raw = client.references(fp, body.line, body.character, timeout=8.0)
            locations = _norm_locations(ws, raw)
            if locations:
                return {"ok": True, "engine": "lsp", "locations": locations}
        except Exception as exc:  # noqa: BLE001
            reason = str(exc)
    fallback = _index_references(ws, fp, body)
    if fallback:
        return {"ok": True, "engine": "index", "locations": fallback}
    return {"ok": False, "reason": reason, "locations": []}


@router.post("/rename")
def api_ide_rename(body: IdeRenameBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    new_name = (body.new_name or "").strip()
    if not _IDENT_RE.match(new_name):
        raise HTTPException(400, "invalid identifier")
    client, reason = _client(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason, "files": []}
    try:
        raw = client.rename(
            fp, body.line, body.character, new_name, timeout=10.0
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "files": []}
    if not isinstance(raw, dict):
        return {"ok": False, "reason": "no edits returned", "files": []}
    active_rel = _rel(ws, fp)
    files = _edit_plan(
        ws, raw, active_path=active_rel, active_text=body.content
    )
    if not files:
        return {"ok": False, "reason": "no effective edits", "files": []}
    return {
        "ok": True,
        "server": client.server_label(),
        "files": files,
        "total_edits": sum(int(f["edit_count"]) for f in files),
    }


@router.post("/code-actions")
def api_ide_code_actions(body: IdeRangeBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    client, reason = _client(ws, fp)
    if client is None:
        return {"ok": False, "reason": reason, "actions": []}
    text = body.content
    if text is None:
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise HTTPException(400, str(exc)) from exc
    diagnostics: list[dict[str, Any]] = []
    try:
        raw_diags, _source = client.diagnostics(fp, text=text, timeout=2.5)
        cursor_line = int(body.line)
        for item in raw_diags:
            if not isinstance(item, dict):
                continue
            rng = item.get("range") if isinstance(item.get("range"), dict) else {}
            start = rng.get("start") if isinstance(rng.get("start"), dict) else {}
            end = rng.get("end") if isinstance(rng.get("end"), dict) else {}
            start_line = int(start.get("line", 0) or 0)
            end_line = int(end.get("line", start_line) or start_line)
            if start_line <= cursor_line <= end_line:
                diagnostics.append(item)
    except Exception:  # noqa: BLE001
        diagnostics = []
    end_line = body.end_line if body.end_line is not None else body.line
    end_char = body.end_character if body.end_character is not None else body.character
    try:
        raw_actions = client.code_actions(
            fp,
            body.line,
            body.character,
            end_line,
            end_char,
            diagnostics=diagnostics,
            text=text,
            timeout=6.0,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "actions": []}
    actions_raw = raw_actions if isinstance(raw_actions, list) else []
    active_rel = _rel(ws, fp)
    actions: list[dict[str, Any]] = []
    for raw in actions_raw[:30]:
        if not isinstance(raw, dict):
            continue
        action = raw
        if not isinstance(action.get("edit"), dict) and not action.get("disabled"):
            try:
                resolved = client.resolve_code_action(action, timeout=4.0)
                if isinstance(resolved, dict):
                    action = {**action, **resolved}
            except Exception:  # noqa: BLE001
                pass
        edit = action.get("edit")
        if not isinstance(edit, dict):
            continue
        files = _edit_plan(ws, edit, active_path=active_rel, active_text=text)
        if not files:
            continue
        actions.append(
            {
                "title": str(action.get("title") or ""),
                "kind": str(action.get("kind") or ""),
                "isPreferred": bool(action.get("isPreferred")),
                "files": files,
                "edit_count": sum(int(f["edit_count"]) for f in files),
            }
        )
    actions.sort(key=lambda item: (not item["isPreferred"], item["title"]))
    return {
        "ok": True,
        "server": client.server_label(),
        "actions": actions,
    }


@router.post("/apply")
def api_ide_apply(body: IdeApplyBody) -> dict[str, Any]:
    """Write a set of planned file edits (rename / quick fix) to the workspace."""
    if not body.files:
        raise HTTPException(400, "no files to apply")
    written: list[str] = []
    try:
        with workspace_override(body.workspace):
            ws = fs_api.workspace_root().resolve()
            for item in body.files:
                result = fs_api.write_text(item.path, item.content)
                written.append(str(result.get("path") or item.path))
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        from ...services import codebase_memory as cbm

        cbm.invalidate_index(ws)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "written": written}


@router.post("/git-diff")
def api_ide_git_diff(body: IdeFileBody) -> dict[str, Any]:
    """Line markers + unified diff between HEAD and the editor buffer."""
    ws, fp = _resolve_target(body)
    rel = _rel(ws, fp)
    from ...workspace.git_ops import _run_git, is_git_repo

    if not is_git_repo(ws):
        return {
            "ok": False,
            "reason": "not_git",
            "status": "clean",
            "lines": [],
            "deleted": [],
            "diff": "",
        }
    code, out, _err = _run_git(ws, ["show", f"HEAD:{rel}"], timeout=15)
    tracked = code == 0
    base = out if tracked else ""
    if body.content is not None:
        current = body.content
    else:
        try:
            current = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise HTTPException(400, str(exc)) from exc
    if tracked and current == base:
        return {
            "ok": True,
            "status": "clean",
            "tracked": True,
            "lines": [],
            "deleted": [],
            "diff": "",
        }
    base_lines = base.splitlines()
    cur_lines = current.splitlines()
    matcher = difflib.SequenceMatcher(None, base_lines, cur_lines, autojunk=False)
    lines: list[dict[str, Any]] = []
    deleted: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            for j in range(j1, j2):
                lines.append({"line": j + 1, "kind": "added"})
        elif tag == "delete":
            deleted.append(
                {
                    "after_line": j1,
                    "count": i2 - i1,
                    "text": "\n".join(base_lines[i1:i2]),
                }
            )
        elif tag == "replace":
            for j in range(j1, j2):
                lines.append({"line": j + 1, "kind": "modified"})
            extra = (i2 - i1) - (j2 - j1)
            if extra > 0:
                deleted.append(
                    {
                        "after_line": j2,
                        "count": extra,
                        "text": "\n".join(base_lines[i1 + (j2 - j1): i2]),
                    }
                )
    diff_text = "\n".join(
        difflib.unified_diff(
            base_lines,
            cur_lines,
            fromfile=f"HEAD:{rel}",
            tofile=rel,
            lineterm="",
        )
    )
    return {
        "ok": True,
        "status": "modified" if tracked else "added",
        "tracked": tracked,
        "lines": lines,
        "deleted": deleted,
        "diff": diff_text[:20000],
    }


@router.post("/workspace-symbols")
def api_ide_workspace_symbols(body: IdeWorkspaceSymbolsBody) -> dict[str, Any]:
    query = (body.query or "").strip()
    if not query:
        return {"ok": True, "symbols": []}
    try:
        with workspace_override(body.workspace):
            ws = fs_api.workspace_root().resolve()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        from ...services import codebase_memory as cbm

        index = cbm.get_or_build_index(ws)
        hits = cbm.find_symbols(
            index, query, limit=max(1, min(int(body.limit or 80), 200))
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "symbols": []}
    symbols: list[dict[str, Any]] = []
    for hit in hits:
        line = int(hit.get("line") or 1)
        symbols.append(
            {
                "name": str(hit.get("name") or ""),
                "kind": str(hit.get("kind") or "symbol"),
                "path": str(hit.get("path") or ""),
                "line": max(0, line - 1),
                "character": 0,
                "container": str(hit.get("container") or ""),
                "signature": str(hit.get("signature") or ""),
            }
        )
    return {"ok": True, "engine": "index", "symbols": symbols}


@router.post("/format")
def api_ide_format(body: IdeFormatBody) -> dict[str, Any]:
    ws, fp = _resolve_target(body)
    rel = _rel(ws, fp)
    kind = (body.kind or "format").strip().lower()
    if body.content is not None:
        text = body.content
    else:
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise HTTPException(400, str(exc)) from exc

    client, _reason = _client(ws, fp)
    if client is not None:
        try:
            if kind == "organize_imports":
                line_count = max(1, len(text.splitlines()))
                actions = client.code_actions(
                    fp,
                    0,
                    0,
                    line_count,
                    0,
                    diagnostics=[],
                    text=text,
                    only=["source.organizeImports"],
                    timeout=5.0,
                )
                for action in actions or []:
                    if not isinstance(action, dict):
                        continue
                    resolved = action
                    if not isinstance(resolved.get("edit"), dict) and not resolved.get(
                        "disabled"
                    ):
                        try:
                            out = client.resolve_code_action(resolved, timeout=3.0)
                            if isinstance(out, dict):
                                resolved = {**resolved, **out}
                        except Exception:  # noqa: BLE001
                            pass
                    edit = resolved.get("edit")
                    if not isinstance(edit, dict):
                        continue
                    files = _edit_plan(ws, edit, active_path=rel, active_text=text)
                    for item in files:
                        if item["path"] == rel:
                            new_text = item["new_text"]
                            return {
                                "ok": True,
                                "content": new_text,
                                "changed": new_text != text,
                                "engine": "lsp",
                            }
            else:
                edits = client.formatting(
                    fp,
                    text=text,
                    tab_size=body.tab_size,
                    insert_spaces=body.insert_spaces,
                    timeout=5.0,
                )
                if isinstance(edits, list):
                    if not edits:
                        return {
                            "ok": True,
                            "content": text,
                            "changed": False,
                            "engine": "lsp",
                        }
                    new_text, _summary = apply_text_edits(text, edits)
                    return {
                        "ok": True,
                        "content": new_text,
                        "changed": new_text != text,
                        "engine": "lsp",
                    }
        except Exception:  # noqa: BLE001
            pass

    suffix = fp.suffix.lower()
    if kind == "organize_imports":
        if suffix in {".py", ".pyi"}:
            exe = shutil.which("isort")
            if exe:
                out = _run_formatter(
                    [exe, "--stdout", "--quiet", "--profile", "black", "-"],
                    text,
                    ws,
                )
                if out is not None:
                    return {
                        "ok": True,
                        "content": out,
                        "changed": out != text,
                        "engine": "isort",
                    }
        return {
            "ok": False,
            "reason": "no formatter available",
            "content": text,
            "changed": False,
        }

    if suffix in {".py", ".pyi"}:
        candidates = [
            ("ruff", ["format", "--stdin-filename", rel, "-"]),
            ("black", ["-q", "-"]),
        ]
    elif suffix in {
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".json",
        ".css",
        ".scss",
        ".html",
        ".htm",
        ".md",
        ".yaml",
        ".yml",
    }:
        prettier = _find_prettier(ws)
        candidates = [(prettier, ["--stdin-filepath", str(fp)])] if prettier else []
    else:
        candidates = []
    for exe, args in candidates:
        if not exe:
            continue
        out = _run_formatter([exe, *args], text, ws)
        if out is not None:
            return {
                "ok": True,
                "content": out,
                "changed": out != text,
                "engine": Path(exe).stem,
            }
    return {
        "ok": False,
        "reason": "no formatter available",
        "content": text,
        "changed": False,
    }


@router.get("/tests/detect")
def api_ide_tests_detect(workspace: str | None = None) -> dict[str, Any]:
    try:
        with workspace_override(workspace):
            ws = fs_api.workspace_root().resolve()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    from ...workspace.verify_detect import detect_verify_command

    return {"ok": True, "command": detect_verify_command(ws)}


@router.post("/tests/run")
def api_ide_tests_run(body: IdeTestRunBody) -> dict[str, Any]:
    try:
        with workspace_override(body.workspace):
            ws = fs_api.workspace_root().resolve()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    from ...core.config import get_settings
    from ...runtime.shell_policy import is_long_running_command
    from ...runtime.tools.support import (
        _guard_shell,
        _sandboxed_env,
        _shell_argv,
        _subprocess_text_kwargs,
    )
    from ...workspace.verify_detect import detect_verify_command

    command = (body.command or "").strip() or detect_verify_command(ws)
    if not command:
        return {"ok": False, "reason": "no_test_command", "command": ""}
    settings = get_settings()
    blocked = _guard_shell(command, settings=settings, workspace=ws)
    if blocked:
        return {"ok": False, "reason": blocked, "command": command}
    if is_long_running_command(command):
        return {"ok": False, "reason": "long_running_command", "command": command}
    timeout = max(10, min(int(body.timeout_sec or 120), 600))
    started = time.time()
    timed_out = False
    try:
        proc = subprocess.run(
            _shell_argv(command),
            cwd=str(ws),
            capture_output=True,
            timeout=timeout,
            shell=False,
            env=_sandboxed_env(settings),
            **_subprocess_text_kwargs(),
        )
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        code = int(proc.returncode)
    except subprocess.TimeoutExpired as exc:
        raw_out = exc.stdout if isinstance(exc.stdout, str) else ""
        raw_err = exc.stderr if isinstance(exc.stderr, str) else ""
        out = (raw_out + raw_err).strip()
        code = -1
        timed_out = True
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "command": command}
    duration_ms = int((time.time() - started) * 1000)
    if len(out) > 30000:
        out = out[:30000] + "\n…[truncated]"
    return {
        "ok": code == 0 and not timed_out,
        "exit_code": code,
        "timed_out": timed_out,
        "output": out,
        "command": command,
        "duration_ms": duration_ms,
    }


def _norm_symbol(sym: dict[str, Any], *, depth: int = 0) -> Optional[dict[str, Any]]:
    if depth > 6:
        return None
    name = str(sym.get("name") or "")
    if not name:
        return None
    if isinstance(sym.get("location"), dict):
        rng = sym["location"].get("range") or {}
        kind = sym.get("kind")
    else:
        rng = sym.get("selectionRange") or sym.get("range") or {}
        kind = sym.get("kind")
    start = rng.get("start") if isinstance(rng, dict) and isinstance(rng.get("start"), dict) else {}
    end = rng.get("end") if isinstance(rng, dict) and isinstance(rng.get("end"), dict) else {}
    children = sym.get("children") if isinstance(sym.get("children"), list) else []
    return {
        "name": name,
        "kind": _SYMBOL_KINDS.get(kind, "symbol")
        if isinstance(kind, int)
        else str(kind or "symbol"),
        "line": int(start.get("line", 0) or 0),
        "character": int(start.get("character", 0) or 0),
        "end_line": int(end.get("line", start.get("line", 0)) or 0),
        "children": [
            s
            for child in children
            if isinstance(child, dict)
            for s in [_norm_symbol(child, depth=depth + 1)]
            if s is not None
        ],
    }


def _parse_outline(fp: Path, rel: str, text: str) -> list[dict[str, Any]]:
    from ...workspace.codebase.parser import parse_source

    try:
        parsed = parse_source(rel, text)
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, Any]] = []
    for sym in parsed.symbols:
        line = max(0, int(getattr(sym, "start_line", 1) or 1) - 1)
        end_line = max(line, int(getattr(sym, "end_line", line + 1) or (line + 1)) - 1)
        out.append(
            {
                "name": str(getattr(sym, "name", "") or ""),
                "kind": str(getattr(sym, "kind", "symbol") or "symbol"),
                "line": line,
                "character": 0,
                "end_line": end_line,
                "container": str(getattr(sym, "container", "") or ""),
                "children": [],
            }
        )
    return out


@router.post("/outline")
def api_ide_outline(body: IdeFileBody) -> dict[str, Any]:
    """Fast symbol outline: LSP when a server is already warm, else tree-sitter/regex."""
    ws, fp = _resolve_target(body)
    text = body.content
    if text is None:
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise HTTPException(400, str(exc)) from exc
    rel = _rel(ws, fp)
    try:
        client = lsp.running_client(ws, fp)
    except Exception:  # noqa: BLE001
        client = None
    if client is not None:
        try:
            raw = client.document_symbols(fp, text=text, timeout=2.5)
            items = raw if isinstance(raw, list) else []
            symbols = [
                s
                for item in items
                if isinstance(item, dict)
                for s in [_norm_symbol(item)]
                if s is not None
            ]
            if symbols:
                return {"ok": True, "engine": "lsp", "symbols": symbols}
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "engine": "parser", "symbols": _parse_outline(fp, rel, text)}


@router.get("/tree")
def api_ide_tree(
    path: str = ".",
    workspace: str | None = None,
    limit: int = 4000,
) -> dict[str, Any]:
    """Recursive workspace file listing for quick-open."""
    try:
        with workspace_override(workspace):
            ws = fs_api.workspace_root().resolve()
            root = fs_api.safe_resolve(path).resolve()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not root.exists():
        raise HTTPException(404, f"not found: {path}")
    files: list[dict[str, Any]] = []
    truncated = False
    max_files = max(1, min(int(limit), 20000))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        base = Path(dirpath)
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = base / name
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue
            try:
                size = full.stat().st_size
            except OSError:
                size = 0
            files.append({"path": rel, "name": name, "size": size})
            if len(files) >= max_files:
                truncated = True
                break
        if truncated:
            break
    return {"ok": True, "files": files, "truncated": truncated}
