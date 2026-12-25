"""Codebase index / similarity / impact / coherence checklist."""

from __future__ import annotations

import json

from ..tool_registry import Tool, ToolRegistry
from .context import ToolContext


def register_codebase_tools(reg: ToolRegistry, ctx: ToolContext) -> None:
    live_ws = ctx.live_ws
    align_state = ctx.align_state

    def codebase_overview(refresh: bool = False) -> str:
        from ...services import codebase_memory as cbm

        index = cbm.get_or_build_index(live_ws(), force=bool(refresh))
        ov = cbm.overview(index)
        return json.dumps(ov, ensure_ascii=False, indent=2)

    def codebase_find_similar(
        query: str = "",
        limit: int = 12,
        description: str = "",
    ) -> str:
        from ...services import codebase_memory as cbm

        q = (query or description or "").strip()
        if not q:
            return "ERROR: empty query"
        index = cbm.get_or_build_index(live_ws())
        hits = cbm.find_similar(index, q, limit=max(1, min(int(limit), 30)))
        align_state["aligned"] = True
        align_state["queries"].append(q)
        payload = {
            "query": q,
            "aligned": True,
            "index_partial": bool(index.dirty),
            "match_count": len(hits),
            "matches": hits,
            "guidance": (
                "If matches exist, prefer extending/reusing them over creating a parallel file. "
                "If match_count is 0, you may write_file with force_create=true."
            ),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def codebase_impact(
        symbol_or_path: str,
        limit: int = 40,
        path: str = "",
        container: str = "",
    ) -> str:
        from ...services import codebase_memory as cbm

        needle = (symbol_or_path or "").strip()
        if not needle:
            return "ERROR: empty symbol_or_path"
        index = cbm.get_or_build_index(live_ws())
        refs = cbm.find_references(
            live_ws(),
            index,
            needle,
            limit=max(1, min(int(limit), 80)),
            path_hint=path,
            container=container,
        )
        definitions = [h for h in refs if h.get("kind") == "definition"]
        references = [h for h in refs if h.get("kind") != "definition"]
        resolved = next(
            (str(h.get("symbol") or "") for h in refs if h.get("symbol")),
            needle,
        )
        callers = cbm.find_callers(index, resolved, limit=max(1, min(int(limit), 60)))
        callees = cbm.find_callees(
            index,
            resolved,
            limit=max(1, min(int(limit), 60)),
            path_hint=path,
        )
        import_target = resolved
        is_path = (
            "/" in resolved
            or chr(92) in resolved
            or resolved.endswith(tuple(cbm.CODE_SUFFIXES))
        )
        if not is_path:
            defs = cbm.find_symbols(index, resolved, limit=3)
            if defs:
                import_target = str(defs[0].get("path") or resolved)
        imports = cbm.file_imports(index, import_target, limit=40)
        importers = cbm.find_importers(index, import_target, limit=40)
        payload = {
            "target": needle,
            "resolved_symbol": resolved,
            "scope": (
                {"path": path, "container": container}
                if (path or container)
                else None
            ),
            "engine": str(
                next((h.get("engine") for h in refs if h.get("engine")), "index")
            ),
            "index_partial": bool(index.dirty),
            "reference_files": len({h.get("path") for h in refs if h.get("path")}),
            "definition_count": len(definitions),
            "reference_count": len(references),
            "definitions": definitions[:10],
            "references": references,
            "callers": callers,
            "callees": callees,
            "imports": imports,
            "importers": importers,
            "hits": refs,
            "guidance": (
                "Definitions name the canonical symbol. References are the blast "
                "radius; update every definition and check callers before editing "
                "shared code. engine=lsp means same-named symbols in other scopes "
                "were excluded; engine=index is a lexical fallback."
            ),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def codebase_diagnostics(path: str, timeout: int = 5) -> str:
        from ...core.pathutil import resolve_existing_tool_path
        from ...workspace.codebase import lsp
        from ...workspace.syntax_check import check_text

        try:
            target = resolve_existing_tool_path(path or ".", live_ws())
        except OSError as exc:
            return f"ERROR: {exc}"
        if not target.is_file():
            return "ERROR: pass a file path, not a directory"
        ws = live_ws().resolve()
        try:
            rel = target.resolve().relative_to(ws).as_posix()
        except ValueError:
            rel = target.name
        syntax_errors: list[dict] = []
        try:
            syntax_errors = check_text(
                rel, target.read_text(encoding="utf-8", errors="ignore")
            )
        except OSError:
            syntax_errors = []
        result = lsp.diagnostics_for_path(
            ws, target, timeout=max(1.0, min(float(timeout), 20.0))
        )
        if syntax_errors:
            existing = result.get("diagnostics") if result.get("ok") else []
            if not isinstance(existing, list):
                existing = []
            result["diagnostics"] = syntax_errors + [
                d for d in existing if d not in syntax_errors
            ]
            result["ok"] = True
            result["syntax_source"] = "ast/tree-sitter"
        result["syntax_errors"] = syntax_errors
        return json.dumps(result, ensure_ascii=False, indent=2)

    def codebase_rename(
        symbol: str,
        new_name: str,
        path: str = "",
        container: str = "",
    ) -> str:
        from ...workspace.codebase import lsp

        plan = lsp.preview_rename(
            live_ws(),
            symbol,
            new_name,
            path_hint=path,
            container=container,
        )
        return json.dumps(lsp.public_plan(plan), ensure_ascii=False, indent=2)

    def codebase_apply_rename(
        symbol: str,
        new_name: str,
        path: str = "",
        container: str = "",
    ) -> str:
        from ...workspace.codebase import lsp

        result = lsp.apply_rename(
            live_ws(),
            symbol,
            new_name,
            path_hint=path,
            container=container,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

    def codebase_search(query: str = "", limit: int = 10) -> str:
        from ...services import codebase_memory as cbm

        q = (query or "").strip()
        if not q:
            return "ERROR: empty query"
        index = cbm.get_or_build_index(live_ws())
        hits = cbm.search_code(index, q, limit=max(1, min(int(limit), 20)))
        align_state["aligned"] = True
        align_state["queries"].append(q)
        payload = {
            "query": q,
            "index_partial": bool(index.dirty),
            "match_count": len(hits),
            "matches": hits,
            "guidance": (
                "Use matches[].definitions for exact symbol locations and "
                "snippets for a short body preview; then read_file(path, symbol=...) "
                "for full context instead of reading whole files."
            ),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def codebase_outline(path: str = ".", limit: int = 120) -> str:
        from ...core.pathutil import resolve_existing_tool_path
        from ...services import codebase_memory as cbm

        try:
            target = resolve_existing_tool_path(path or ".", live_ws())
        except OSError as exc:
            return f"ERROR: {exc}"
        ws = live_ws().resolve()
        if target.is_file():
            rel = target.resolve().relative_to(ws).as_posix()
            out = cbm.file_outline(ws, rel)
            if out.get("error"):
                return f"ERROR: {out['error']}"
            out["symbols"] = (out.get("symbols") or [])[: max(1, int(limit))]
            return json.dumps(out, ensure_ascii=False, indent=2)
        # Directory: bounded file list with top symbols from the index.
        index = cbm.get_or_build_index(ws)
        try:
            prefix = target.resolve().relative_to(ws).as_posix()
        except ValueError:
            prefix = ""
        if prefix == ".":
            prefix = ""
        rows = []
        for fe in index.files:
            if prefix and not (fe.path == prefix or fe.path.startswith(prefix + "/")):
                continue
            rows.append(
                {
                    "path": fe.path,
                    "symbols": fe.symbols[:12],
                }
            )
            if len(rows) >= max(1, min(int(limit), 200)):
                break
        return json.dumps(
            {
                "path": prefix or ".",
                "file_count": len(rows),
                "files": rows,
                "guidance": "Pass a file path to codebase_outline for an AST symbol outline.",
            },
            ensure_ascii=False,
            indent=2,
        )

    def coherence_checklist() -> str:
        from ..coherence import PILE_CHECKLIST

        return (
            PILE_CHECKLIST
            + "\n\nReply against each item with evidence (paths). "
            "If any fail, fix by extending existing assets before you stop."
        )

    reg.register(
        Tool(
            "codebase_overview",
            "Summarize workspace structure from the codebase index (dirs, suffixes, sample symbols). "
            "Use to understand what already exists before designing new work. "
            "Pass refresh=true after large external file changes.",
            {
                "type": "object",
                "properties": {
                    "refresh": {
                        "type": "boolean",
                        "description": "Force rebuild the index from disk.",
                    }
                },
                "required": [],
            },
            codebase_overview,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "codebase_find_similar",
            "Find existing files/symbols similar to an intended capability. "
            "Matches include symbol definitions with line numbers. "
            "REQUIRED before creating a new code file. Prefer reuse/extension when matches exist.",
            {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "What you intend to build or change (capability, name, or path hint).",
                    },
                    "limit": {"type": "integer", "default": 12},
                },
                "required": ["query"],
            },
            codebase_find_similar,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "codebase_impact",
            "Estimate blast radius: exact symbol definitions plus every file line "
            "that references it (identifier matches, not substring hits). "
            "For a file path, lists importers. Call before editing shared modules.",
            {
                "type": "object",
                "properties": {
                    "symbol_or_path": {"type": "string"},
                    "limit": {"type": "integer", "default": 40},
                    "path": {
                        "type": "string",
                        "description": (
                            "Optional definition file; disambiguates a method "
                            "name that exists in several classes."
                        ),
                    },
                    "container": {
                        "type": "string",
                        "description": "Optional enclosing class/module name.",
                    },
                },
                "required": ["symbol_or_path"],
            },
            codebase_impact,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "codebase_diagnostics",
            "Syntax + type/import diagnostics for one file. Always runs a fast "
            "LSP-independent syntax check (Python ast, tree-sitter for JS/TS/Go/Rust, "
            "JSON); adds language-server diagnostics when pyright/basedpyright/pylsp "
            "or typescript-language-server is available. Call after edits.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Workspace file path."},
                    "timeout": {"type": "integer", "default": 5},
                },
                "required": ["path"],
            },
            codebase_diagnostics,
            parallel_safe=False,
            readonly=True,
        )
    )
    reg.register(
        Tool(
            "codebase_rename",
            "Preview a type-aware rename: the language server returns a "
            "WorkspaceEdit, shown as per-file diffs. Does NOT write files. "
            "Use before codebase_apply_rename. Pass path/container when the name "
            "is defined more than once.",
            {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Current symbol name."},
                    "new_name": {"type": "string"},
                    "path": {
                        "type": "string",
                        "description": "Optional definition file to disambiguate.",
                    },
                    "container": {
                        "type": "string",
                        "description": "Optional enclosing class/module name.",
                    },
                },
                "required": ["symbol", "new_name"],
            },
            codebase_rename,
            parallel_safe=False,
            readonly=True,
        )
    )
    reg.register(
        Tool(
            "codebase_apply_rename",
            "Apply a type-aware rename after a successful codebase_rename preview. "
            "Writes every file in the language server's WorkspaceEdit through the "
            "workspace undo stack. Requires approval.",
            {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "new_name": {"type": "string"},
                    "path": {"type": "string"},
                    "container": {"type": "string"},
                },
                "required": ["symbol", "new_name"],
            },
            codebase_apply_rename,
            parallel_safe=False,
            requires_approval=True,
        )
    )
    reg.register(
        Tool(
            "codebase_search",
            "AST-aware codebase search: ranks files/symbols/chunks for a query "
            "and returns exact definition locations plus short code snippets. "
            "Use this first to locate relevant code; prefer it over broad search_text. "
            "Then use read_file(path, symbol=...) for the full symbol.",
            {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Capability, symbol name, behavior, or path hint.",
                    },
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["query"],
            },
            codebase_search,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "codebase_outline",
            "AST outline for a file (symbols, kinds, line ranges, signatures) "
            "or a compact file+symbol listing for a directory. Use before reading "
            "a large file to pick only the symbols you need.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "default": "."},
                    "limit": {"type": "integer", "default": 120},
                },
                "required": [],
            },
            codebase_outline,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "coherence_checklist",
            "Return the Anti-Piling checklist (overlay / hardcode / control-flow / blast). "
            "Call near the end of LARGE structural work; answer each item with file evidence.",
            {"type": "object", "properties": {}, "required": []},
            coherence_checklist,
            parallel_safe=True,
        )
    )
