"""Session-agent dossiers stored in the user data dir (not a workspace).

The 会话版 agent keeps its 记忆 / 做法 / 纪要 / 材料 documents here, next to
``memory/`` and ``skills/``, so switching workspace does not hide them.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from ...core.config import get_settings
from ...runtime.dossier_name import dossier_doc_name
from ..schemas import AgentDossierDeleteBody, AgentDossierWriteBody

router = APIRouter(prefix="/api/agents", tags=["agents"])

FOLDERS = ("memory", "playbook", "journal", "files")

_SEG_CLEAN = re.compile(r"[\\/:*?\"<>|]+")


def _slug(value: str) -> str:
    raw = _SEG_CLEAN.sub("-", str(value or "").strip()).strip("-. ")
    if not raw or raw in {".", ".."} or ".." in raw.split("."):
        raise HTTPException(400, "invalid agent id")
    return raw[:64]


def _doc_name(value: str) -> str:
    raw = str(value or "").strip()
    if not raw or raw in {".", ".."}:
        raise HTTPException(400, "invalid document name")
    name = dossier_doc_name(raw, "note")
    if name in {".md"} or ".." in Path(name).name.split("."):
        raise HTTPException(400, "invalid document name")
    return name


def dossier_root(agent: str) -> Path:
    root = get_settings().agents_dir.resolve()
    target = (root / _slug(agent)).resolve()
    if target != root and root not in target.parents:
        raise HTTPException(400, "invalid agent id")
    return target


def _folder(value: str) -> str:
    key = str(value or "").strip().lower()
    if key not in FOLDERS:
        raise HTTPException(400, f"folder must be one of {', '.join(FOLDERS)}")
    return key


@router.get("/dossier")
def api_dossier_list(agent: str) -> dict[str, Any]:
    """List one agent's dossier documents (title + body)."""
    root = dossier_root(agent)
    if not root.is_dir():
        return {"agent": _slug(agent), "root": str(root), "docs": []}
    docs: list[dict[str, Any]] = []
    for folder in FOLDERS:
        folder_dir = root / folder
        if not folder_dir.is_dir():
            continue
        for fp in sorted(folder_dir.glob("*.md")):
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            docs.append({"folder": folder, "name": fp.name, "text": text})
    return {"agent": _slug(agent), "root": str(root), "docs": docs}


@router.put("/dossier")
def api_dossier_write(body: AgentDossierWriteBody) -> dict[str, Any]:
    """Create or overwrite one dossier document."""
    root = dossier_root(body.agent)
    folder = _folder(body.folder)
    dest = root / folder / _doc_name(body.name)
    resolved = dest.resolve()
    if root.resolve() not in resolved.parents:
        raise HTTPException(400, "invalid path")
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(str(body.text or ""), encoding="utf-8")
    except OSError as exc:
        raise HTTPException(500, f"write failed: {exc}") from exc
    return {"path": str(resolved), "folder": folder, "name": resolved.name, "size": len(body.text or "")}


@router.delete("/dossier")
def api_dossier_delete(body: AgentDossierDeleteBody) -> dict[str, Any]:
    """Remove one dossier document."""
    root = dossier_root(body.agent)
    folder = _folder(body.folder)
    dest = (root / folder / _doc_name(body.name)).resolve()
    if root.resolve() not in dest.parents:
        raise HTTPException(400, "invalid path")
    try:
        dest.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(500, f"delete failed: {exc}") from exc
    return {"removed": str(dest)}


@router.get("/dossier/root")
def api_dossier_root() -> dict[str, str]:
    """Where dossiers live on this machine (shown in the UI)."""
    return {"root": str(get_settings().agents_dir)}
