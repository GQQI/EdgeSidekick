"""Cheap context compaction: strip, dedupe, and squeeze tool payloads."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional, TYPE_CHECKING

from ....core.repetition import normalize_content_text
from .tokens import (
    _content_text,
    estimate_tokens,
    message_tokens,
    messages_tokens,
    schemas_tokens,
    context_budget_tokens,
)

if TYPE_CHECKING:
    from ...llm import LLM

COMPACTION_MARK = "[CONTEXT COMPACTION]"
_PIN_MARK = "## Pinned (do not drop)"
_MEMORY_MARK = "## Working memory"
# A user request may list many tasks in one message. Truncating it too hard
# (the old 500-char clip) dropped the tail of the list, so the goal judge
# concluded the work was done after only the visible tasks were handled.
# Keep the whole request — matches the 4000-char user clip used by the
# LLM summary — so a multi-task goal survives compaction.
_USER_REQUEST_PIN_CHARS = 4000

_COMPRESS_PROMPT = """You write durable working memory for an ongoing agent session.

The pinned facts are already preserved separately — do NOT repeat them.
Write ONLY these sections, in the user's language:

## Goal
## Progress
## Decisions
## Files
## Open Issues
## Next

Rules:
- Keep every user request, named decision, file path (with line ranges if read), URL, command, error, and ID that still matters.
- ## Files: list paths already read/written/listed/deleted this session (e.g. report.md lines 1-136; deleted: old.txt). Keep deleted paths so the agent does not recreate or re-delete them. The agent can re-read surviving files; do not invent paths.
- Never invent files, folders, or APIs that were not observed.
- Drop raw tool dumps, screenshots, HTML, and chit-chat.
- If a previous working-memory block is provided, UPDATE it — do not shrink it into a vague recap.
- Keep under 1600 tokens. Prefer concrete leftovers over prose."""

_URL_RE = re.compile(r"https?://[^\s)\]>\"'`]+", re.IGNORECASE)
_DATA_URI_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]{80,}")


def _stringify_for_summary(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for m in messages:
        role = m.get("role", "?")
        content = _content_text(m)
        if m.get("tool_calls"):
            names = [(tc.get("function") or {}).get("name", "?") for tc in m["tool_calls"]]
            content = (content + "\n" if content else "") + f"[tools: {', '.join(names)}]"
        if role == "tool":
            name = str(m.get("name") or "tool")
            clip = content[:700] + ("…" if len(content) > 700 else "")
            parts.append(f"tool {name}: {clip}")
        elif role == "user":
            parts.append(f"user: {content[:4000]}")
        else:
            parts.append(f"{role}: {content[:1800]}")
    return "\n\n".join(parts)


def _strip_heavy_payloads(text: str) -> str:
    if not text:
        return text
    cleaned = _DATA_URI_RE.sub("[image omitted]", text)
    if "<html" in cleaned.lower() and len(cleaned) > 2500:
        cleaned = cleaned[:1200] + "\n…[html truncated]"
    return cleaned


_CLEARED_PREFIX = "[cleared tool result:"
_RANGE_TRAILER_RE = re.compile(r"lines (\d+)-(\d+) of (\d+)")


_BROWSER_STUB_TOOLS = frozenset(
    {
        "browser_navigate",
        "browser_console",
        "browser_snapshot",
        "browser_network",
        "browser_diagnostics",
        "browser_get_page_content",
    }
)


def _browser_digest(text: str) -> str:
    """Keep url / title / entry count when a browser payload is cleared."""
    raw = (text or "").strip()
    if not raw or raw.lower().startswith("error"):
        return ""
    bits: list[str] = []
    data: Optional[dict[str, Any]] = None
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            data = parsed
    if data is not None:
        url = str(data.get("url") or "")[:160]
        if url:
            bits.append(url)
        title = str(data.get("title") or "")[:60]
        if title:
            bits.append(title)
        if "count" in data:
            bits.append(f"entries={data.get('count')}")
        obs = data.get("observation")
        if isinstance(obs, str) and obs.strip():
            bits.append(obs.strip().split("\n", 1)[0][:80])
    if not bits and not raw.startswith("{"):
        bits.append(raw.split("\n", 1)[0][:100])
    return "; ".join(bit for bit in bits if bit)[:180]


# FS mutations must remain attributable after clearing/parking (path + outcome).
_MUTATION_TOOLS = frozenset({"write_file", "str_replace", "delete_file"})


def is_successful_mutation(msg: dict[str, Any]) -> bool:
    """True for a successful write_file / str_replace / delete_file tool result."""
    if msg.get("role") != "tool":
        return False
    name = str(msg.get("name") or "")
    if name not in _MUTATION_TOOLS:
        return False
    text = _content_text(msg).strip()
    if not text:
        return False
    return not text.upper().startswith("ERROR")


def _tool_result_stub(msg: dict[str, Any]) -> str:
    """Claude-style clear_tool_uses: keep the call, drop the bulky payload."""
    name = str(msg.get("name") or "tool")
    text = _content_text(msg)
    extra = ""
    m = _RANGE_TRAILER_RE.search(text)
    if m:
        extra = f" lines {m.group(1)}-{m.group(2)} of {m.group(3)}"
    elif name in _MUTATION_TOOLS:
        # Keep path + first outcome line so early deletes survive squeeze/park.
        first = text.strip().split("\n", 1)[0][:160]
        if first:
            extra = f" ({first})"
    elif name == "read_file":
        first = text.strip().split("\n", 1)[0][:80]
        if first and not first.startswith("ERROR"):
            extra = f" ({first})"
    elif name in _BROWSER_STUB_TOOLS:
        digest = _browser_digest(text)
        if digest:
            extra = f" ({digest})"
    return f"{_CLEARED_PREFIX} {name}{extra}. The payload was dropped to free context.]"


def current_turn_start(messages: list[dict[str, Any]]) -> int:
    """Index of the latest REAL user message (not compaction/internal).

    Everything from there on is the active turn — the agent is still working
    with those tool results, so mid-turn clearing must never touch them.
    """
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") != "user":
            continue
        if m.get("sidekick_internal") or m.get("internal"):
            continue
        text = str(m.get("content") or "")
        if text.startswith(COMPACTION_MARK) or text.lstrip().startswith("[Plan step "):
            continue
        return i
    return len(messages)


def dedupe_repeated_context(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shrink exact repeats in the model payload without breaking tool chains.

    A retry loop can return the same file dump dozens of times. Every copy is
    sent back to the provider on every round, which is both expensive and a
    strong repetition cue for the model. Tool rows stay (one is required per
    ``tool_call_id``); a repeat's body becomes a back-reference to the earlier
    identical result. Repeated tool-call narration keeps the call and drops the
    retold lead-in; adjacent identical assistant finals collapse to one.
    """
    out: list[dict[str, Any]] = []
    seen_tools: set[tuple[str, str]] = set()
    seen_narration: set[str] = set()
    for msg in messages:
        role = msg.get("role")
        if role == "user":
            # Within one turn a repeated result is noise. Across turns — and
            # across plan steps — the same file/command result can be the fresh
            # answer to a new request. Internal nudges do not start a new scope.
            meta = msg.get("sidekick") if isinstance(msg.get("sidekick"), dict) else {}
            kind = str((meta or {}).get("kind") or "")
            internal = bool(msg.get("sidekick_internal") or msg.get("internal"))
            if not internal or kind == "plan_step":
                seen_tools.clear()
                seen_narration.clear()
            out.append(msg)
            continue
        if role == "assistant" and msg.get("tool_calls"):
            # Keep the call, drop a repeated lead-in. Models often say the same
            # "let me check X：" before every retry; the retold narration is a
            # strong repetition cue even though each tool call is real. Compare
            # content, not layout: a rephrased comma or line wrap is still the
            # same lead-in, and leaving it in trains the loop.
            text = str(msg.get("content") or "").strip()
            key = normalize_content_text(text)
            if key and key in seen_narration:
                clone = dict(msg)
                clone["content"] = ""
                out.append(clone)
                continue
            if key:
                seen_narration.add(key)
            out.append(msg)
            continue
        if role == "tool":
            content = str(msg.get("content") or "")
            name = str(msg.get("name") or "tool")
            key = (name, content)
            if content and key in seen_tools:
                clone = dict(msg)
                clone["content"] = f"[same {name} result as an earlier call]"
                out.append(clone)
                continue
            if content:
                seen_tools.add(key)
            out.append(msg)
            continue
        if role == "assistant" and not msg.get("tool_calls"):
            text = str(msg.get("content") or "").strip()
            prev = out[-1] if out else None
            if (
                text
                and prev is not None
                and prev.get("role") == "assistant"
                and not prev.get("tool_calls")
                and normalize_content_text(str(prev.get("content") or ""))
                == normalize_content_text(text)
            ):
                continue
        out.append(msg)
    return out


def cheap_compact(
    messages: list[dict[str, Any]],
    *,
    old_cap: int = 900,
    recent_cap: int = 2200,
    recent_tools: int = 4,
    protect_from: int | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Shrink context without an LLM.

    Tool results from PREVIOUS turns get truncated, and bulky old payloads are
    replaced with a one-line stub that still names the call (Claude Code
    clear_tool_uses / Cursor: keep the record, re-fetch if needed).

    Messages at or after ``protect_from`` (the active turn) are left intact —
    clearing a read_file result the agent is still working from forces it into
    a re-read loop. Pass ``protect_from=None`` to compact everything (only
    safe for snapshots that are about to be summarized anyway).
    """
    if not messages:
        return messages, False
    guard_idx = len(messages) if protect_from is None else max(0, protect_from)
    tool_idxs = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    # NB: tool_idxs[-0:] would be the whole list — 0 must mean "none recent".
    recent = set(tool_idxs[-recent_tools:]) if recent_tools > 0 else set()
    changed = False
    out: list[dict[str, Any]] = []
    for i, m in enumerate(messages):
        if m.get("role") != "tool" or not isinstance(m.get("content"), str):
            out.append(m)
            continue
        if i >= guard_idx:
            out.append(m)
            continue
        raw = _strip_heavy_payloads(m["content"])
        if i not in recent and not raw.startswith(_CLEARED_PREFIX) and len(raw) > old_cap:
            nm = dict(m)
            nm["content"] = _tool_result_stub(m)
            out.append(nm)
            changed = True
            continue
        cap = recent_cap if i in recent else old_cap
        if len(raw) > cap:
            raw = raw[:cap] + "\n…[truncated]"
        if raw != m["content"]:
            nm = dict(m)
            nm["content"] = raw
            out.append(nm)
            changed = True
        else:
            out.append(m)
    return out, changed


def _hard_trim_tool_payloads(messages: list[dict[str, Any]], cap: int = 1200) -> list[dict[str, Any]]:
    out, _ = cheap_compact(messages, old_cap=cap, recent_cap=cap, recent_tools=0)
    return out


_SQUEEZE_NOTE = "\n…[truncated]"


def squeeze_fresh_tool_results(
    messages: list[dict[str, Any]],
    start: int,
    *,
    target_tokens: int,
    floor_chars: int = 600,
) -> tuple[list[dict[str, Any]], bool]:
    """Shrink tool results appended since ``start`` until the transcript fits.

    Compression only runs at the top of the next loop iteration, so one
    parallel batch of fat tool dumps could push the context far past the
    limit before anything reacts. This trims the *freshest* results, largest
    first, so the window is back under ``target_tokens`` before the next
    provider call. Everything before ``start`` is untouched.
    """
    if start < 0 or start >= len(messages):
        return messages, False
    total = messages_tokens(messages)
    if total <= target_tokens:
        return messages, False
    out = list(messages)
    fresh = [
        i
        for i in range(start, len(out))
        if out[i].get("role") == "tool" and isinstance(out[i].get("content"), str)
    ]
    if not fresh:
        return messages, False
    changed = False
    # Repeatedly halve the largest fresh result until we fit or hit the floor.
    for _ in range(40):
        total = messages_tokens(out)
        if total <= target_tokens:
            break
        fresh.sort(key=lambda i: len(out[i]["content"]), reverse=True)
        idx = fresh[0]
        text = out[idx]["content"]
        if len(text) <= floor_chars:
            break
        body = text
        if body.endswith(_SQUEEZE_NOTE):
            body = body[: -len(_SQUEEZE_NOTE)]
        new_len = max(floor_chars, len(body) // 2)
        nm = dict(out[idx])
        nm["content"] = body[:new_len].rstrip() + _SQUEEZE_NOTE
        out[idx] = nm
        changed = True
    return out, changed


_FILE_LEDGER_TOOLS = frozenset(
    {"read_file", "list_dir", "write_file", "str_replace", "delete_file"}
)
# Full detail for recent paths; older paths stay as a compact name list so a
# long document-reading session never forgets that it already opened them.
_READ_LEDGER_RECENT = 32
_READ_LEDGER_COMPACT = 96

