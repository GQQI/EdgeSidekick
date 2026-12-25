"""Semantic code retrieval with optional remote embeddings + local fallback.

Configure an OpenAI-compatible embeddings endpoint in account prefs
(``embedding_base_url`` / ``embedding_model`` / ``embedding_api_key``) for
true cross-language semantic search. Without one, a deterministic hashed
subword embedding is used locally so search still works offline.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import os
import sqlite3
import time
import urllib.request
from pathlib import Path
from typing import Any

from . import store
from .model import CodebaseIndex

_LOCAL_DIMS = 192


def _config() -> dict[str, Any]:
    try:
        from ...session.app_prefs import load_app_prefs

        prefs = load_app_prefs()
    except Exception:
        prefs = {}
    return {
        "enabled": bool(prefs.get("embedding_enabled", True)),
        "base_url": str(prefs.get("embedding_base_url") or "").strip().rstrip("/"),
        "model": str(prefs.get("embedding_model") or "").strip(),
        "api_key": str(prefs.get("embedding_api_key") or "").strip(),
    }


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return [0.0 for _ in vec]
    return [float(v) / norm for v in vec]


def local_embedding(text: str, dims: int = _LOCAL_DIMS) -> list[float]:
    """Deterministic feature-hashed embedding over words, subtokens and trigrams."""
    from .search import tokens

    raw = (text or "").lower()
    features: list[tuple[str, float]] = []
    for tok in tokens(raw)[:600]:
        features.append((f"w:{tok}", 1.0))
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append((f"g:{tok[i : i + 3]}", 0.35))
    compact = "".join(ch for ch in raw if ch.isalnum())[:4000]
    for i in range(max(0, len(compact) - 2)):
        tri = compact[i : i + 3]
        features.append((f"c:{tri}", 0.25))
    vec = [0.0] * dims
    for feature, weight in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        idx = value % dims
        sign = 1.0 if (value >> 8) & 1 else -1.0
        vec[idx] += sign * weight
    return _normalize(vec)


def _remote_embed(texts: list[str], cfg: dict[str, Any]) -> list[list[float]] | None:
    base = str(cfg.get("base_url") or "").rstrip("/")
    model = str(cfg.get("model") or "")
    if not base or not model or not texts:
        return None
    url = base if base.endswith("/embeddings") else f"{base}/embeddings"
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    key = str(cfg.get("api_key") or "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        rows = body.get("data")
        if not isinstance(rows, list) or len(rows) != len(texts):
            return None
        ordered: list[list[float]] = [[] for _ in texts]
        for pos, row in enumerate(rows):
            idx = int(row.get("index", pos)) if isinstance(row, dict) else pos
            vec = row.get("embedding") if isinstance(row, dict) else None
            if not isinstance(vec, list) or not (0 <= idx < len(texts)):
                return None
            ordered[idx] = [float(x) for x in vec]
        return [_normalize(v) for v in ordered]
    except Exception:
        return None


def embed_texts(
    texts: list[str], *, cfg: dict[str, Any] | None = None
) -> tuple[list[list[float]], str]:
    """Embed texts with the configured endpoint, falling back to local hashing."""
    conf = cfg or _config()
    if conf.get("enabled") and conf.get("base_url") and conf.get("model"):
        remote = _remote_embed(texts, conf)
        if remote is not None:
            base_hash = hashlib.sha1(
                str(conf.get("base_url") or "").rstrip("/").encode("utf-8")
            ).hexdigest()[:8]
            return remote, f"remote:{base_hash}:{conf['model']}"
    return [local_embedding(t) for t in texts], "local:hash"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def _pack(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> list[float]:
    arr = array.array("f")
    arr.frombytes(blob)
    return list(arr)


def _doc_hash(doc: str) -> str:
    return hashlib.sha1(doc.encode("utf-8", "ignore")).hexdigest()[:16]


def _build_documents(index: CodebaseIndex, conn: sqlite3.Connection | None) -> list[tuple[str, str]]:
    docs: list[tuple[str, str]] = []
    for fe in index.files:
        parts: list[str] = [fe.path.replace("/", " ").replace("_", " ")]
        if fe.symbols:
            parts.append(" ".join(fe.symbols[:60]))
        if conn is not None:
            try:
                rows = conn.execute(
                    "SELECT name, kind, signature FROM symbols WHERE path=? LIMIT 80",
                    (fe.path,),
                ).fetchall()
                parts.extend(
                    f"{r['name']} {r['kind']} {r['signature']}".strip() for r in rows
                )
                chunks = conn.execute(
                    "SELECT text FROM chunks WHERE path=? ORDER BY start_line LIMIT 3",
                    (fe.path,),
                ).fetchall()
                parts.extend(str(c["text"] or "")[:600] for c in chunks)
            except Exception:
                pass
        docs.append((fe.path, " ".join(p for p in parts if p)[:5000]))
    return docs


def semantic_search(
    index: CodebaseIndex,
    query: str,
    *,
    limit: int = 10,
    max_embed: int = 160,
) -> list[dict[str, Any]]:
    """Rank files by embedding cosine similarity to ``query``."""
    q = (query or "").strip()
    if not q or not index.workspace or not index.files:
        return []
    cfg = _config()
    if not cfg.get("enabled", True):
        return []
    conn = store.connect(Path(index.workspace)) if store.db_path(Path(index.workspace)).is_file() else None
    docs = _build_documents(index, conn)
    if not docs:
        if conn is not None:
            conn.close()
        return []
    # Probe the query first: the returned backend id (remote endpoint hash +
    # model, or local:hash) keys the cache so changing endpoint/model/key
    # recomputes instead of mixing incompatible vectors.
    q_vecs, embedder = embed_texts([q], cfg=cfg)
    q_vec = q_vecs[0] if q_vecs else []
    vectors: dict[str, list[float]] = {}
    missing: list[tuple[str, str, str]] = []
    try:
        def _load_cache(model_key: str) -> dict[str, tuple[str, bytes]]:
            out: dict[str, tuple[str, bytes]] = {}
            if conn is None:
                return out
            try:
                for row in conn.execute(
                    "SELECT path, doc_hash, vector FROM embeddings WHERE model=?",
                    (model_key,),
                ).fetchall():
                    out[str(row["path"])] = (str(row["doc_hash"]), bytes(row["vector"]))
            except Exception:
                return {}
            return out

        cached = _load_cache(embedder)
        for path, doc in docs:
            dh = _doc_hash(doc)
            hit = cached.get(path)
            if hit and hit[0] == dh:
                vectors[path] = _unpack(hit[1])
            else:
                missing.append((path, doc, dh))
        if missing:
            # Bound per-call work so a first search on a huge repo stays responsive.
            batch = missing[: max(1, int(max_embed))]
            embed_inputs = [doc for _path, doc, _dh in batch]
            embedded, doc_backend = embed_texts(embed_inputs, cfg=cfg)
            if doc_backend != embedder or (
                embedded and len(embedded[0]) != len(q_vec)
            ):
                # Remote endpoint went down/changed between calls: keep query
                # and docs in the same local vector space.
                embedder = "local:hash"
                embedded = [local_embedding(doc) for doc in embed_inputs]
                q_vec = local_embedding(q)
                cached = _load_cache(embedder)
                vectors = {}
                for path, doc in docs:
                    dh = _doc_hash(doc)
                    hit = cached.get(path)
                    if hit and hit[0] == dh:
                        vectors[path] = _unpack(hit[1])
            now = time.time()
            for (path, _doc, dh), vec in zip(batch, embedded):
                vectors[path] = vec
                if conn is not None:
                    try:
                        conn.execute(
                            "INSERT OR REPLACE INTO embeddings(path, model, doc_hash, dims, vector, updated_at) "
                            "VALUES(?,?,?,?,?,?)",
                            (path, embedder, dh, len(vec), _pack(vec), now),
                        )
                    except Exception:
                        pass
            if conn is not None:
                try:
                    conn.commit()
                except Exception:
                    pass
            # Drop stale rows for files that no longer exist.
            live_paths = {p for p, _d in docs}
            if conn is not None and cached:
                stale = [p for p in cached if p not in live_paths]
                if stale:
                    try:
                        conn.executemany(
                            "DELETE FROM embeddings WHERE model=? AND path=?",
                            [(embedder, p) for p in stale],
                        )
                        conn.commit()
                    except Exception:
                        pass
        scored: list[tuple[float, str]] = []
        for path, vec in vectors.items():
            score = _cosine(q_vec, vec)
            if score > 0:
                scored.append((score, path))
        scored.sort(key=lambda item: (-item[0], item[1]))
        out: list[dict[str, Any]] = []
        for score, path in scored[: max(1, int(limit))]:
            out.append(
                {
                    "path": path,
                    "semantic_score": round(float(score), 4),
                    "embedding_backend": embedder,
                }
            )
        return out
    finally:
        if conn is not None:
            conn.close()
