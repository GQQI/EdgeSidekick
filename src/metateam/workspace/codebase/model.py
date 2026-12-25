"""Shared types and constants for the codebase symbol index."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Directories that never contain first-party source worth indexing.
SKIP_DIRS = {
    ".git",
    ".svn",
    ".hg",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "bower_components",
    "jspm_packages",
    "site-packages",
    "dist-packages",
    "__pypackages__",
    ".eggs",
    ".yarn",
    ".pnpm-store",
    ".parcel-cache",
    ".webpack",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
    "coverage",
    ".next",
    ".nuxt",
    ".svelte-kit",
    ".turbo",
    ".angular",
    ".dart_tool",
    ".gradle",
    ".idea",
    ".vscode",
    ".terraform",
    ".serverless",
    ".nx",
    ".output",
    ".vercel",
    ".netlify",
    ".expo",
    "target",
    "Pods",
    "DerivedData",
    "vendor",
    ".sidekick",
    "sessions",
    ".cache",
}

# Suffixes the indexer opens. Symbols/refs are exact only for languages with a
# tree-sitter grammar; the rest still get path + regex-symbol coverage.
CODE_SUFFIXES = {
    ".py",
    ".pyi",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".kts",
    ".cs",
    ".rb",
    ".php",
    ".swift",
    ".vue",
    ".svelte",
    ".css",
    ".scss",
    ".less",
    ".html",
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".sql",
}

# Only these get an AST parser today. Others fall back to regex symbols so a
# mixed repo still gets path matching and approximate references.
LANG_BY_SUFFIX = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".rs": "rust",
}

_INDEX_VERSION = 4
_MAX_FILE_BYTES = 400_000
_DEFAULT_MAX_FILES = 20_000


def max_files_default() -> int:
    raw = os.environ.get("SIDEKICK_INDEX_MAX_FILES", "").strip()
    if not raw:
        return _DEFAULT_MAX_FILES
    try:
        return max(100, min(int(raw), 200_000))
    except ValueError:
        return _DEFAULT_MAX_FILES


INDEX_VERSION = _INDEX_VERSION
MAX_FILE_BYTES = _MAX_FILE_BYTES


@dataclass
class SymbolHit:
    name: str
    path: str
    line: int


@dataclass
class SymbolDef:
    name: str
    path: str
    line: int
    kind: str = ""
    signature: str = ""
    end_line: int = 0


@dataclass
class FileEntry:
    path: str
    suffix: str
    size: int = 0
    mtime: float = 0.0
    symbols: list[str] = field(default_factory=list)
    lang: str = ""
    content_hash: str = ""
    identifier_count: int = 0


@dataclass
class CodebaseIndex:
    """A lightweight snapshot of the SQLite index.

    ``files`` stays a list of FileEntry for backwards compatibility with
    callers that only need paths/symbols. The authoritative graph lives in the
    SQLite database referenced by ``db_path``.
    """

    version: int = _INDEX_VERSION
    workspace: str = ""
    built_at: float = 0.0
    files: list[FileEntry] = field(default_factory=list)
    db_path: str = ""
    backend: str = "regex"
    symbol_count: int = 0
    reference_count: int = 0
    total_files: int = 0
    dirty: bool = False

    def file_count(self) -> int:
        return self.total_files or len(self.files)


def rel_posix(path: Path, workspace: Path) -> str:
    return path.relative_to(workspace).as_posix()
