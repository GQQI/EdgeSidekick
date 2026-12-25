"""Apply unified diffs (git-style patch) to workspace files atomically."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class PatchError(ValueError):
    pass


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[str] = field(default_factory=list)


@dataclass
class FilePatch:
    old_path: str
    new_path: str
    hunks: list[Hunk] = field(default_factory=list)


def _clean_path(raw: str) -> str:
    text = (raw or "").strip().split("\t", 1)[0].strip()
    if text.startswith(("a/", "b/")):
        text = text[2:]
    return text


def parse_unified_diff(patch: str) -> list[FilePatch]:
    """Parse one or more unified diffs. Raises PatchError on malformed input."""
    lines = (patch or "").replace("\r\n", "\n").split("\n")
    files: list[FilePatch] = []
    current: FilePatch | None = None
    hunk: Hunk | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            hunk = None
            i += 1
            continue
        if line.startswith("--- "):
            old_path = _clean_path(line[4:])
            new_path = ""
            if i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
                new_path = _clean_path(lines[i + 1][4:])
                i += 2
            else:
                raise PatchError("patch file header missing +++ line")
            current = FilePatch(old_path=old_path, new_path=new_path)
            files.append(current)
            hunk = None
            continue
        match = _HUNK_RE.match(line)
        if match and current is not None:
            hunk = Hunk(
                old_start=int(match.group(1)),
                old_count=int(match.group(2) or "1"),
                new_start=int(match.group(3)),
                new_count=int(match.group(4) or "1"),
            )
            current.hunks.append(hunk)
            i += 1
            continue
        if hunk is not None and (line == "" or line[:1] in {" ", "+", "-", "\\"}):
            if line.startswith("\\"):
                # "\ No newline at end of file" marker: ignore.
                i += 1
                continue
            # Editors often strip the single leading space on blank context
            # lines; treat an empty line inside a hunk as an empty context line.
            hunk.lines.append(" " if line == "" else line)
            i += 1
            continue
        i += 1
    if not files or any(not f.hunks for f in files):
        raise PatchError("no valid file hunks found in patch")
    return files


def _hunk_blocks(hunk: Hunk) -> tuple[list[str], list[str]]:
    old_block: list[str] = []
    new_block: list[str] = []
    for raw in hunk.lines:
        prefix = raw[:1]
        body = raw[1:]
        if prefix == " ":
            old_block.append(body)
            new_block.append(body)
        elif prefix == "-":
            old_block.append(body)
        elif prefix == "+":
            new_block.append(body)
    return old_block, new_block


def _apply_hunks(text: str, hunks: list[Hunk], *, path_label: str = "") -> str:
    lines = text.split("\n")
    delta = 0
    for idx, hunk in enumerate(hunks, 1):
        old_block, new_block = _hunk_blocks(hunk)
        if not old_block and hunk.old_count == 0:
            pos = max(0, min(len(lines), hunk.old_start + delta))
        else:
            base = max(0, hunk.old_start - 1) + delta
            pos = _find_block(lines, old_block, base)
            if pos < 0:
                raise PatchError(
                    f"hunk {idx} does not match {path_label or 'file'} "
                    f"(expected around line {hunk.old_start})"
                )
        lines[pos : pos + len(old_block)] = new_block
        delta += len(new_block) - len(old_block)
    return "\n".join(lines)


def _find_block(lines: list[str], block: list[str], base: int) -> int:
    if not block:
        return max(0, min(len(lines), base))
    max_pos = len(lines) - len(block)
    if max_pos < 0:
        return -1
    base = max(0, min(max_pos, base))
    if lines[base : base + len(block)] == block:
        return base
    # Small fuzzy search around the expected line (line shifts from earlier
    # edits are common in hand-written patches).
    for distance in range(1, 200):
        for cand in (base - distance, base + distance):
            if 0 <= cand <= max_pos and lines[cand : cand + len(block)] == block:
                return cand
    return -1


def _within_workspace(ws: Path, rel: str) -> Path:
    if not rel or rel in {"/dev/null", "dev/null"}:
        raise PatchError("empty path")
    p = Path(rel)
    if p.is_absolute():
        raise PatchError(f"absolute paths are not allowed in patch: {rel}")
    target = (ws / p).resolve()
    try:
        target.relative_to(ws)
    except ValueError as exc:
        raise PatchError(f"patch path escapes workspace: {rel}") from exc
    return target


def apply_patch_to_workspace(
    workspace: Path,
    patch: str,
    *,
    decode_fn: Any = None,
    write_fn: Any = None,
    delete_fn: Any = None,
) -> dict[str, Any]:
    """Validate and apply a unified diff atomically.

    Returns ``{ok, files:[{path, action, replacements}], error?}``. If any file
    fails validation nothing is written.
    """
    ws = Path(workspace).resolve()
    try:
        file_patches = parse_unified_diff(patch)
    except PatchError as exc:
        return {"ok": False, "error": str(exc), "files": []}

    planned: list[dict[str, Any]] = []
    for fp in file_patches:
        is_delete = fp.new_path in {"/dev/null", "dev/null"}
        is_create = fp.old_path in {"/dev/null", "dev/null"}
        rel = fp.old_path if is_delete else fp.new_path
        try:
            target = _within_workspace(ws, rel)
        except PatchError as exc:
            return {"ok": False, "error": str(exc), "files": []}
        rel_posix = target.relative_to(ws).as_posix()
        if is_create and target.exists():
            return {
                "ok": False,
                "error": f"file already exists: {rel_posix}",
                "files": [],
            }
        if not is_create and not target.is_file():
            return {"ok": False, "error": f"file not found: {rel_posix}", "files": []}
        if is_delete:
            planned.append(
                {
                    "path": rel_posix,
                    "action": "delete",
                    "target": target,
                    "content": None,
                    "encoding": "utf-8",
                    "replacements": 0,
                }
            )
            continue
        if is_create:
            text = ""
            encoding = "utf-8"
        else:
            if callable(decode_fn):
                decoded = decode_fn(target)
                if not getattr(decoded, "ok", True):
                    return {
                        "ok": False,
                        "error": f"decode failed for {rel_posix}: "
                        + str(getattr(decoded, "error", "")),
                        "files": [],
                    }
                text = str(getattr(decoded, "text", ""))
                encoding = str(getattr(decoded, "encoding", "utf-8") or "utf-8")
            else:
                data = target.read_bytes()
                try:
                    text = data.decode("utf-8-sig")
                    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
                except UnicodeDecodeError:
                    text = data.decode("utf-8", errors="replace")
                    encoding = "utf-8"
        crlf = "\r\n" in text
        work = text.replace("\r\n", "\n") if crlf else text
        try:
            updated = _apply_hunks(work, fp.hunks, path_label=rel_posix)
        except PatchError as exc:
            return {"ok": False, "error": str(exc), "files": []}
        if crlf:
            updated = updated.replace("\n", "\r\n")
        planned.append(
            {
                "path": rel_posix,
                "action": "update" if not is_create else "create",
                "target": target,
                "content": updated,
                "encoding": encoding,
                "replacements": sum(
                    1 for h in fp.hunks for raw in h.lines if raw.startswith(("+", "-"))
                ),
            }
        )

    results: list[dict[str, Any]] = []
    for item in planned:
        rel_posix = item["path"]
        try:
            if item["action"] == "delete":
                if callable(delete_fn):
                    delete_fn(rel_posix)
                else:
                    item["target"].unlink()
            else:
                if callable(write_fn):
                    write_fn(rel_posix, item["content"], item["encoding"])
                else:
                    item["target"].write_bytes(
                        item["content"].encode(item["encoding"] or "utf-8")
                    )
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"write failed for {rel_posix}: {exc}",
                "files": results,
            }
        results.append(
            {
                "path": rel_posix,
                "action": item["action"],
                "changes": item["replacements"],
            }
        )
    return {"ok": True, "files": results}
