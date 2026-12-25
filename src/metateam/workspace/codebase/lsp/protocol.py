"""LSP wire primitives: framing, URIs, positions, WorkspaceEdits.

LSP positions are UTF-16 code units. Python strings are code points, so every
boundary conversion lives here instead of being re-derived by callers.
"""

from __future__ import annotations

import difflib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

_HEADER_END = b"\r\n\r\n"
_IDENT_BOUNDARY = r"[\w$]"


class LspProtocolError(RuntimeError):
    pass


class LspEditError(ValueError):
    pass


def encode_message(payload: dict[str, Any]) -> bytes:
    body = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


class MessageReader:
    """Read Content-Length framed JSON messages from a binary stream."""

    def __init__(self, stream) -> None:
        self._stream = stream

    def read(self) -> Optional[dict[str, Any]]:
        headers: dict[str, str] = {}
        while True:
            line = self._stream.readline()
            if not line:
                return None
            if line in (b"\r\n", b"\n"):
                break
            key, _, value = line.decode("ascii", "replace").partition(":")
            headers[key.strip().lower()] = value.strip()
        try:
            length = int(headers.get("content-length") or 0)
        except ValueError as exc:
            raise LspProtocolError(f"bad Content-Length: {headers!r}") from exc
        if length <= 0:
            return None
        body = b""
        while len(body) < length:
            chunk = self._stream.read(length - len(body))
            if not chunk:
                return None
            body += chunk
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LspProtocolError("malformed LSP JSON body") from exc


def path_to_uri(path: Path | str) -> str:
    return Path(path).resolve().as_uri()


def uri_to_path(uri: str) -> Optional[Path]:
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    raw = unquote(parsed.path)
    if os.name == "nt":
        if raw.startswith("/") and len(raw) > 2 and raw[2] == ":":
            raw = raw[1:]
        raw = raw.replace("/", "\\")
    try:
        return Path(url2pathname(raw)).resolve()
    except (OSError, ValueError):
        return None


def utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def index_from_utf16(line: str, character: int) -> int:
    """Clamp an LSP character offset to a Python string index."""
    if character <= 0:
        return 0
    used = 0
    for index, ch in enumerate(line):
        width = 2 if ord(ch) > 0xFFFF else 1
        if used + width > character:
            return index
        used += width
        if used == character:
            return index + 1
    return len(line)


def line_starts(text: str) -> list[int]:
    starts = [0]
    for index, ch in enumerate(text):
        if ch == "\n":
            starts.append(index + 1)
    return starts


def _line_text(text: str, starts: list[int], line: int) -> str:
    if line < 0 or line >= len(starts):
        return ""
    start = starts[line]
    end = starts[line + 1] if line + 1 < len(starts) else len(text)
    return text[start:end].rstrip("\r\n")


def position_to_offset(
    text: str, line: int, character: int, *, starts: Optional[list[int]] = None
) -> int:
    starts = starts or line_starts(text)
    if line < 0:
        return 0
    if line >= len(starts):
        return len(text)
    content = _line_text(text, starts, line)
    return starts[line] + index_from_utf16(content, character)


def offset_to_position(
    text: str, offset: int, *, starts: Optional[list[int]] = None
) -> dict[str, int]:
    starts = starts or line_starts(text)
    offset = max(0, min(offset, len(text)))
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    line = lo
    prefix = text[starts[line] : offset]
    return {"line": line, "character": utf16_length(prefix)}


def find_identifier_position(
    line_text: str, name: str
) -> Optional[int]:
    """UTF-16 column of ``name`` on one line, or None."""
    if not name:
        return None
    pattern = rf"(?<!{_IDENT_BOUNDARY}){re.escape(name)}(?!{_IDENT_BOUNDARY})"
    match = re.search(pattern, line_text)
    if not match:
        return None
    return utf16_length(line_text[: match.start()])


def symbol_position_at_line(
    text: str, line_1based: int, name: str
) -> Optional[dict[str, int]]:
    lines = text.splitlines()
    if not lines:
        return None
    idx = max(0, min(line_1based - 1, len(lines) - 1))
    for candidate in (idx, idx - 1, idx + 1, idx - 2, idx + 2):
        if candidate < 0 or candidate >= len(lines):
            continue
        col = find_identifier_position(lines[candidate], name)
        if col is not None:
            return {"line": candidate, "character": col}
    return None


def normalize_workspace_edit(
    edit: Any, workspace: Path
) -> dict[str, list[dict[str, Any]]]:
    """Return {workspace-relative path: [LSP TextEdit, ...]}.

    Resource operations (create/rename/delete file) are rejected: symbol
    rename must never silently move files on disk.
    """
    ws = workspace.resolve()
    out: dict[str, list[dict[str, Any]]] = {}

    def add_uri(uri: str, edits: Iterable[dict[str, Any]]) -> None:
        path = uri_to_path(uri)
        if path is None:
            raise LspEditError(f"unsupported URI in WorkspaceEdit: {uri}")
        try:
            rel = path.relative_to(ws).as_posix()
        except ValueError as exc:
            raise LspEditError(
                f"language server tried to edit outside the workspace: {path}"
            ) from exc
        out.setdefault(rel, []).extend(list(edits))

    if not isinstance(edit, dict):
        raise LspEditError("missing WorkspaceEdit")

    changes = edit.get("changes")
    if isinstance(changes, dict):
        for uri, edits in changes.items():
            if isinstance(edits, list):
                add_uri(str(uri), edits)

    for change in edit.get("documentChanges") or []:
        if not isinstance(change, dict):
            continue
        if "textDocument" in change and "edits" in change:
            td = change.get("textDocument") or {}
            add_uri(str(td.get("uri") or ""), change.get("edits") or [])
            continue
        kind = change.get("kind")
        if kind:
            raise LspEditError(
                f"WorkspaceEdit resource operation not supported: {kind}"
            )
    return out


def _range_offsets(
    text: str, starts: list[int], start: dict[str, Any], end: dict[str, Any]
) -> tuple[int, int]:
    try:
        a = position_to_offset(
            text, int(start.get("line", 0)), int(start.get("character", 0)), starts=starts
        )
        b = position_to_offset(
            text, int(end.get("line", 0)), int(end.get("character", 0)), starts=starts
        )
    except (TypeError, ValueError) as exc:
        raise LspEditError("invalid TextEdit range") from exc
    if b < a:
        a, b = b, a
    return a, b


def apply_text_edits(
    text: str, edits: list[dict[str, Any]]
) -> tuple[str, list[dict[str, Any]]]:
    """Apply LSP TextEdits to one document.

    Returns the new text and a normalized summary of the changes. Edits that
    overlap are rejected instead of guessing which one wins.
    """
    if not edits:
        return text, []
    starts = line_starts(text)
    crlf = "\r\n" in text
    prepared: list[tuple[int, int, str, dict[str, Any]]] = []
    for edit in edits:
        rng = edit.get("range") or {}
        start = rng.get("start") or {}
        end = rng.get("end") or {}
        a, b = _range_offsets(text, starts, start, end)
        new_text = str(edit.get("newText") or "")
        if crlf and new_text and "\r\n" not in new_text:
            new_text = new_text.replace("\n", "\r\n")
        prepared.append((a, b, new_text, edit))
    prepared.sort(key=lambda item: (item[0], item[1]))
    previous_end = -1
    for a, b, _, _ in prepared:
        if a < previous_end:
            raise LspEditError("overlapping edits from language server")
        previous_end = b

    out = text
    for a, b, new_text, _ in sorted(prepared, key=lambda item: item[0], reverse=True):
        out = out[:a] + new_text + out[b:]

    summary: list[dict[str, Any]] = []
    for _, _, new_text, edit in prepared:
        rng = edit.get("range") or {}
        summary.append(
            {
                "start": rng.get("start") or {},
                "end": rng.get("end") or {},
                "new_text": new_text[:120],
            }
        )
    return out, summary


def unified_diff(
    old: str, new: str, *, path: str = "", max_lines: int = 80
) -> str:
    if old == new:
        return ""
    lines = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=path or "before",
            tofile=(path or "after") + " (renamed)",
            lineterm="",
            n=2,
        )
    )
    if len(lines) > max_lines:
        lines = lines[:max_lines] + ["…[diff truncated]"]
    return "\n".join(lines)
