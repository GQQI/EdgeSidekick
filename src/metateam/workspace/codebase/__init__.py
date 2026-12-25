"""Codebase symbol index: SQLite storage + optional tree-sitter parsing."""

from .build import (
    build_index,
    drop_index,
    get_or_build_index,
    invalidate_index,
    load_index,
    peek_index,
    save_index,
    schedule_index_build,
    sync_index,
    walk_source_paths,
)
from .model import (
    CODE_SUFFIXES,
    INDEX_VERSION,
    LANG_BY_SUFFIX,
    SKIP_DIRS,
    CodebaseIndex,
    FileEntry,
    SymbolDef,
    SymbolHit,
)
from .overview import format_overview_block, overview
from .parser import backend_name, parse_source, treesitter_available
from .search import (
    file_imports,
    file_outline,
    find_callees,
    find_callers,
    find_importers,
    find_references,
    find_similar,
    find_symbols,
    resolve_import_targets,
    search_code,
    tokens,
)
from .store import db_path, json_path

# Kept as the old public name; it now points at the SQLite database.
index_path = db_path

__all__ = [
    "CODE_SUFFIXES",
    "INDEX_VERSION",
    "LANG_BY_SUFFIX",
    "SKIP_DIRS",
    "CodebaseIndex",
    "FileEntry",
    "SymbolDef",
    "SymbolHit",
    "backend_name",
    "build_index",
    "db_path",
    "drop_index",
    "file_imports",
    "file_outline",
    "find_callees",
    "find_callers",
    "find_importers",
    "find_references",
    "find_similar",
    "find_symbols",
    "search_code",
    "format_overview_block",
    "get_or_build_index",
    "index_path",
    "invalidate_index",
    "json_path",
    "load_index",
    "overview",
    "parse_source",
    "resolve_import_targets",
    "peek_index",
    "save_index",
    "schedule_index_build",
    "sync_index",
    "tokens",
    "treesitter_available",
    "walk_source_paths",
]
