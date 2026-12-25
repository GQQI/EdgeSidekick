"""Incremental index builder.

A resync stats every source file but only re-parses files whose size/mtime
changed (and only rewrites rows when the content hash changed too). Mutating
tools call ``invalidate_index``; the next tool call then repays only the
changed files instead of rebuilding the whole workspace.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from . import store
from .model import (
    CODE_SUFFIXES,
    MAX_FILE_BYTES,
    SKIP_DIRS,
    CodebaseIndex,
    max_files_default,
)
from .parser import backend_name, language_for, parse_source

_BUILD_LOCK_GUARD = threading.Lock()
_BUILD_LOCKS: dict[str, threading.Lock] = {}
_INDEX_BUILDING: set[str] = set()
_BINARY_PROBE = 8192


def _workspace_key(workspace: Path) -> str:
    try:
        return os.path.normcase(str(workspace.resolve()))
    except OSError:
        return str(workspace)


def _lock_for(workspace: Path) -> threading.Lock:
    key = _workspace_key(workspace)
    with _BUILD_LOCK_GUARD:
        lock = _BUILD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _BUILD_LOCKS[key] = lock
        return lock


def walk_source_paths(root: Path):
    """Yield files without descending into SKIP_DIRS or gitignored trees.

    ``Path.rglob`` enumerates node_modules/.git before a caller can skip them,
    which on a desktop checkout blocks the request thread for minutes.
    """
    ignore = None
    try:
        # Lazy import: repo_search re-exports SKIP_DIRS from this package.
        from ..repo_search import IgnoreStack

        ignore = IgnoreStack(root)
    except Exception:
        ignore = None

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept_dirs = []
        for name in dirnames:
            if name in SKIP_DIRS:
                continue
            if ignore is not None:
                try:
                    if ignore.ignored(Path(dirpath) / name, is_dir=True):
                        continue
                except Exception:
                    pass
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in filenames:
            path = Path(dirpath) / name
            if ignore is not None:
                try:
                    if ignore.ignored(path, is_dir=False):
                        continue
                except Exception:
                    pass
            yield path


def _decode(data: bytes) -> Optional[str]:
    if b"\x00" in data[:_BINARY_PROBE]:
        return None
    return data.decode("utf-8", errors="ignore")


def sync_index(
    workspace: Path,
    *,
    reparse_all: bool = False,
    max_files: Optional[int] = None,
    time_budget_sec: Optional[float] = None,
) -> CodebaseIndex:
    ws = workspace.resolve()
    limit = max_files or max_files_default()
    if not ws.is_dir():
        return CodebaseIndex(workspace=str(ws), built_at=time.time())

    with _lock_for(ws):
        conn = store.connect(ws, create=True)
        if conn is None:
            return CodebaseIndex(workspace=str(ws), built_at=time.time())
        try:
            existing_version = store.schema_version(conn)
            if existing_version and existing_version != store.SCHEMA_VERSION:
                # Old/corrupt schema: start over rather than mixing row shapes.
                conn.close()
                store.drop(ws)
                conn = store.connect(ws, create=True)
                if conn is None:
                    return CodebaseIndex(workspace=str(ws), built_at=time.time())
            try:
                store.ensure_schema(conn)
            except sqlite3.DatabaseError:
                # A torn/corrupt DB must not take the workspace down with it.
                conn.close()
                store.drop(ws)
                conn = store.connect(ws, create=True)
                if conn is None:
                    return CodebaseIndex(workspace=str(ws), built_at=time.time())
                store.ensure_schema(conn)
            existing = store.existing_files(conn)
            keep: set[str] = set()
            truncated = False
            parsed_count = 0
            started = time.perf_counter()
            deadline = started + time_budget_sec if time_budget_sec else None

            conn.execute("BEGIN IMMEDIATE")
            try:
                forced = store.take_changed_paths(conn)
                for fp in walk_source_paths(ws):
                    if len(keep) >= limit:
                        truncated = True
                        break
                    if deadline is not None and time.perf_counter() >= deadline:
                        # Tool calls get a bounded first build; the background
                        # builder (or the next call) finishes the remaining files.
                        truncated = True
                        break
                    suffix = fp.suffix.lower()
                    if not suffix or suffix not in CODE_SUFFIXES:
                        continue
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    rel = fp.relative_to(ws).as_posix()
                    keep.add(rel)
                    old = existing.get(rel)
                    if (
                        not reparse_all
                        and rel not in forced
                        and old is not None
                        and old[0] == st.st_size
                        and old[1] == st.st_mtime_ns
                    ):
                        continue
                    if st.st_size > MAX_FILE_BYTES:
                        store.delete_path(conn, rel)
                        continue
                    try:
                        data = fp.read_bytes()
                    except OSError:
                        continue
                    digest = hashlib.sha1(data).hexdigest()
                    if (
                        not reparse_all
                        and rel not in forced
                        and old is not None
                        and old[2] == digest
                    ):
                        store.touch_file_meta(
                            conn, rel, size=st.st_size, mtime_ns=st.st_mtime_ns
                        )
                        continue
                    text = _decode(data)
                    if text is None:
                        store.delete_path(conn, rel)
                        continue
                    try:
                        parsed = parse_source(rel, text)
                        store.replace_file(
                            conn,
                            path=rel,
                            suffix=suffix,
                            lang=parsed.language or language_for(suffix),
                            size=st.st_size,
                            mtime_ns=st.st_mtime_ns,
                            content_hash=digest,
                            parsed=parsed,
                        )
                    except Exception:
                        # One hostile file must not abort the workspace build.
                        store.delete_path(conn, rel)
                        continue
                    parsed_count += 1
                    if parsed_count % 200 == 0:
                        # Keep the write lock from starving a waiting tool.
                        conn.execute("COMMIT")
                        conn.execute("BEGIN IMMEDIATE")

                if not truncated:
                    store.delete_missing(conn, keep)
                elif forced - keep:
                    # A capped scan did not reach every pinned path; keep them
                    # pinned so a later uncapped sync still re-parses them.
                    store.add_changed_paths(conn, forced - keep)
                store.refresh_meta(
                    conn,
                    workspace=ws,
                    backend=backend_name(),
                    built_at=time.time(),
                )
                if truncated:
                    store.set_dirty(conn)
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

            _unlink_legacy_json(ws)
            return store.read_snapshot(conn, ws) or CodebaseIndex(
                workspace=str(ws), built_at=time.time()
            )
        finally:
            conn.close()


def build_index(workspace: Path, *, max_files: Optional[int] = None) -> CodebaseIndex:
    """Full rebuild (re-parse every source file)."""
    return sync_index(workspace, reparse_all=True, max_files=max_files)


def load_index(workspace: Path) -> Optional[CodebaseIndex]:
    ws = workspace.resolve()
    conn = store.connect(ws)
    if conn is None:
        return None
    try:
        if store.schema_version(conn) != store.SCHEMA_VERSION:
            return None
        return store.read_snapshot(conn, ws)
    except Exception:
        return None
    finally:
        conn.close()


def peek_index(
    workspace: Path, *, max_age_sec: float = 300
) -> Optional[CodebaseIndex]:
    """Return a fresh snapshot without scanning the tree (chat hot path)."""
    ws = workspace.resolve()
    conn = store.connect(ws)
    if conn is None:
        return None
    try:
        if store.schema_version(conn) != store.SCHEMA_VERSION:
            return None
        if store.is_dirty(conn):
            return None
        snap = store.read_snapshot(conn, ws)
        if snap is None:
            return None
        if (time.time() - snap.built_at) > max_age_sec:
            return None
        return snap
    except Exception:
        return None
    finally:
        conn.close()


def get_or_build_index(
    workspace: Path,
    *,
    force: bool = False,
    max_age_sec: float = 300,
) -> CodebaseIndex:
    ws = workspace.resolve()
    if not force:
        cached = load_index(ws)
        if (
            cached is not None
            and (time.time() - cached.built_at) <= max_age_sec
            and not cached.dirty
            and _cache_still_valid(ws, cached)
        ):
            return cached
    return sync_index(ws, time_budget_sec=8.0)


def _cache_still_valid(workspace: Path, index: CodebaseIndex) -> bool:
    """Reject a snapshot when indexed files were deleted behind our back."""
    if not index.files:
        for fp in walk_source_paths(workspace):
            try:
                if fp.is_file() and fp.suffix.lower() in CODE_SUFFIXES:
                    return False
            except OSError:
                continue
        return True
    for entry in index.files[:80]:
        try:
            if not (workspace / entry.path).is_file():
                return False
        except OSError:
            return False
    return True


def save_index(workspace: Path, index: CodebaseIndex) -> Path:
    """Compatibility helper: make sure the DB reflects this snapshot."""
    ws = workspace.resolve()
    current = load_index(ws)
    if current is not None and current.built_at == index.built_at:
        return store.db_path(ws)
    sync_index(ws)
    return store.db_path(ws)


def invalidate_index(workspace: Path, paths: Optional[list[str]] = None) -> None:
    """Mark the index stale. The next read reparses only changed files."""
    try:
        store.mark_dirty(workspace.resolve(), paths)
    except Exception:
        pass


def drop_index(workspace: Path) -> None:
    store.drop(workspace.resolve())


def schedule_index_build(workspace: Path) -> None:
    """Build/freshen the index on a daemon thread so chat is not blocked."""
    ws = workspace.resolve()
    key = _workspace_key(ws)
    with _BUILD_LOCK_GUARD:
        if key in _INDEX_BUILDING:
            return
        _INDEX_BUILDING.add(key)

    def _run() -> None:
        try:
            sync_index(ws)
        except Exception:
            pass
        finally:
            with _BUILD_LOCK_GUARD:
                _INDEX_BUILDING.discard(key)

    threading.Thread(target=_run, name="codebase-index", daemon=True).start()


def _unlink_legacy_json(workspace: Path) -> None:
    legacy = store.json_path(workspace)
    try:
        if legacy.exists():
            legacy.unlink()
    except OSError:
        pass
