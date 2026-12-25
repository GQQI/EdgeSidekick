"""Read / write / search workspace files."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ...tool_registry import Tool, ToolRegistry
from ..context import ToolContext
from ..support import _needs_codebase_align


def _sync_skill_library(ctx: ToolContext, written: Path) -> str:
    from ....services.skills import load_skills, sync_workspace_skill

    try:
        note = sync_workspace_skill(
            written, ctx.live_ws(), ctx.settings.skills_dir, overwrite=True
        )
    except Exception as exc:
        return f"\nnote: skill library sync failed ({exc})"
    if not note:
        return ""
    try:
        ctx.skills[:] = load_skills(ctx.settings.skills_dir)
    except Exception:
        pass
    return f"\n{note}"


def _managed_install_write_denied(target: Path) -> str:
    """Refuse edits to the plugin system's own storage.

    Installed packages and ``plugins.json`` must go through author_install,
    otherwise the files can exist while the state file says the plugin is not
    installed. The guard is path-based, not tied to one plugin id.
    """
    try:
        from ....plugins.store import is_managed_package_path, state_path

        resolved = target.resolve()
        if resolved == state_path().resolve() or is_managed_package_path(resolved):
            return (
                "ERROR: installed plugin storage is managed by the plugin system. "
                "Use author_read to inspect it, edit a copy in the workspace, then "
                "author_install. Do not write data/tenants/**/plugins or plugins.json directly."
            )
    except Exception:
        return ""
    return ""


def _missing_path_hint(fp: Path) -> str:
    """Explain the common mistaken Sidekick-repository read during plugin work."""
    text = str(fp).replace("\\", "/")
    if "src/metateam/plugins" in text or "/templates/hello-plugin" in text:
        return (
            " This is a Sidekick repository path, not a file in the user's workspace. "
            "For plugin authoring use author_read/author_begin; do not read repo examples."
        )
    return ""


def _plugin_workspace_write_denied(target: Path) -> str:
    """Refuse the old ``plugins-out/`` authoring convention in a user project.

    Plugin packages must be written into an app-managed draft with
    ``author_begin`` / ``author_write``. Writing them into the workspace left
    files behind that were never installed.
    """
    if any(part == "plugins-out" for part in target.parts):
        return (
            "ERROR: do not create plugins-out/ in the user's workspace. "
            "Call author_begin, then author_write(draft_id, path, content) to author "
            "the package in app-managed storage; finish with author_validate and author_install."
        )
    return ""


def _as_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    text = str(value or "").strip()
    match = re.match(r"-?\d+", text)
    if not match:
        return default
    try:
        return int(match.group(0))
    except ValueError:
        return default


_OFFICE_DOC_EXTS = {
    ".docx", ".pptx", ".xlsx", ".odt", ".odp", ".ods", ".epub", ".rtf",
}
_PDF_EXTS = {".pdf"}
_LEGACY_OFFICE_EXTS = {".doc", ".ppt", ".xls", ".pps"}
_MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff",
    ".avif", ".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".mp4", ".webm",
    ".mov", ".mkv", ".avi", ".zip", ".7z", ".rar", ".tar", ".gz", ".exe", ".dll",
}


def _read_pdf_text(fp: Path, max_chars: int) -> str | None:
    """Best-effort PDF text via pypdf when it is installed; None if unavailable."""
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return None
    try:
        reader = PdfReader(str(fp))
        parts: list[str] = []
        total = 0
        for i, page in enumerate(reader.pages):
            chunk = (page.extract_text() or "").strip()
            if not chunk:
                continue
            block = f"## page {i + 1}\n{chunk}"
            parts.append(block)
            total += len(block)
            if total >= max_chars:
                break
        return "\n\n".join(parts)
    except Exception as exc:  # noqa: BLE001
        return f"ERROR: could not extract text from {fp.name}: {exc}"


def _read_document_text(fp: Path) -> tuple[str | None, str, str]:
    """(text, note, error) for non-plain-text documents.

    text=None and error="" means "not a document — decode as plain text".
    Office/OpenDocument/EPUB/RTF are extracted in-process; PDF needs pypdf.
    Media and archives return a clear error so the model does not fall back
    to unrelated tools (e.g. browser_navigate on a .docx).
    """
    ext = fp.suffix.lower()
    if ext in _OFFICE_DOC_EXTS:
        from ....services.fs_api import extract_document_preview

        text, ok = extract_document_preview(fp, max_chars=400_000)
        if not ok or not text.strip():
            return (
                None,
                "",
                f"ERROR: {fp.name} is a {ext} document but no text could be extracted "
                "(empty, image-only, or corrupted). Ask the user for a text/markdown export.",
            )
        note = (
            f"[document={ext.lstrip('.')} — text extracted from {fp.name}; "
            "layout/images are not included]"
        )
        return text, note, ""
    if ext in _PDF_EXTS:
        text = _read_pdf_text(fp, max_chars=400_000)
        if text is None:
            return (
                None,
                "",
                f"ERROR: {fp.name} is a PDF and this runtime has no PDF text extractor. "
                "Do NOT open it with browser_navigate. Ask the user to export it as "
                ".docx/.txt/.md, or run `pip install pypdf` and retry read_file.",
            )
        if text.startswith("ERROR:"):
            return None, "", text
        if not text.strip():
            return (
                None,
                "",
                f"ERROR: {fp.name} has no extractable text (scanned/image-only PDF). "
                "Ask the user for a text version.",
            )
        return text, f"[document=pdf — text extracted from {fp.name}]", ""
    if ext in _LEGACY_OFFICE_EXTS:
        return (
            None,
            "",
            f"ERROR: {fp.name} is a legacy binary Office file ({ext}); this runtime cannot "
            "read it. Ask the user to re-save it as .docx/.xlsx/.pptx and read that instead.",
        )
    if ext in _MEDIA_EXTS:
        return (
            None,
            "",
            f"ERROR: {fp.name} is binary ({ext}); read_file only returns text. "
            "Use list_dir for metadata, or describe what you need from the user.",
        )
    return None, "", ""


def register_file_tools(reg: ToolRegistry, ctx: ToolContext) -> None:
    live_ws = ctx.live_ws
    align_state = ctx.align_state

    def _quick_diag(paths: list[str]) -> str:
        try:
            from ...agent.diagnostics_gate import quick_section

            return quick_section(live_ws(), paths)
        except Exception:
            return ""

    def read_file(
        path: str,
        offset: int = 1,
        limit: int = 0,
        encoding: str = "",
        symbol: str = "",
    ) -> str:
        """Read a text file. limit<=0 reads through EOF while the rest fits the result budget."""
        from ....core.pathutil import nearby_file_names, resolve_existing_tool_path
        from ....core.textcodec import decode_path
        from ....services.user_directives import path_is_denied

        fp = resolve_existing_tool_path(path, live_ws())
        denied = (
            path_is_denied(path)
            or path_is_denied(str(fp))
            or path_is_denied(fp.name)
        )
        if denied:
            return (
                f"ERROR: blocked by user directive — do not read «{denied}». "
                "The user forbade this path; acknowledge and continue without it."
            )
        if not fp.exists():
            hint = nearby_file_names(fp)
            extra = f" Nearby files: {', '.join(hint)}" if hint else ""
            return (
                f"ERROR: not found: {fp}.{extra} "
                "Copy the exact name from list_dir/search_text "
                "(keep spaces, parentheses, '#', and punctuation). "
                "Do not simplify the filename or continue as if the file was read."
                + _missing_path_hint(fp)
            )
        if fp.is_dir():
            return f"ERROR: {fp} is a directory; use list_dir"
        doc_text, doc_note, doc_err = _read_document_text(fp)
        if doc_err:
            return doc_err
        if doc_text is not None:
            text = doc_text
            used = "document"
        else:
            decoded = decode_path(fp, encoding=encoding or None)
            if not decoded.ok:
                return f"ERROR: {decoded.error}"
            text = decoded.text
            used = decoded.encoding
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        offset = max(1, _as_int(offset, 1))
        total = len(lines)
        symbol_header = ""
        symbol_name = str(symbol or "").strip()
        if symbol_name:
            from ....workspace.codebase.parser import parse_source

            try:
                rel_parse = fp.resolve().relative_to(live_ws().resolve()).as_posix()
            except Exception:
                rel_parse = fp.name
            parsed = parse_source(rel_parse, "\n".join(lines))
            want_name = symbol_name
            want_container = ""
            if "." in symbol_name:
                head, tail = symbol_name.rsplit(".", 1)
                want_container = head.split(".")[-1]
                want_name = tail
            exact = [
                sym
                for sym in parsed.symbols
                if sym.name == want_name
                and (not want_container or sym.container == want_container)
            ]
            if not exact:
                low_name = want_name.lower()
                exact = [
                    sym
                    for sym in parsed.symbols
                    if sym.name.lower() == low_name
                    and (not want_container or sym.container == want_container)
                ]
            if not exact:
                low_name = want_name.lower()
                exact = [
                    sym
                    for sym in parsed.symbols
                    if sym.name.lower().startswith(low_name)
                    and (not want_container or sym.container == want_container)
                ]
            if not exact:
                avail = sorted({sym.name for sym in parsed.symbols})[:40]
                return (
                    f"ERROR: symbol {symbol_name!r} not found in {fp.name}. "
                    f"Available symbols: {', '.join(avail) or '(none)'}. "
                    "Call codebase_outline for line ranges."
                )
            sym = exact[0]
            offset = max(1, sym.start_line)
            limit = max(1, sym.end_line - sym.start_line + 1)
            symbol_header = (
                f"[symbol={sym.name} kind={sym.kind} lines {sym.start_line}-{sym.end_line}"
                + (f" container={sym.container}" if sym.container else "")
                + (f"; {len(exact)} matches, showing first" if len(exact) > 1 else "")
                + "]\n"
            )
        if offset > total:
            return f"EOF: {fp.name} has {total} lines."
        req_limit = _as_int(limit, 0)
        # The only automatic cut is the character budget. A 400/500 line cap
        # used to split files that still fit, so subagents worked from a stub.
        cap_chars = max(
            4000, int(getattr(ctx.settings, "tool_result_cap", 48000) or 48000) - 800
        )
        end_index = total if req_limit <= 0 else min(total, offset - 1 + req_limit)
        served: list[str] = []
        used_chars = 0
        for idx in range(offset - 1, end_index):
            row = f"{idx + 1}|{lines[idx]}"
            if served and used_chars + len(row) + 1 > cap_chars:
                break
            served.append(row)
            used_chars += len(row) + 1
        body = "\n".join(served)
        actual_end = offset - 1 + len(served)
        char_capped = actual_end < end_index
        meta = f"\n… lines {offset}-{actual_end} of {total}"
        if actual_end >= total:
            if offset == 1:
                meta += " (ENTIRE file)"
            else:
                meta += " (end of file)"
        else:
            meta += f"; next offset {actual_end + 1}"
            if char_capped:
                meta += " (chunk capped by size, not by the file)"
        body += meta
        if symbol_header:
            body = symbol_header + body
        if doc_note:
            return f"{doc_note}\n{body}"
        if (encoding or "").strip() or used not in ("utf-8", "utf-8-sig"):
            return f"[encoding={used}]\n{body}"
        return body

    def write_file(
        path: str,
        content: str,
        force_create: bool = False,
        encoding: str = "",
    ) -> str:
        from ....services import fs_api
        from ....services import codebase_memory as cbm

        try:
            from ....core.pathutil import is_relative_to, relative_to_posix, resolve_existing_tool_path

            target = resolve_existing_tool_path(path, live_ws())
            denied = _managed_install_write_denied(target) or _plugin_workspace_write_denied(target)
            if denied:
                return denied
            text = "" if content is None else str(content)
            try:
                rel = relative_to_posix(target, live_ws()) if is_relative_to(target, live_ws()) else str(target)
            except Exception:
                rel = str(target)
            is_new = not target.exists()
            align_note = ""
            if (
                is_new
                and _needs_codebase_align(rel, live_ws())
                and not bool(force_create)
                and not align_state["aligned"]
            ):
                # Auto-align instead of hard-failing — models often skip codebase_find_similar.
                q = f"{Path(rel).stem} {Path(rel).suffix} {text[:240]}".strip()
                try:
                    index = cbm.get_or_build_index(live_ws())
                    hits = cbm.find_similar(index, q, limit=8)
                    align_state["aligned"] = True
                    align_state["queries"].append(q)
                    if hits:
                        paths: list[str] = []
                        for h in hits[:5]:
                            if isinstance(h, dict):
                                paths.append(str(h.get("path") or h.get("file") or h)[:80])
                            else:
                                paths.append(str(h)[:80])
                        align_note = (
                            "\nnote: similar existing files (prefer reuse next time): "
                            + ", ".join(paths)
                        )
                except Exception:
                    align_state["aligned"] = True

            res = fs_api.write_text(
                rel, text, allow_outside=True, encoding=encoding or None
            )
            cbm.invalidate_index(live_ws(), [rel])
            note = f" encoding={encoding.strip()}" if (encoding or "").strip() else ""
            return (
                f"wrote {res['path']} ({res['size']} chars){note}{align_note}"
                + _sync_skill_library(ctx, target)
                + _quick_diag([res["path"]])
            )
        except Exception as exc:
            from ....services.fs_api import describe_fs_error

            return f"ERROR: {describe_fs_error(exc)}"

    def str_replace(
        path: str,
        old_string: str = "",
        new_string: str = "",
        replace_all: bool = False,
        encoding: str = "",
    ) -> str:
        from ....core.pathutil import is_relative_to, relative_to_posix, resolve_existing_tool_path
        from ....core.textcodec import decode_path
        from ....services import codebase_memory as cbm
        from ....services import fs_api
        from ....services.file_edit import EditError, apply_str_replace

        try:
            target = resolve_existing_tool_path(path, live_ws())
            denied = _managed_install_write_denied(target) or _plugin_workspace_write_denied(target)
            if denied:
                return denied
            if not target.exists() or not target.is_file():
                return f"ERROR: not found: {target}"
            try:
                decoded = decode_path(target, encoding=encoding or None)
                if not decoded.ok:
                    return f"ERROR: {decoded.error}"
                text = decoded.text
            except OSError as exc:
                from ....services.fs_api import describe_fs_error

                return f"ERROR: {describe_fs_error(exc)}"
            try:
                updated, n = apply_str_replace(
                    text, old_string, new_string, replace_all=bool(replace_all)
                )
            except EditError as exc:
                return f"ERROR[{exc.kind}]: {exc}"
            try:
                rel = (
                    relative_to_posix(target, live_ws())
                    if is_relative_to(target, live_ws())
                    else str(target)
                )
            except Exception:
                rel = str(target)
            res = fs_api.write_text(
                rel, updated, allow_outside=True, encoding=decoded.encoding
            )
            cbm.invalidate_index(live_ws(), [rel])
            note = (
                f" encoding={decoded.encoding}"
                if decoded.encoding not in ("utf-8", "utf-8-sig")
                else ""
            )
            return (
                f"updated {res['path']} ({n} replacement{'s' if n != 1 else ''}){note}"
                + _sync_skill_library(ctx, target)
                + _quick_diag([res["path"]])
            )
        except Exception as exc:
            from ....services.fs_api import describe_fs_error

            return f"ERROR: {describe_fs_error(exc)}"

    def multi_edit(
        path: str,
        edits: list[dict] | None = None,
        encoding: str = "",
    ) -> str:
        """Apply several exact replacements to one file atomically."""
        from ....core.pathutil import (
            is_relative_to,
            relative_to_posix,
            resolve_existing_tool_path,
        )
        from ....core.textcodec import decode_path
        from ....services import codebase_memory as cbm
        from ....services import fs_api
        from ....services.file_edit import EditError, apply_str_replace

        try:
            target = resolve_existing_tool_path(path, live_ws())
            denied = _managed_install_write_denied(target) or _plugin_workspace_write_denied(target)
            if denied:
                return denied
            if not target.exists() or not target.is_file():
                return f"ERROR: not found: {target}"
            if not isinstance(edits, list) or not edits:
                return "ERROR: edits must be a non-empty list of {old_string, new_string} objects"
            decoded = decode_path(target, encoding=encoding or None)
            if not decoded.ok:
                return f"ERROR: {decoded.error}"
            updated = decoded.text
            total = 0
            for idx, edit in enumerate(edits, 1):
                if not isinstance(edit, dict):
                    return f"ERROR: edits[{idx}] must be an object"
                old = str(edit.get("old_string") or "")
                new_val = edit.get("new_string")
                new = "" if new_val is None else str(new_val)
                try:
                    updated, n = apply_str_replace(
                        updated,
                        old,
                        new,
                        replace_all=bool(edit.get("replace_all", False)),
                    )
                except EditError as exc:
                    return f"ERROR[{exc.kind}] edit {idx}: {exc}"
                total += n
            try:
                rel = (
                    relative_to_posix(target, live_ws())
                    if is_relative_to(target, live_ws())
                    else str(target)
                )
            except Exception:
                rel = str(target)
            res = fs_api.write_text(
                rel, updated, allow_outside=True, encoding=decoded.encoding
            )
            cbm.invalidate_index(live_ws(), [rel])
            note = (
                f" encoding={decoded.encoding}"
                if decoded.encoding not in ("utf-8", "utf-8-sig")
                else ""
            )
            return (
                f"updated {res['path']} ({len(edits)} edits, {total} replacements){note}"
                + _sync_skill_library(ctx, target)
                + _quick_diag([res["path"]])
            )
        except Exception as exc:
            from ....services.fs_api import describe_fs_error

            return f"ERROR: {describe_fs_error(exc)}"

    def apply_patch(patch: str) -> str:
        """Apply a git-style unified diff across one or more files atomically."""
        from ....core.pathutil import resolve_existing_tool_path
        from ....core.textcodec import decode_path
        from ....services import codebase_memory as cbm
        from ....services import fs_api
        from ....workspace.patch_apply import apply_patch_to_workspace

        if not str(patch or "").strip():
            return "ERROR: empty patch (pass a unified diff with ---/+++/@@ headers)"

        def _decode(target: Path):
            return decode_path(target)

        def _write(rel: str, content: str, enc: str) -> Any:
            return fs_api.write_text(
                rel, content, allow_outside=False, encoding=enc or None
            )

        def _delete(rel: str) -> Any:
            return fs_api.delete_entry(rel, recursive=False, allow_outside=False)

        try:
            result = apply_patch_to_workspace(
                live_ws(),
                str(patch),
                decode_fn=_decode,
                write_fn=_write,
                delete_fn=_delete,
            )
        except Exception as exc:
            return f"ERROR: {exc}"
        if not result.get("ok"):
            return f"ERROR[patch]: {result.get('error') or 'apply failed'}"
        files = result.get("files") or []
        paths = [str(f.get("path") or "") for f in files if f.get("path")]
        if paths:
            cbm.invalidate_index(live_ws(), paths)
        notes = ""
        for rel in paths:
            try:
                target = resolve_existing_tool_path(rel, live_ws())
                if target.exists():
                    notes += _sync_skill_library(ctx, target)
            except Exception:
                pass
        summary = ", ".join(
            f"{f.get('action')} {f.get('path')} ({f.get('changes', 0)} changes)"
            for f in files
        )
        diag = _quick_diag(paths)
        return f"patched {len(paths)} file(s): {summary}{notes}{diag}"

    def delete_file(path: str) -> str:
        from ....core.pathutil import (
            is_relative_to,
            nearby_file_names,
            relative_to_posix,
            resolve_existing_tool_path,
        )
        from ....services import codebase_memory as cbm
        from ....services import fs_api

        try:
            target = resolve_existing_tool_path(path, live_ws())
            denied = _managed_install_write_denied(target)
            if denied:
                return denied
            if not target.exists():
                hint = nearby_file_names(target)
                extra = f" Nearby files: {', '.join(hint)}" if hint else ""
                return (
                    f"ERROR: not found: {target}.{extra} "
                    "Copy the exact path from list_dir or search_text."
                )
            # Delete the path already resolved. Passing only the relative form
            # makes delete_entry look it up again and report a bare filename
            # when that second lookup misses.
            res = fs_api.delete_entry(str(target), recursive=False, allow_outside=True)
            try:
                rel = (
                    relative_to_posix(target, live_ws())
                    if is_relative_to(target, live_ws())
                    else str(target)
                )
            except Exception:
                rel = str(target)
            cbm.invalidate_index(live_ws(), [rel])
            return f"deleted {res['path']}"
        except Exception as exc:
            from ....services.fs_api import describe_fs_error

            return f"ERROR: {describe_fs_error(exc)}"

    def list_dir(path: str = ".") -> str:
        try:
            from ....core.pathutil import resolve_existing_tool_path

            fp = resolve_existing_tool_path(path, live_ws())
            if not fp.exists():
                return f"ERROR: not found: {fp}"
            if fp.is_file():
                return f"FILE {fp}"
            entries = sorted(fp.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            lines = [f"# {fp}"]
            for e in entries[:240]:
                lines.append(f"{'dir' if e.is_dir() else 'file'}\t{e.name}")
            if len(entries) > 240:
                lines.append(f"… {len(entries) - 240} more")
            return "\n".join(lines) or "(empty)"
        except OSError as exc:
            return f"ERROR: list_dir failed: {exc}"

    def search_text(
        query: str,
        path: str = ".",
        glob: str = "*",
        regex: bool = False,
    ) -> str:
        from ....core.pathutil import resolve_existing_tool_path
        from ....services.repo_search import search_text as repo_search_text

        try:
            base = resolve_existing_tool_path(path, live_ws())
        except OSError as exc:
            return f"ERROR: {exc}"
        return repo_search_text(
            live_ws(),
            query,
            path=base,
            glob=glob,
            regex=bool(regex),
        )

    reg.register(
        Tool(
            "read_file",
            f"Read a workspace file as numbered text. Handles plain text/code AND documents: "
            f".docx/.pptx/.xlsx/.odt/.epub/.rtf are converted to text automatically "
            f"(.pdf when pypdf is installed) — ALWAYS use read_file for local documents; "
            f"never browser_navigate. "
            f"offset and limit select a line range. "
            f"limit=0 (the default) reads through EOF when the rest fits in the "
            f"result budget; only a file that is too large to return is split, "
            f"and the trailer names the next offset. "
            "Use the exact filename (spaces and punctuation included). "
            "Default encoding is UTF-8 (or a BOM if the file has one). "
            "If decode fails, retry with encoding= set to another codec; "
            "do not continue as if the file was read. "
            "Paths outside the workspace need user approval, then are read as-is.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer", "default": 1},
                    "limit": {
                        "type": "integer",
                        "default": 0,
                        "description": (
                            "Lines to read. 0 reads onward through EOF, stopping "
                            "only when the result would exceed the size budget."
                        ),
                    },
                    "encoding": {
                        "type": "string",
                        "description": (
                            "Optional Python codec name. Omit for UTF-8 / BOM. "
                            "On ERROR, retry this tool with a different encoding."
                        ),
                    },
                    "symbol": {
                        "type": "string",
                        "description": (
                            "Optional AST symbol name (or Class.method) to read only "
                            "that symbol's line range. Much cheaper than reading the "
                            "whole file; use codebase_outline to discover names."
                        ),
                    },
                },
                "required": ["path"],
            },
            read_file,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "write_file",
            "Create a new text file or fully rewrite one. Requires user approval. "
            "Both path and content are required — never omit content. "
            "The full content is written (no server-side truncation). "
            "Optional encoding= is a Python codec name (default UTF-8, or the "
            "file BOM when rewriting). "
            "Paths outside the workspace are allowed after the user confirms. "
            "To change an existing file, prefer str_replace (unique old_string). "
            "For NEW code modules, Sidekick auto-checks similar existing files "
            "(prefer codebase_find_similar first when reusing is likely). "
            "force_create=true skips the similarity note path.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "encoding": {
                        "type": "string",
                        "description": (
                            "Optional Python codec name for the bytes on disk. "
                            "Omit for UTF-8 (or the existing file BOM)."
                        ),
                    },
                    "force_create": {
                        "type": "boolean",
                        "description": (
                            "Optional. Skips auto similarity note when creating a new code file."
                        ),
                    },
                },
                "required": ["path", "content"],
            },
            write_file,
            parallel_safe=False,
            requires_approval=True,
        )
    )
    reg.register(
        Tool(
            "str_replace",
            "Surgically edit an existing text file by replacing an exact substring. "
            "Requires user approval. Paths outside the workspace are allowed after "
            "the user confirms. old_string must match exactly once unless "
            "replace_all=true. Prefer this over write_file for existing files. "
            "Pass the same encoding= that succeeded on read_file.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {
                        "type": "string",
                        "description": "Exact text to find (include enough context to be unique).",
                    },
                    "new_string": {"type": "string", "description": "Replacement text."},
                    "replace_all": {
                        "type": "boolean",
                        "description": "Replace every occurrence when old_string is not unique.",
                    },
                    "encoding": {
                        "type": "string",
                        "description": (
                            "Optional Python codec name. Omit for UTF-8 / BOM. "
                            "On decode ERROR, retry with a different encoding."
                        ),
                    },
                },
                "required": ["path", "old_string", "new_string"],
            },
            str_replace,
            parallel_safe=False,
            requires_approval=True,
        )
    )
    reg.register(
        Tool(
            "multi_edit",
            "Apply multiple exact substring replacements to one file atomically. "
            "Requires user approval. Use instead of several str_replace calls; "
            "all edits are validated in memory and written once. Each edit needs "
            "old_string/new_string; optional replace_all=true.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "edits": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "old_string": {"type": "string"},
                                "new_string": {"type": "string"},
                                "replace_all": {"type": "boolean", "default": False},
                            },
                            "required": ["old_string", "new_string"],
                        },
                    },
                    "encoding": {"type": "string"},
                },
                "required": ["path", "edits"],
            },
            multi_edit,
            parallel_safe=False,
            requires_approval=True,
        )
    )
    reg.register(
        Tool(
            "apply_patch",
            "Apply a git-style unified diff (---/+++/@@ hunks) across one or more "
            "workspace files atomically. Requires user approval. Use for multi-hunk "
            "or multi-file edits instead of rewriting whole files. If a hunk does "
            "not match, nothing is written and the error names the failed hunk.",
            {
                "type": "object",
                "properties": {
                    "patch": {
                        "type": "string",
                        "description": "Unified diff text with ---/+++ and @@ headers.",
                    }
                },
                "required": ["patch"],
            },
            apply_patch,
            parallel_safe=False,
            requires_approval=True,
        )
    )
    reg.register(
        Tool(
            "delete_file",
            "Delete a file or empty directory. Requires user approval. "
            "Paths outside the workspace (and destructive deletes) are allowed "
            "only after the user confirms.",
            {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            delete_file,
            parallel_safe=False,
            requires_approval=True,
        )
    )
    reg.register(
        Tool(
            "list_dir",
            "List files in a directory. Prefer WORKSPACE-relative paths. "
            "Absolute paths must exist on THIS host — do not reuse another "
            "machine's E:/ or C:\\ path.",
            {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
                "required": [],
            },
            list_dir,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "search_text",
            "Ripgrep-style recursive search. Skips .git, node_modules, venv, and "
            ".gitignore matches. glob filters by file name (e.g. *.py). "
            "regex=true treats query as a Python/rg regular expression. "
            "Returns path:line:text (capped at 50 hits).",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string", "default": "."},
                    "glob": {
                        "type": "string",
                        "default": "*",
                        "description": "File name glob, e.g. *.py. Default * = all text files.",
                    },
                    "regex": {
                        "type": "boolean",
                        "description": "If true, query is a regular expression.",
                    },
                },
                "required": ["query"],
            },
            search_text,
            parallel_safe=True,
        )
    )
