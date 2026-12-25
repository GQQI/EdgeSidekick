"""Document filenames shared by the session UI and the dossier tools.

Keep this identical to ``safeDocName`` in ``ui/src/social/agentLibrary.ts``.
Spaces and ordinary punctuation stay. Only characters that are illegal in a
Windows file name become hyphens, and the stem is capped at 48 characters
before ``.md`` is ensured.
"""

from __future__ import annotations

import re

_UNSAFE = re.compile(r'[\\/:*?"<>|]+')


def dossier_doc_name(name: str, fallback: str = "note") -> str:
    base = _UNSAFE.sub("-", str(name or "")).strip()[:48]
    raw = base or str(fallback or "note")
    stem = re.sub(r"\.md$", "", raw, flags=re.IGNORECASE)
    if not stem.strip():
        stem = re.sub(r"\.md$", "", str(fallback or "note"), flags=re.IGNORECASE).strip() or "note"
    return f"{stem}.md"
