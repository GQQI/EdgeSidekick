"""Codebase-as-Memory — project structure projection (not prose MEMORY.md).

The implementation lives in ``metateam.workspace.codebase``: a SQLite symbol
graph (definitions, identifier references, imports, chunks) with incremental
resyncs. This module stays as the stable import path used by tools and the
services shim.
"""

from __future__ import annotations

from .codebase import (  # noqa: F401
    CODE_SUFFIXES,
    INDEX_VERSION,
    LANG_BY_SUFFIX,
    SKIP_DIRS,
    CodebaseIndex,
    FileEntry,
    SymbolDef,
    SymbolHit,
    backend_name,
    build_index,
    db_path,
    drop_index,
    file_imports,
    file_outline,
    find_callees,
    find_callers,
    find_importers,
    find_references,
    find_similar,
    resolve_import_targets,
    search_code,
    find_symbols,
    format_overview_block,
    get_or_build_index,
    index_path,
    invalidate_index,
    json_path,
    load_index,
    overview,
    parse_source,
    peek_index,
    save_index,
    schedule_index_build,
    sync_index,
    tokens,
    treesitter_available,
    walk_source_paths,
)
