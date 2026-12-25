"""Fast, LSP-independent syntax checks for edited source files."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from .codebase.model import CODE_SUFFIXES
from .codebase.parser import parse_source, syntax_error_info

_PY_SUFFIXES = {".py", ".pyi"}
_TS_SUFFIXES = CODE_SUFFIXES - _PY_SUFFIXES


def check_text(rel_path: str, text: str) -> list[dict[str, Any]]:
    """Return syntax errors for one file (empty list = clean or unsupported)."""
    rel = str(rel_path or "").replace("\\", "/")
    suffix = Path(rel).suffix.lower()
    if suffix in _PY_SUFFIXES:
        try:
            ast.parse(text, filename=rel)
        except SyntaxError as exc:
            return [
                {
                    "path": rel,
                    "line": int(exc.lineno or 1),
                    "col": int(exc.offset or 1),
                    "severity": "error",
                    "message": f"Python syntax error: {exc.msg}",
                    "source": "syntax",
                }
            ]
        except ValueError as exc:
            return [
                {
                    "path": rel,
                    "line": 1,
                    "col": 1,
                    "severity": "error",
                    "message": f"Python syntax error: {exc}",
                    "source": "syntax",
                }
            ]
        return []
    if suffix == ".json":
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return [
                {
                    "path": rel,
                    "line": int(exc.lineno or 1),
                    "col": int(exc.colno or 1),
                    "severity": "error",
                    "message": f"JSON syntax error: {exc.msg}",
                    "source": "syntax",
                }
            ]
        return []
    if suffix in _TS_SUFFIXES:
        # Only report when tree-sitter is actually available; regex fallback
        # cannot prove syntax validity and must not produce false errors.
        parsed = parse_source(rel, text)
        if parsed.backend != "tree-sitter":
            return []
        if not parsed.parse_error:
            return []
        info = syntax_error_info(rel, text)
        line, col, msg = info if info else (1, 1, "syntax error")
        return [
            {
                "path": rel,
                "line": line,
                "col": col,
                "severity": "error",
                "message": msg,
                "source": "syntax",
            }
        ]
    return []


def check_paths(
    workspace: Path | str,
    raw_paths: list[Any],
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    ws = Path(workspace).resolve()
    errors: list[dict[str, Any]] = []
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
        if rel in seen or not p.is_file():
            continue
        seen.add(rel)
        suffix = p.suffix.lower()
        if suffix not in CODE_SUFFIXES and suffix != ".json":
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        errors.extend(check_text(rel, text))
        if len(seen) >= limit:
            break
    return errors
