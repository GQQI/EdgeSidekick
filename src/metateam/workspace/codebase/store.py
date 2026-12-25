"""SQLite storage for the codebase symbol index.

One database per workspace at ``<workspace>/.sidekick/codebase.db``. WAL mode
keeps tool-call reads from blocking the background builder.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

from .model import (
    FileEntry,
    INDEX_VERSION,
    CodebaseIndex,
)
from .parser import ParsedFile

SCHEMA_VERSION = INDEX_VERSION
_META_DIRTY = "dirty"
_META_CHANGED = "changed_paths"

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS files (
        path TEXT PRIMARY KEY,
        suffix TEXT NOT NULL DEFAULT '',
        lang TEXT NOT NULL DEFAULT '',
        size INTEGER NOT NULL DEFAULT 0,
        mtime_ns INTEGER NOT NULL DEFAULT 0,
        content_hash TEXT NOT NULL DEFAULT '',
        symbols_json TEXT NOT NULL DEFAULT '[]',
        ident_count INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS symbols (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL,
        name TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT '',
        start_line INTEGER NOT NULL DEFAULT 0,
        end_line INTEGER NOT NULL DEFAULT 0,
        signature TEXT NOT NULL DEFAULT '',
        container TEXT NOT NULL DEFAULT '',
        lang TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_path ON symbols(path)",
    """
    CREATE TABLE IF NOT EXISTS idents (
        path TEXT NOT NULL,
        name TEXT NOT NULL,
        count INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (path, name)
    ) WITHOUT ROWID
    """,
    "CREATE INDEX IF NOT EXISTS idx_idents_name ON idents(name)",
    """
    CREATE TABLE IF NOT EXISTS imports (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL,
        line INTEGER NOT NULL DEFAULT 0,
        module TEXT NOT NULL DEFAULT '',
        raw TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_imports_path ON imports(path)",
    "CREATE INDEX IF NOT EXISTS idx_imports_module ON imports(module)",
    """
    CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT '',
        start_line INTEGER NOT NULL DEFAULT 0,
        end_line INTEGER NOT NULL DEFAULT 0,
        text TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path)",
    """
    CREATE TABLE IF NOT EXISTS calls (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL,
        caller TEXT NOT NULL DEFAULT '',
        callee TEXT NOT NULL DEFAULT '',
        line INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_calls_path ON calls(path)",
    "CREATE INDEX IF NOT EXISTS idx_calls_caller ON calls(caller)",
    "CREATE INDEX IF NOT EXISTS idx_calls_callee ON calls(callee)",
    """
    CREATE TABLE IF NOT EXISTS embeddings (
        path TEXT NOT NULL,
        model TEXT NOT NULL,
        doc_hash TEXT NOT NULL DEFAULT '',
        dims INTEGER NOT NULL DEFAULT 0,
        vector BLOB NOT NULL,
        updated_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (path, model)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_embeddings_model ON embeddings(model)",
)

_FTS_SCHEMA = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
        text, name, path,
        content='chunks', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2 tokenchars _'
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
        name, signature, path,
        content='symbols', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2 tokenchars _'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
        INSERT INTO chunks_fts(rowid, text, name, path)
        VALUES (new.id, new.text, new.name, new.path);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, name, path)
        VALUES ('delete', old.id, old.text, old.name, old.path);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS symbols_ai AFTER INSERT ON symbols BEGIN
        INSERT INTO symbols_fts(rowid, name, signature, path)
        VALUES (new.id, new.name, new.signature, new.path);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS symbols_ad AFTER DELETE ON symbols BEGIN
        INSERT INTO symbols_fts(symbols_fts, rowid, name, signature, path)
        VALUES ('delete', old.id, old.name, old.signature, old.path);
    END
    """,
)


def db_path(workspace: Path) -> Path:
    return workspace.resolve() / ".sidekick" / "codebase.db"


def json_path(workspace: Path) -> Path:
    """Old snapshot path, kept only for cleanup."""
    return workspace.resolve() / ".sidekick" / "codebase_index.json"


def connect(workspace: Path, *, create: bool = False) -> Optional[sqlite3.Connection]:
    path = db_path(workspace)
    if not path.exists() and not create:
        return None
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
    except sqlite3.DatabaseError:
        conn.close()
        return None
    return conn


def ensure_schema(conn: sqlite3.Connection) -> bool:
    """Create tables/triggers. Returns True when FTS5 is available."""
    for stmt in _SCHEMA:
        conn.execute(stmt)
    fts = True
    try:
        for stmt in _FTS_SCHEMA:
            conn.execute(stmt)
    except sqlite3.DatabaseError:
        fts = False
    set_meta(conn, "version", str(SCHEMA_VERSION))
    return fts


def has_fts(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunks_fts'"
    ).fetchone()
    return row is not None


def get_meta(conn: sqlite3.Connection, key: str) -> str:
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    except sqlite3.DatabaseError:
        return ""
    return str(row["value"]) if row else ""


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def schema_version(conn: sqlite3.Connection) -> int:
    try:
        return int(get_meta(conn, "version") or 0)
    except ValueError:
        return 0


def mark_dirty(workspace: Path, paths: Optional[Iterable[str]] = None) -> bool:
    """Flag the index for an incremental resync. Cheap; safe to call often.

    ``paths`` pins the exact files a tool just wrote, so the next sync
    re-parses them even when the size/mtime fast path would say "unchanged".
    """
    conn = connect(workspace)
    if conn is None:
        return False
    try:
        if schema_version(conn) != SCHEMA_VERSION:
            return False
        set_meta(conn, _META_DIRTY, "1")
        add_changed_paths(conn, paths or ())
        return True
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def add_changed_paths(
    conn: sqlite3.Connection, paths: Iterable[str]
) -> None:
    wanted = {str(p).replace("\\", "/").lstrip("/") for p in paths if p}
    if not wanted:
        return
    existing: set[str] = set()
    raw = get_meta(conn, _META_CHANGED)
    if raw:
        try:
            existing = {str(p) for p in json.loads(raw) if p}
        except (TypeError, ValueError):
            existing = set()
    existing.update(wanted)
    # Bounded marker: a runaway caller cannot grow the meta row forever.
    if len(existing) > 1000:
        existing = set(sorted(existing)[-1000:])
    set_meta(conn, _META_CHANGED, json.dumps(sorted(existing)))


def take_changed_paths(conn: sqlite3.Connection) -> set[str]:
    raw = get_meta(conn, _META_CHANGED)
    if not raw:
        return set()
    set_meta(conn, _META_CHANGED, "")
    try:
        return {str(p) for p in json.loads(raw) if p}
    except (TypeError, ValueError):
        return set()


def is_dirty(conn: sqlite3.Connection) -> bool:
    return get_meta(conn, _META_DIRTY) == "1"


def clear_dirty(conn: sqlite3.Connection) -> None:
    set_meta(conn, _META_DIRTY, "0")


def set_dirty(conn: sqlite3.Connection) -> None:
    set_meta(conn, _META_DIRTY, "1")


def existing_files(conn: sqlite3.Connection) -> dict[str, tuple[int, int, str]]:
    """path -> (size, mtime_ns, content_hash)."""
    try:
        rows = conn.execute(
            "SELECT path, size, mtime_ns, content_hash FROM files"
        ).fetchall()
    except sqlite3.DatabaseError:
        return {}
    return {
        str(r["path"]): (int(r["size"]), int(r["mtime_ns"]), str(r["content_hash"]))
        for r in rows
    }


def replace_file(
    conn: sqlite3.Connection,
    *,
    path: str,
    suffix: str,
    lang: str,
    size: int,
    mtime_ns: int,
    content_hash: str,
    parsed: ParsedFile,
) -> None:
    """Replace every row derived from one file (FTS triggers keep up)."""
    delete_path(conn, path)
    names: list[str] = []
    seen: set[str] = set()
    for sym in parsed.symbols:
        if sym.name not in seen:
            seen.add(sym.name)
            names.append(sym.name)
    conn.execute(
        "INSERT INTO files(path, suffix, lang, size, mtime_ns, content_hash, "
        "symbols_json, ident_count) VALUES(?,?,?,?,?,?,?,?)",
        (
            path,
            suffix,
            lang,
            int(size),
            int(mtime_ns),
            content_hash,
            json.dumps(names, ensure_ascii=False),
            sum(parsed.idents.values()),
        ),
    )
    if parsed.symbols:
        conn.executemany(
            "INSERT INTO symbols(path, name, kind, start_line, end_line, signature, "
            "container, lang) VALUES(?,?,?,?,?,?,?,?)",
            [
                (
                    path,
                    sym.name,
                    sym.kind,
                    int(sym.start_line),
                    int(sym.end_line),
                    sym.signature,
                    sym.container,
                    lang,
                )
                for sym in parsed.symbols
            ],
        )
    if parsed.idents:
        conn.executemany(
            "INSERT OR REPLACE INTO idents(path, name, count) VALUES(?,?,?)",
            [(path, name, int(count)) for name, count in parsed.idents.items()],
        )
    if parsed.imports:
        conn.executemany(
            "INSERT INTO imports(path, line, module, raw) VALUES(?,?,?,?)",
            [
                (path, int(line), module, raw)
                for line, module, raw in parsed.imports
            ],
        )
    if parsed.chunks:
        conn.executemany(
            "INSERT INTO chunks(path, name, kind, start_line, end_line, text) "
            "VALUES(?,?,?,?,?,?)",
            [
                (
                    path,
                    chunk.name,
                    chunk.kind,
                    int(chunk.start_line),
                    int(chunk.end_line),
                    chunk.text,
                )
                for chunk in parsed.chunks
            ],
        )
    if parsed.calls:
        conn.executemany(
            "INSERT INTO calls(path, caller, callee, line) VALUES(?,?,?,?)",
            [
                (path, call.caller, call.callee, int(call.line))
                for call in parsed.calls
            ],
        )


def delete_path(conn: sqlite3.Connection, path: str) -> None:
    conn.execute("DELETE FROM symbols WHERE path=?", (path,))
    conn.execute("DELETE FROM idents WHERE path=?", (path,))
    conn.execute("DELETE FROM imports WHERE path=?", (path,))
    conn.execute("DELETE FROM chunks WHERE path=?", (path,))
    conn.execute("DELETE FROM calls WHERE path=?", (path,))
    conn.execute("DELETE FROM embeddings WHERE path=?", (path,))
    conn.execute("DELETE FROM files WHERE path=?", (path,))


def delete_missing(conn: sqlite3.Connection, keep: set[str]) -> int:
    rows = conn.execute("SELECT path FROM files").fetchall()
    removed = 0
    for row in rows:
        path = str(row["path"])
        if path not in keep:
            delete_path(conn, path)
            removed += 1
    return removed


def touch_file_meta(
    conn: sqlite3.Connection,
    path: str,
    *,
    size: int,
    mtime_ns: int,
) -> None:
    conn.execute(
        "UPDATE files SET size=?, mtime_ns=? WHERE path=?",
        (int(size), int(mtime_ns), path),
    )


def refresh_meta(
    conn: sqlite3.Connection,
    *,
    workspace: Path,
    backend: str,
    built_at: float,
) -> None:
    file_count = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
    symbol_count = int(conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0])
    reference_count = int(
        conn.execute("SELECT COALESCE(SUM(count), 0) FROM idents").fetchone()[0]
    )
    set_meta(conn, "version", str(SCHEMA_VERSION))
    set_meta(conn, "workspace", str(workspace.resolve()))
    set_meta(conn, "backend", backend)
    set_meta(conn, "built_at", f"{built_at:.6f}")
    set_meta(conn, "file_count", str(file_count))
    set_meta(conn, "symbol_count", str(symbol_count))
    set_meta(conn, "reference_count", str(reference_count))
    clear_dirty(conn)


def read_snapshot(conn: sqlite3.Connection, workspace: Path) -> Optional[CodebaseIndex]:
    if schema_version(conn) != SCHEMA_VERSION:
        return None
    try:
        built_at = float(get_meta(conn, "built_at") or 0.0)
        rows = conn.execute(
            "SELECT path, suffix, lang, size, mtime_ns, content_hash, "
            "symbols_json, ident_count FROM files ORDER BY path"
        ).fetchall()
    except sqlite3.DatabaseError:
        return None
    if not rows and not get_meta(conn, "built_at"):
        return None
    files: list[FileEntry] = []
    for row in rows:
        try:
            symbols = json.loads(row["symbols_json"] or "[]")
        except (TypeError, ValueError):
            symbols = []
        files.append(
            FileEntry(
                path=str(row["path"]),
                suffix=str(row["suffix"] or ""),
                size=int(row["size"] or 0),
                mtime=float(row["mtime_ns"] or 0) / 1_000_000_000.0,
                symbols=[str(s) for s in symbols if s],
                lang=str(row["lang"] or ""),
                content_hash=str(row["content_hash"] or ""),
                identifier_count=int(row["ident_count"] or 0),
            )
        )
    return CodebaseIndex(
        version=SCHEMA_VERSION,
        workspace=str(workspace.resolve()),
        built_at=built_at,
        files=files,
        db_path=str(db_path(workspace)),
        backend=get_meta(conn, "backend") or "regex",
        symbol_count=int(get_meta(conn, "symbol_count") or 0),
        reference_count=int(get_meta(conn, "reference_count") or 0),
        total_files=int(get_meta(conn, "file_count") or len(files)),
        dirty=is_dirty(conn),
    )


def drop(workspace: Path) -> None:
    """Delete the index database and any legacy JSON snapshot."""
    for path in (
        db_path(workspace),
        Path(str(db_path(workspace)) + "-wal"),
        Path(str(db_path(workspace)) + "-shm"),
        json_path(workspace),
    ):
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass


def rows_as_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]
