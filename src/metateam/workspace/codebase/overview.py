"""Structure projections for the agent prompt and codebase_overview tool."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import store
from .model import CodebaseIndex


def overview(
    index: CodebaseIndex,
    *,
    max_dirs: int = 24,
    max_symbols: int = 40,
) -> dict[str, Any]:
    if index.workspace and Path(index.db_path or "").is_file():
        try:
            return _overview_db(index, max_dirs=max_dirs, max_symbols=max_symbols)
        except Exception:
            pass
    return _overview_memory(index, max_dirs=max_dirs, max_symbols=max_symbols)


def _overview_db(
    index: CodebaseIndex, *, max_dirs: int, max_symbols: int
) -> dict[str, Any]:
    conn = store.connect(Path(index.workspace))
    if conn is None:
        return _overview_memory(index, max_dirs=max_dirs, max_symbols=max_symbols)
    top_dirs: dict[str, int] = {}
    by_suffix: dict[str, int] = {}
    languages: dict[str, int] = {}
    sample_symbols: list[str] = []
    top_symbols: list[dict[str, Any]] = []
    symbol_count = index.symbol_count
    reference_count = index.reference_count
    try:
        for row in conn.execute("SELECT path, suffix, lang FROM files"):
            path = str(row["path"])
            top = path.split("/", 1)[0] if "/" in path else "."
            top_dirs[top] = top_dirs.get(top, 0) + 1
            suffix = str(row["suffix"] or "(none)")
            by_suffix[suffix] = by_suffix.get(suffix, 0) + 1
            lang = str(row["lang"] or "")
            if lang:
                languages[lang] = languages.get(lang, 0) + 1
        sample_symbols = [
            str(r["name"])
            for r in conn.execute(
                "SELECT name FROM symbols WHERE kind NOT IN ('variable', 'constant') "
                "GROUP BY name ORDER BY MIN(path), MIN(start_line) LIMIT ?",
                (max_symbols,),
            )
        ]
        symbol_count = int(
            conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
        )
        reference_count = int(
            conn.execute("SELECT COALESCE(SUM(count), 0) FROM idents").fetchone()[0]
        )
        top_symbols = [
            {
                "name": str(r["name"]),
                "files": int(r["files"]),
                "kind": str(r["kind"] or ""),
            }
            for r in conn.execute(
                "SELECT d.name AS name, COUNT(DISTINCT i.path) AS files, "
                "MIN(d.kind) AS kind "
                "FROM idents i "
                "JOIN (SELECT name, kind FROM symbols "
                "      WHERE kind IN ('class', 'interface', 'struct', 'trait', "
                "                      'enum', 'type') AND container = '' "
                "      GROUP BY name) d ON d.name = i.name "
                "GROUP BY d.name ORDER BY files DESC, d.name LIMIT 20"
            )
        ]
    finally:
        conn.close()

    dir_items = sorted(top_dirs.items(), key=lambda x: (-x[1], x[0]))[:max_dirs]
    suf_items = sorted(by_suffix.items(), key=lambda x: (-x[1], x[0]))
    return {
        "file_count": index.file_count(),
        "built_at": index.built_at,
        "backend": index.backend,
        "partial": bool(index.dirty),
        "top_dirs": [{"name": k, "files": v} for k, v in dir_items],
        "by_suffix": [{"suffix": k, "files": v} for k, v in suf_items[:20]],
        "languages": [
            {"lang": k, "files": v}
            for k, v in sorted(languages.items(), key=lambda x: (-x[1], x[0]))[:12]
        ],
        "symbol_count": symbol_count,
        "reference_count": reference_count,
        "sample_symbols": sample_symbols[:max_symbols],
        "top_symbols": top_symbols,
    }


def _overview_memory(
    index: CodebaseIndex, *, max_dirs: int, max_symbols: int
) -> dict[str, Any]:
    by_suffix: dict[str, int] = {}
    top_dirs: dict[str, int] = {}
    languages: dict[str, int] = {}
    symbols: list[str] = []
    for fe in index.files:
        by_suffix[fe.suffix or "(none)"] = by_suffix.get(fe.suffix or "(none)", 0) + 1
        top = fe.path.split("/", 1)[0] if "/" in fe.path else "."
        top_dirs[top] = top_dirs.get(top, 0) + 1
        if fe.lang:
            languages[fe.lang] = languages.get(fe.lang, 0) + 1
        for sym in fe.symbols:
            if sym not in symbols:
                symbols.append(sym)
            if len(symbols) >= max_symbols:
                break

    dir_items = sorted(top_dirs.items(), key=lambda x: (-x[1], x[0]))[:max_dirs]
    suf_items = sorted(by_suffix.items(), key=lambda x: (-x[1], x[0]))
    return {
        "file_count": index.file_count(),
        "built_at": index.built_at,
        "backend": index.backend,
        "partial": bool(index.dirty),
        "top_dirs": [{"name": k, "files": v} for k, v in dir_items],
        "by_suffix": [{"suffix": k, "files": v} for k, v in suf_items[:20]],
        "languages": [
            {"lang": k, "files": v}
            for k, v in sorted(languages.items(), key=lambda x: (-x[1], x[0]))[:12]
        ],
        "symbol_count": index.symbol_count,
        "reference_count": index.reference_count,
        "sample_symbols": symbols[:max_symbols],
        "top_symbols": [],
    }


def format_overview_block(index: CodebaseIndex, *, max_chars: int = 1800) -> str:
    ov = overview(index)
    lines = [
        "## Codebase memory (structure projection)",
        f"Indexed files: {ov['file_count']} · parser: {ov.get('backend', 'regex')}",
        "Top dirs: "
        + ", ".join(f"{d['name']}({d['files']})" for d in ov["top_dirs"][:12]),
        "Suffixes: "
        + ", ".join(f"{s['suffix']}:{s['files']}" for s in ov["by_suffix"][:10]),
    ]
    if ov.get("partial"):
        lines.append(
            "Index is still building: counts are partial. Call again after the "
            "background build finishes before concluding the repo is small."
        )
    if ov.get("languages"):
        lines.append(
            "Languages: "
            + ", ".join(f"{l['lang']}:{l['files']}" for l in ov["languages"][:8])
        )
    if ov.get("symbol_count"):
        lines.append(
            f"Symbols: {ov['symbol_count']} · identifier refs: {ov['reference_count']}"
        )
    if ov.get("top_symbols"):
        lines.append(
            "Key symbols (fan-in): "
            + ", ".join(
                f"{s['name']}({s['files']})" for s in ov["top_symbols"][:15]
            )
        )
    elif ov["sample_symbols"]:
        lines.append("Sample symbols: " + ", ".join(ov["sample_symbols"][:30]))
    lines.append(
        "Before creating new modules, call codebase_find_similar. "
        "Before risky edits, call codebase_impact (definition + every reference). "
        "Prefer extending existing assets over parallel reimplementation."
    )
    text = "\n".join(lines)
    if len(text) > max_chars:
        return text[: max_chars - 20] + "\n…[truncated]"
    return text
