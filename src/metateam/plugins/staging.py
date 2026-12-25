"""Application-managed scratch space for agent-authored plugin packages.

The agent must not create ``plugins-out/`` in the user's project: that folder
belongs to the user, and a package written there is neither installed nor
validated. Drafts live under the tenant data directory, outside every
workspace, and are removed after a successful install or when they go stale.
"""

from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from ..services.tenant_context import tenant_dir

DRAFT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_FILE_BYTES = 400_000
MAX_TOTAL_BYTES = 2_000_000
STALE_SECONDS = 24 * 3600

# Text formats a plugin package may contain. Binary assets such as PNG/SVG can
# be written as text; arbitrary binaries are intentionally not supported here.
ALLOWED_SUFFIXES = {
    ".json",
    ".py",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".mjs",
    ".svg",
    ".md",
    ".txt",
    ".csv",
}


class StagingError(ValueError):
    pass


def staging_root(user_id: Optional[str] = None) -> Path:
    root = tenant_dir(user_id) / "plugin_staging"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _slug(raw: str, fallback: str = "plugin") -> str:
    text = re.sub(r"[^a-z0-9-]", "", (raw or "").strip().lower())
    text = re.sub(r"-{2,}", "-", text).strip("-")[:48]
    return text or fallback


def cleanup_stale(user_id: Optional[str] = None) -> None:
    now = time.time()
    for path in staging_root(user_id).iterdir():
        if not path.is_dir():
            continue
        try:
            if now - path.stat().st_mtime > STALE_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


def begin(name: str = "", plugin_id: str = "", user_id: Optional[str] = None) -> tuple[str, Path]:
    """Create a fresh draft and return ``(draft_id, directory)``."""
    cleanup_stale(user_id)
    base = _slug(plugin_id or name, "plugin")
    draft = f"{base}-{uuid.uuid4().hex[:6]}"
    path = staging_root(user_id) / draft
    path.mkdir(parents=True, exist_ok=False)
    return draft, path


def draft_dir(draft_id: str, user_id: Optional[str] = None) -> Path:
    draft = (draft_id or "").strip()
    if not DRAFT_RE.match(draft):
        raise StagingError("无效的 draft_id")
    path = staging_root(user_id) / draft
    if not path.is_dir():
        raise StagingError(f"draft {draft} 不存在、已安装或已丢弃")
    return path


def resolve_file(root: Path, rel_path: str) -> Path:
    """Resolve a package-relative path, rejecting escapes and binaries."""
    rel = (rel_path or "").replace("\\", "/").strip()
    if rel.startswith("/") or ":" in rel.split("/", 1)[0]:
        raise StagingError("path must be relative to the draft")
    if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
        raise StagingError("path must stay inside the draft")
    base = root.resolve()
    target = (base / rel).resolve()
    if base not in target.parents:
        raise StagingError("path must stay inside the draft")
    if target.suffix.lower() not in ALLOWED_SUFFIXES:
        raise StagingError(f"不支持的文件类型：{target.suffix or '(none)'}；请使用文本文件或 .svg")
    return target


def write_file(
    draft_id: str,
    rel_path: str,
    content: str,
    user_id: Optional[str] = None,
) -> Path:
    root = draft_dir(draft_id, user_id)
    target = resolve_file(root, rel_path)
    text = "" if content is None else str(content)
    data = text.encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise StagingError(f"单个文件过大（上限 {MAX_FILE_BYTES // 1000}KB）")
    used = sum(
        item.stat().st_size
        for item in root.rglob("*")
        if item.is_file() and item != target
    )
    if used + len(data) > MAX_TOTAL_BYTES:
        raise StagingError(f"草稿总大小过大（上限 {MAX_TOTAL_BYTES // 1000}KB）")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def list_files(draft_id: str, user_id: Optional[str] = None) -> list[str]:
    root = draft_dir(draft_id, user_id)
    return sorted(
        item.relative_to(root).as_posix()
        for item in root.rglob("*")
        if item.is_file() and not any(part.startswith(".") for part in item.relative_to(root).parts)
    )


def read_draft_file(
    draft_id: str,
    rel_path: str,
    user_id: Optional[str] = None,
) -> str:
    root = draft_dir(draft_id, user_id)
    target = resolve_file(root, rel_path)
    if not target.is_file():
        raise StagingError(f"{rel_path} 不存在")
    return target.read_text(encoding="utf-8", errors="replace")


def discard(draft_id: str, user_id: Optional[str] = None) -> None:
    draft = (draft_id or "").strip()
    if not DRAFT_RE.match(draft):
        raise StagingError("无效的 draft_id")
    shutil.rmtree(staging_root(user_id) / draft, ignore_errors=True)


def active_drafts(user_id: Optional[str] = None) -> list[str]:
    cleanup_stale(user_id)
    return sorted(
        path.name
        for path in staging_root(user_id).iterdir()
        if path.is_dir() and DRAFT_RE.match(path.name)
    )
