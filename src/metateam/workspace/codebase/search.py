"""Symbol-aware similarity and reference lookups over the SQLite index."""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Any, Optional

from . import store
from .model import CODE_SUFFIXES, CodebaseIndex, FileEntry

_WORD_CHARS = r"\w$"


_CAMEL_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+")


def tokens(text: str) -> list[str]:
    """Search tokens: words, camelCase/snake_case subtokens, CJK bigrams."""
    raw_parts = re.split(r"[^\w$]+", text or "")
    out: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        tok = value.lower().strip()
        if len(tok) >= 2 and tok not in seen:
            seen.add(tok)
            out.append(tok)

    for part in raw_parts:
        if not part:
            continue
        add(part)
        if part.isascii():
            pieces = _CAMEL_SPLIT_RE.findall(part)
            if len(pieces) > 1:
                for piece in pieces:
                    add(piece)
        elif any("\u4e00" <= ch <= "\u9fff" for ch in part) and len(part) > 2:
            # SQLite unicode61 keeps a whole Chinese phrase as one token;
            # bigrams make Chinese capability queries match code comments/names.
            for i in range(len(part) - 1):
                add(part[i : i + 2])
    return out


def _trigrams(text: str) -> set[str]:
    clean = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if len(clean) < 3:
        return {clean} if clean else set()
    return {clean[i : i + 3] for i in range(len(clean) - 2)}


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fts_or(parts: list[str]) -> str:
    return " OR ".join(f'"{p}"*' for p in parts)


@functools.lru_cache(maxsize=256)
def _word_regex(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![{_WORD_CHARS}]){re.escape(name)}(?![{_WORD_CHARS}])")


def _looks_like_path(value: str) -> bool:
    if "/" in value or "\\" in value:
        return True
    # "os.path" / "logging.Logger" are symbols, not paths; only real source
    # suffixes opt into path impact.
    return Path(value).suffix.lower() in CODE_SUFFIXES


def _db_available(index: CodebaseIndex) -> bool:
    if not index.workspace:
        return False
    path = Path(index.db_path) if index.db_path else store.db_path(Path(index.workspace))
    return path.is_file()


def _connect(index: CodebaseIndex):
    if not index.workspace:
        return None
    return store.connect(Path(index.workspace))


def find_similar(
    index: CodebaseIndex,
    query: str,
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    if _db_available(index):
        try:
            return _find_similar_db(index, q, limit)
        except Exception:
            pass
    return _find_similar_memory(index, q, limit)


def _find_similar_db(
    index: CodebaseIndex, query: str, limit: int
) -> list[dict[str, Any]]:
    conn = _connect(index)
    if conn is None:
        return _find_similar_memory(index, query, limit)
    file_map: dict[str, FileEntry] = {fe.path: fe for fe in index.files}
    agg: dict[str, dict[str, Any]] = {}
    def_keys: set[tuple[str, str, int]] = set()
    q_lower = query.lower()
    q_tokens = tokens(query)

    def bump(path: str, score: float, reason: str = "") -> dict[str, Any]:
        item = agg.setdefault(
            path, {"score": 0.0, "reasons": [], "defs": []}
        )
        item["score"] += score
        if reason and reason not in item["reasons"]:
            item["reasons"].append(reason)
        return item

    try:
        # Path / filename matches.
        like = f"%{_like_escape(q_lower)}%"
        for row in conn.execute(
            "SELECT path FROM files WHERE lower(path) LIKE ? ESCAPE '\\' LIMIT 80",
            (like,),
        ):
            path = str(row["path"])
            bump(path, 8.0, "path_contains_query")
            stem = Path(path).stem.lower()
            if stem == q_lower:
                bump(path, 6.0, "filename_match")
            elif q_lower in stem:
                bump(path, 3.0, "filename_match")

        # Per-token path hits catch "auth" -> pkg/auth.py and auth_service.py.
        for token in q_tokens:
            token_like = f"%{_like_escape(token)}%"
            for row in conn.execute(
                "SELECT path FROM files WHERE lower(path) LIKE ? ESCAPE '\\' LIMIT 40",
                (token_like,),
            ):
                bump(str(row["path"]), 1.5, "path_token")

        # Declared symbols: exact query, exact token, prefix, contains.
        symbol_queries: list[tuple[str, float, str]] = [(query, 8.0, "symbol")]
        for token in q_tokens:
            symbol_queries.append((token, 5.0, "symbol"))
        for term, exact_score, reason in symbol_queries:
            term_lower = term.lower()
            rows = conn.execute(
                "SELECT path, name, kind, start_line, signature FROM symbols "
                "WHERE lower(name)=? OR lower(name) LIKE ? ESCAPE '\\' "
                "ORDER BY lower(name), path, start_line LIMIT 80",
                (term_lower, f"%{_like_escape(term_lower)}%"),
            ).fetchall()
            for row in rows:
                name = str(row["name"])
                name_l = name.lower()
                if name_l == term_lower:
                    score = exact_score
                    label = reason
                elif name_l.startswith(term_lower):
                    score = 2.5
                    label = "symbol_prefix"
                else:
                    score = 1.2
                    label = "symbol_partial"
                item = bump(str(row["path"]), score, f"{label}:{name}")
                key = (str(row["path"]), name, int(row["start_line"]))
                if len(item["defs"]) < 6 and key not in def_keys:
                    def_keys.add(key)
                    item["defs"].append(
                        {
                            "name": name,
                            "line": int(row["start_line"]),
                            "kind": str(row["kind"]),
                            "signature": str(row["signature"]),
                        }
                    )

        # Function-body resemblance via FTS chunks (BM25 order, bounded boost).
        if q_tokens and store.has_fts(conn):
            match = _fts_or(q_tokens)
            try:
                rows = conn.execute(
                    "SELECT c.path, c.name, bm25(chunks_fts) AS rank "
                    "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
                    "WHERE chunks_fts MATCH ? ORDER BY rank LIMIT 80",
                    (match,),
                ).fetchall()
            except Exception:
                rows = []
            for row in rows:
                try:
                    boost = 4.0 + min(4.0, max(0.0, -float(row["rank"])))
                except (TypeError, ValueError):
                    boost = 4.0
                bump(
                    str(row["path"]),
                    boost,
                    f"code_match:{row['name']}" if row["name"] else "code_match",
                )
    finally:
        conn.close()

    # Lightweight semantic-ish similarity: character trigram overlap between
    # the query and each candidate's path + symbol names. This catches
    # subword/typo/CJK wording differences that exact LIKE/FTS miss.
    q_tri = _trigrams(query)
    if q_tri:
        candidates = list(agg.keys())
        if len(candidates) < 5:
            candidates = list(file_map.keys())[:400]
        for path in candidates:
            entry = file_map.get(path)
            if entry is None:
                continue
            corpus = " ".join([path, *entry.symbols[:20]])
            tri = _trigrams(corpus)
            if not tri:
                continue
            overlap = len(q_tri & tri)
            if not overlap:
                continue
            ratio = overlap / max(1, len(q_tri))
            boost = min(2.5, ratio * 4.0)
            if boost >= 0.35:
                bump(path, boost, "semantic_trigram")

    results: list[dict[str, Any]] = []
    for path, item in agg.items():
        if item["score"] <= 0:
            continue
        entry = file_map.get(path)
        results.append(
            {
                "path": path,
                "score": round(float(item["score"]), 2),
                "symbols": (entry.symbols[:12] if entry else []),
                "reasons": item["reasons"][:6],
                "definitions": item["defs"][:6],
            }
        )
    results.sort(key=lambda x: (-x["score"], x["path"]))
    return results[:limit]


def _find_similar_memory(
    index: CodebaseIndex, query: str, limit: int
) -> list[dict[str, Any]]:
    """Fallback when the DB is absent (old snapshots, tests)."""
    q_tokens = tokens(query)
    q_lower = query.lower()
    scored: list[tuple[float, dict[str, Any]]] = []
    for fe in index.files:
        score = 0.0
        reasons: list[str] = []
        path_l = fe.path.lower()
        base = Path(fe.path).stem.lower()
        if q_lower in path_l:
            score += 8.0
            reasons.append("path_contains_query")
        if q_lower == base or q_lower in base:
            score += 6.0
            reasons.append("filename_match")
        for token in q_tokens:
            if token in path_l:
                score += 1.5
            for sym in fe.symbols:
                sym_l = sym.lower()
                if token == sym_l:
                    score += 5.0
                    reasons.append(f"symbol:{sym}")
                elif token in sym_l or sym_l in token:
                    score += 2.0
                    reasons.append(f"symbol_partial:{sym}")
        for sym in fe.symbols:
            overlap = len(set(q_tokens) & set(tokens(sym)))
            if overlap:
                score += overlap * 1.2
        if score <= 0:
            continue
        scored.append(
            (
                score,
                {
                    "path": fe.path,
                    "score": round(score, 2),
                    "symbols": fe.symbols[:12],
                    "reasons": list(dict.fromkeys(reasons))[:6],
                    "definitions": [],
                },
            )
        )
    scored.sort(key=lambda x: (-x[0], x[1]["path"]))
    return [item for _, item in scored[:limit]]


def find_symbols(
    index: CodebaseIndex,
    query: str,
    *,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Definitions matching a name, exact first."""
    q = (query or "").strip()
    if not q or not _db_available(index):
        return []
    conn = _connect(index)
    if conn is None:
        return []
    low = q.lower()
    try:
        rows = conn.execute(
            "SELECT name, path, kind, start_line, signature, container FROM symbols "
            "WHERE lower(name)=? OR lower(name) LIKE ? ESCAPE '\\' "
            "ORDER BY CASE WHEN lower(name)=? THEN 0 ELSE 1 END, "
            "path, start_line LIMIT ?",
            (low, f"%{_like_escape(low)}%", low, max(1, limit)),
        ).fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    return [
        {
            "name": str(r["name"]),
            "path": str(r["path"]),
            "line": int(r["start_line"]),
            "kind": str(r["kind"]),
            "signature": str(r["signature"]),
            "container": str(r["container"] or ""),
        }
        for r in rows
    ]


def find_references(
    workspace: Path,
    index: CodebaseIndex,
    symbol_or_path: str,
    *,
    limit: int = 40,
    path_hint: str = "",
    container: str = "",
) -> list[dict[str, Any]]:
    """All exact references to a symbol (or importers of a path).

    LSP is tried first for identifiers: it distinguishes same-named symbols in
    different classes/scopes. ``path_hint``/``container`` disambiguate a method
    name that exists in several classes. Any failure falls back to the SQLite
    index.
    """
    needle = (symbol_or_path or "").strip()
    if not needle:
        return []
    if _db_available(index):
        if not _looks_like_path(needle):
            try:
                from .lsp import try_references

                lsp_hits = try_references(
                    Path(workspace),
                    index,
                    needle,
                    limit=limit,
                    path_hint=path_hint,
                    container=container,
                )
                # A definition-only answer usually means the server could not
                # resolve the symbol (e.g. an unsupported import form). Fall
                # back so comments/docs and other call sites are not lost.
                if lsp_hits and any(
                    hit.get("kind") != "definition" for hit in lsp_hits
                ):
                    return lsp_hits
            except Exception:
                pass
        try:
            return _refs_db(Path(workspace).resolve(), index, needle, limit)
        except Exception:
            pass
    return _refs_memory(Path(workspace).resolve(), index, needle, limit)


def _refs_db(
    workspace: Path, index: CodebaseIndex, needle: str, limit: int
) -> list[dict[str, Any]]:
    conn = _connect(index)
    if conn is None:
        return []
    path_like = _looks_like_path(needle)
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    def_lines: dict[str, set[int]] = {}

    def add(path: str, line: int, text: str, kind: str, name: str) -> None:
        key = (path, int(line))
        if key in seen:
            return
        seen.add(key)
        hits.append(
            {
                "path": path,
                "line": int(line),
                "text": (text or "").strip()[:200],
                "kind": kind,
                "symbol": name,
                "engine": "index",
            }
        )

    try:
        effective = needle
        defs = conn.execute(
            "SELECT path, start_line, kind, signature FROM symbols "
            "WHERE name=? ORDER BY path, start_line LIMIT ?",
            (effective, max(1, limit)),
        ).fetchall()
        if not defs and not path_like:
            # "impact Auth" should resolve AuthService, not return nothing.
            row = conn.execute(
                "SELECT name FROM symbols WHERE lower(name) LIKE ? ESCAPE '\\' "
                "ORDER BY length(name), name LIMIT 1",
                (f"%{_like_escape(needle.lower())}%",),
            ).fetchone()
            if row:
                effective = str(row["name"])
                defs = conn.execute(
                    "SELECT path, start_line, kind, signature FROM symbols "
                    "WHERE name=? ORDER BY path, start_line LIMIT ?",
                    (effective, max(1, limit)),
                ).fetchall()

        candidates: list[str] = []
        for row in defs:
            path = str(row["path"])
            line = int(row["start_line"])
            def_lines.setdefault(path, set()).add(line)
            candidates.append(path)
            add(path, line, str(row["signature"]), "definition", effective)

        for row in conn.execute(
            "SELECT path FROM idents WHERE name=? LIMIT 300", (effective,)
        ):
            candidates.append(str(row["path"]))

        if not candidates and not path_like:
            like = f"%{_like_escape(needle.lower())}%"
            for row in conn.execute(
                "SELECT DISTINCT path FROM idents WHERE lower(name) LIKE ? "
                "ESCAPE '\\' LIMIT 120",
                (like,),
            ):
                candidates.append(str(row["path"]))

        if path_like:
            stem = Path(needle).stem
            like = f"%{_like_escape(stem.lower())}%"
            for row in conn.execute(
                "SELECT path, line, module, raw FROM imports "
                "WHERE lower(module) LIKE ? ESCAPE '\\' OR lower(raw) LIKE ? ESCAPE '\\' "
                "LIMIT 200",
                (like, like),
            ):
                candidate = str(row["path"])
                candidates.append(candidate)
                add(
                    candidate,
                    int(row["line"]),
                    str(row["raw"]),
                    "import",
                    stem,
                )

        scan_re = (
            _word_regex(effective)
            if not path_like
            else re.compile(re.escape(needle))
        )
        max_hits = max(limit * 3, 60)
        for path in dict.fromkeys(candidates):
            if len(hits) >= max_hits:
                break
            fp = workspace / path
            try:
                text = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for line_no, line in enumerate(text.splitlines(), 1):
                if not scan_re.search(line):
                    continue
                kind = (
                    "definition"
                    if line_no in def_lines.get(path, set())
                    else "reference"
                )
                add(path, line_no, line, kind, effective)
                if len(hits) >= max_hits:
                    break
    finally:
        conn.close()

    hits.sort(key=lambda h: (0 if h["kind"] == "definition" else 1, h["path"], h["line"]))
    return hits[:limit]


def _refs_memory(
    workspace: Path, index: CodebaseIndex, needle: str, limit: int
) -> list[dict[str, Any]]:
    path_like = _looks_like_path(needle)
    names = {needle}
    if path_like:
        base = Path(needle)
        names.update({base.name, base.stem})
    regexes = [
        _word_regex(name) if not path_like else re.compile(re.escape(name))
        for name in names
        if name
    ]
    hits: list[dict[str, Any]] = []
    for entry in index.files:
        fp = workspace / entry.path
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            if any(rx.search(line) for rx in regexes):
                hits.append(
                    {
                        "path": entry.path,
                        "line": line_no,
                        "text": line.strip()[:200],
                        "kind": "reference",
                        "symbol": needle,
                        "engine": "index",
                    }
                )
                if len(hits) >= limit:
                    return hits
    return hits


def find_callers(
    index: CodebaseIndex,
    symbol: str,
    *,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """AST call-graph callers of ``symbol``, including cross-file importers."""
    q = (symbol or "").strip()
    if not q or not _db_available(index):
        return []
    conn = _connect(index)
    if conn is None:
        return []
    low = q.lower()
    rows: list[Any] = []
    def_paths: set[str] = set()
    try:
        rows = conn.execute(
            "SELECT path, caller, line FROM calls WHERE lower(callee)=? "
            "ORDER BY path, line LIMIT ?",
            (low, max(1, int(limit))),
        ).fetchall()
        for r in conn.execute(
            "SELECT DISTINCT path FROM symbols WHERE lower(name)=? LIMIT 12",
            (low,),
        ).fetchall():
            def_paths.add(str(r["path"]))
    except Exception:
        rows = []
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    for r in rows:
        key = (str(r["path"]), str(r["caller"] or ""), int(r["line"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "path": str(r["path"]),
                "caller": str(r["caller"] or "<module>"),
                "line": int(r["line"]),
                "kind": "caller",
            }
        )
    # Cross-file callers: files that import a defining file and call the symbol.
    if def_paths:
        importer_map: dict[str, list[str]] = {}
        for target in sorted(def_paths):
            for imp in find_importers(index, target, limit=max(1, int(limit))):
                src = str(imp.get("path") or "")
                if src and src not in importer_map:
                    importer_map[src] = []
                if src and target not in importer_map[src]:
                    importer_map[src].append(target)
        if importer_map:
            conn = _connect(index)
            if conn is not None:
                try:
                    for src in importer_map:
                        for r in conn.execute(
                            "SELECT path, caller, line FROM calls "
                            "WHERE path=? AND lower(callee)=? ORDER BY line LIMIT ?",
                            (src, low, max(1, int(limit))),
                        ).fetchall():
                            key = (str(r["path"]), str(r["caller"] or ""), int(r["line"]))
                            if key in seen:
                                continue
                            seen.add(key)
                            out.append(
                                {
                                    "path": str(r["path"]),
                                    "caller": str(r["caller"] or "<module>"),
                                    "line": int(r["line"]),
                                    "kind": "caller",
                                    "cross_file": True,
                                    "imports": importer_map[src],
                                }
                            )
                            if len(out) >= max(1, int(limit)):
                                return out
                except Exception:
                    pass
                finally:
                    conn.close()
    return out[: max(1, int(limit))]


def _norm_rel(path: str) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def resolve_import_targets(
    index: CodebaseIndex,
    from_path: str,
    module: str,
) -> list[str]:
    """Resolve one import module string to workspace-relative source paths."""
    mod = (module or "").strip()
    if not mod:
        return []
    files = {fe.path for fe in index.files}
    if not files:
        return []
    cands: list[str] = []

    def add_candidates(prefix: str) -> None:
        base = _norm_rel(prefix)
        if not base:
            return
        for suffix in (
            ".py",
            "/__init__.py",
            ".ts",
            ".tsx",
            ".js",
            ".jsx",
            ".mjs",
            ".cjs",
            "/index.ts",
            "/index.tsx",
            "/index.js",
            ".go",
            ".rs",
        ):
            cands.append(base + suffix)
        cands.append(base)

    if mod.startswith(".") and ("/" in mod or mod.count(".") == 1):
        # Relative JS/TS import (./x, ../x) or Python .module
        if "/" in mod or "\\" in mod:
            parent = Path(from_path).parent.as_posix()
            joined = f"{parent}/{mod}" if parent not in ("", ".") else mod
            import posixpath

            add_candidates(posixpath.normpath(joined))
        else:
            dots = len(mod) - len(mod.lstrip("."))
            rest = mod[dots:].replace(".", "/")
            parent = Path(from_path).parent
            for _ in range(max(0, dots - 1)):
                parent = parent.parent
            base = parent.as_posix() if str(parent) != "." else ""
            if rest:
                base = f"{base}/{rest}" if base else rest
            add_candidates(base)
    else:
        mod_path = mod.replace("::", "/").replace(".", "/")
        add_candidates(mod_path)
        # Go/Rust package-qualified or monorepo nested paths.
        tail = mod_path.rsplit("/", 1)[-1]
        if tail:
            for f in files:
                if f.endswith(f"/{tail}.py") or f.endswith(f"/{tail}.ts") or f.endswith(f"/{tail}.go") or f.endswith(f"/{tail}.rs"):
                    cands.append(f)
    out: list[str] = []
    for cand in cands:
        if cand in files and cand not in out:
            out.append(cand)
    return out


def file_imports(
    index: CodebaseIndex,
    rel_path: str,
    *,
    limit: int = 60,
) -> list[dict[str, Any]]:
    """Imports of one file with resolved workspace targets."""
    if not _db_available(index):
        return []
    rel = _norm_rel(rel_path)
    conn = _connect(index)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT line, module, raw FROM imports WHERE path=? ORDER BY line LIMIT ?",
            (rel, max(1, int(limit))),
        ).fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    return [
        {
            "line": int(r["line"]),
            "module": str(r["module"] or ""),
            "targets": resolve_import_targets(index, rel, str(r["module"] or "")),
        }
        for r in rows
    ]


def find_importers(
    index: CodebaseIndex,
    target_path: str,
    *,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Files importing ``target_path`` (resolved), with import line/module."""
    if not _db_available(index):
        return []
    target = _norm_rel(target_path)
    if not target:
        return []
    conn = _connect(index)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT path, line, module FROM imports ORDER BY path, line LIMIT 4000"
        ).fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    cache: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        src = str(r["path"] or "")
        module = str(r["module"] or "")
        if not src or src == target:
            continue
        key = (src, module)
        targets = cache.get(key)
        if targets is None:
            targets = resolve_import_targets(index, src, module)
            cache[key] = targets
        if target not in targets:
            continue
        marker = (src, int(r["line"] or 0))
        if marker in seen:
            continue
        seen.add(marker)
        out.append(
            {
                "path": src,
                "line": int(r["line"] or 0),
                "module": module,
                "target": target,
                "kind": "import",
            }
        )
        if len(out) >= max(1, int(limit)):
            break
    return out


def find_callees(
    index: CodebaseIndex,
    symbol: str,
    *,
    limit: int = 40,
    path_hint: str = "",
) -> list[dict[str, Any]]:
    """AST call-graph callees of ``symbol`` (caller -> callees)."""
    q = (symbol or "").strip()
    if not q or not _db_available(index):
        return []
    conn = _connect(index)
    if conn is None:
        return []
    low = q.lower()
    try:
        if path_hint:
            rows = conn.execute(
                "SELECT path, callee, line FROM calls "
                "WHERE lower(caller)=? AND lower(path)=lower(?) "
                "ORDER BY line LIMIT ?",
                (low, path_hint, max(1, int(limit))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT path, callee, line FROM calls WHERE lower(caller)=? "
                "ORDER BY path, line LIMIT ?",
                (low, max(1, int(limit))),
            ).fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    return [
        {
            "path": str(r["path"]),
            "callee": str(r["callee"] or ""),
            "line": int(r["line"]),
            "kind": "callee",
        }
        for r in rows
    ]


def file_outline(workspace: Path, rel_path: str) -> dict[str, Any]:
    """AST outline for one file: symbols with line ranges and signatures."""
    from .parser import parse_source

    ws = Path(workspace).resolve()
    rel = str(rel_path or "").replace("\\", "/").lstrip("/")
    fp = (ws / rel).resolve()
    try:
        fp.relative_to(ws)
    except ValueError:
        return {"path": rel, "error": "path outside workspace"}
    try:
        text = fp.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return {"path": rel, "error": str(exc)}
    parsed = parse_source(rel, text)
    return {
        "path": rel,
        "language": parsed.language,
        "backend": parsed.backend,
        "parse_error": bool(parsed.parse_error),
        "symbol_count": len(parsed.symbols),
        "symbols": [
            {
                "name": sym.name,
                "kind": sym.kind,
                "line": sym.start_line,
                "end_line": sym.end_line,
                "container": sym.container,
                "signature": sym.signature,
            }
            for sym in parsed.symbols[:200]
        ],
    }


def search_code(
    index: CodebaseIndex,
    query: str,
    *,
    limit: int = 10,
    snippet_chars: int = 400,
) -> list[dict[str, Any]]:
    """Compact AST-aware search: symbols + FTS chunks + short snippets.

    Returns far fewer tokens than raw files while keeping exact definition
    locations and enough body context for the model to choose what to read.
    """
    q = (query or "").strip()
    if not q:
        return []
    hits = find_similar(index, q, limit=max(1, int(limit)) * 2)
    # Semantic (embedding) retrieval: blends in files that are conceptually
    # related even when the query shares no exact identifier/path tokens.
    try:
        from .embeddings import semantic_search

        sem_hits = semantic_search(index, q, limit=max(1, int(limit)) * 2)
    except Exception:
        sem_hits = []
    if sem_hits:
        by_path = {str(h.get("path") or ""): h for h in hits}
        file_map = {fe.path: fe for fe in index.files}
        for sh in sem_hits:
            path = str(sh.get("path") or "")
            if not path:
                continue
            sem_score = float(sh.get("semantic_score") or 0.0)
            boost = round(sem_score * 12.0, 2)
            if path in by_path:
                hit = by_path[path]
                hit["score"] = round(float(hit.get("score") or 0.0) + boost, 2)
                reasons = list(hit.get("reasons") or [])
                if "semantic_embedding" not in reasons:
                    reasons.append("semantic_embedding")
                hit["reasons"] = reasons[:7]
                hit["semantic_score"] = sem_score
            else:
                fe = file_map.get(path)
                hit = {
                    "path": path,
                    "score": boost,
                    "symbols": (fe.symbols[:12] if fe else []),
                    "reasons": ["semantic_embedding"],
                    "definitions": [],
                    "semantic_score": sem_score,
                }
                hits.append(hit)
                by_path[path] = hit
        hits.sort(key=lambda x: (-float(x.get("score") or 0.0), str(x.get("path") or "")))
    if not hits:
        return []
    q_tokens = tokens(q)
    conn = _connect(index) if _db_available(index) else None
    try:
        for hit in hits:
            path = str(hit.get("path") or "")
            snippets: list[dict[str, Any]] = []
            if conn is not None and path:
                rows: list[Any] = []
                if q_tokens and store.has_fts(conn):
                    match = _fts_or(q_tokens)
                    try:
                        rows = conn.execute(
                            "SELECT c.name, c.kind, c.start_line, c.text "
                            "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
                            "WHERE chunks_fts MATCH ? AND c.path = ? "
                            "ORDER BY bm25(chunks_fts) LIMIT 2",
                            (match, path),
                        ).fetchall()
                    except Exception:
                        rows = []
                if not rows:
                    try:
                        rows = conn.execute(
                            "SELECT name, kind, start_line, text FROM chunks "
                            "WHERE path = ? ORDER BY start_line LIMIT 1",
                            (path,),
                        ).fetchall()
                    except Exception:
                        rows = []
                for row in rows:
                    body = str(row["text"] or "").strip()
                    if len(body) > snippet_chars:
                        body = body[:snippet_chars].rstrip() + "…"
                    snippets.append(
                        {
                            "name": str(row["name"] or ""),
                            "kind": str(row["kind"] or ""),
                            "line": int(row["start_line"] or 0),
                            "text": body,
                        }
                    )
            hit["snippets"] = snippets
    finally:
        if conn is not None:
            conn.close()
    return hits[: max(1, int(limit))]
