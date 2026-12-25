"""Surgical text edits (exact substring replace)."""

from __future__ import annotations

import difflib


class EditError(ValueError):
    """Content-level edit failure; ``kind`` is a stable machine-readable tag."""

    def __init__(self, message: str, *, kind: str = "mismatch") -> None:
        super().__init__(message)
        self.kind = kind


def apply_str_replace(
    text: str,
    old: str,
    new: str,
    *,
    replace_all: bool = False,
) -> tuple[str, int]:
    """Replace ``old`` with ``new`` in ``text``.

    Raises ``EditError`` when ``old`` is empty, missing, or matches more than
    once without ``replace_all``.
    """
    if not old:
        raise EditError("old_string is empty", kind="empty")
    haystack, needle, newline = _align_newlines(text, old)
    if newline:
        # Match the file's line endings in the replacement as well.
        new = new.replace("\r\n", "\n")
        if newline == "\r\n":
            new = new.replace("\n", "\r\n")
    n = haystack.count(needle)
    if n == 0:
        hint = _nearest_excerpt(text, old)
        message = "old_string not found in file"
        if hint:
            message += f" (nearest lines):\n{hint}"
        raise EditError(message)
    if n > 1 and not replace_all:
        raise EditError(
            f"old_string found {n} times; pass replace_all=true or include more context",
            kind="ambiguous",
        )
    if replace_all:
        return haystack.replace(needle, new), n
    return haystack.replace(needle, new, 1), 1


def _align_newlines(text: str, old: str) -> tuple[str, str, str]:
    """Prefer an exact match; otherwise retry with CR/LF normalized to the file.

    Third item is the file's line ending when a conversion was needed, so the
    replacement can be written with the same style.
    """
    if old in text:
        return text, old, ""
    if "\r\n" in text and "\r\n" not in old:
        crlf = old.replace("\n", "\r\n")
        if crlf in text:
            return text, crlf, "\r\n"
    if "\r\n" not in text and "\r\n" in old:
        lf = old.replace("\r\n", "\n")
        if lf in text:
            return text, lf, "\n"
    return text, old, ""


def _nearest_excerpt(text: str, old: str, *, context: int = 3) -> str:
    """Locate the file region most similar to ``old`` for the error message.

    Anchored on the first non-blank old line: the model usually has the right
    location but stale content, so showing the actual lines lets it retry
    without a full re-read. Generic similarity, no per-language rules.
    """
    anchor = next((line.strip() for line in old.splitlines() if line.strip()), "")
    if not anchor:
        return ""
    hay_lines = text.splitlines()
    stripped = [line.strip() for line in hay_lines]
    close = difflib.get_close_matches(anchor, stripped, n=1, cutoff=0.6)
    if not close:
        return ""
    try:
        start = stripped.index(close[0])
    except ValueError:
        return ""
    width = max(1, len(old.splitlines()))
    lo = max(0, start - context)
    hi = min(len(hay_lines), start + width + context)
    return "\n".join(f"{i + 1}|{hay_lines[i]}" for i in range(lo, hi))
