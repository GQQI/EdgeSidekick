"""Park overflow and compress older turns into working memory."""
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

from .compact_digest import (
    COMPACTION_MARK,
    _PIN_MARK,
    _MEMORY_MARK,
    _COMPRESS_PROMPT,
    _stringify_for_summary,
    is_successful_mutation,
    _tool_result_stub,
    current_turn_start,
    cheap_compact,
)
from .compact_pins import (
    extract_durable_pins,
)

def _peel_prior_compaction(body: list[dict[str, Any]]) -> tuple[str, str, list[dict[str, Any]]]:
    pins: list[str] = []
    memories: list[str] = []
    rest: list[dict[str, Any]] = []
    for m in body:
        text = _content_text(m)
        if m.get("role") == "user" and text.startswith(COMPACTION_MARK):
            payload = text[len(COMPACTION_MARK) :].lstrip("\n")
            if _PIN_MARK in payload and _MEMORY_MARK in payload:
                pre, _, mem = payload.partition(_MEMORY_MARK)
                pin = pre
                if _PIN_MARK in pin:
                    pin = pin.split(_PIN_MARK, 1)[1]
                    pins.append(_PIN_MARK + "\n" + pin.strip())
                memories.append(mem.strip())
            else:
                memories.append(payload.strip())
        else:
            rest.append(m)
    return "\n\n".join(p for p in pins if p), "\n\n".join(m for m in memories if m), rest


def _split_keep_recent(
    messages: list[dict[str, Any]], keep_recent_tokens: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not messages:
        return [], []
    # Always keep the latest user utterance even if it is older than the tool tail.
    last_user = -1
    for i, m in enumerate(messages):
        if m.get("role") == "user" and not str(m.get("content") or "").startswith(COMPACTION_MARK):
            last_user = i
    tail: list[dict[str, Any]] = []
    used = 0
    i = len(messages) - 1
    while i >= 0:
        m = messages[i]
        if m.get("role") == "tool":
            block = [m]
            j = i - 1
            while j >= 0 and messages[j].get("role") == "tool":
                block.insert(0, messages[j])
                j -= 1
            if j >= 0 and messages[j].get("role") == "assistant" and messages[j].get("tool_calls"):
                block.insert(0, messages[j])
                j -= 1
            block_cost = sum(message_tokens(x) for x in block)
            if tail and used + block_cost > keep_recent_tokens:
                break
            tail = block + tail
            used += block_cost
            i = j
            continue
        cost = message_tokens(m)
        if tail and used + cost > keep_recent_tokens:
            break
        tail.insert(0, m)
        used += cost
        i -= 1
    head = messages[: i + 1] if i >= 0 else []
    if last_user >= 0:
        held = messages[last_user]
        if held not in tail and held in head:
            head = [m for m in head if m is not held]
            tail = [held] + tail
    return head, tail


def _detach_oldest_group(
    rest: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Remove the oldest non-user message and any tool results that belong to it."""
    if len(rest) <= 2:
        return rest, []
    for i, m in enumerate(rest[:-1]):
        if m.get("role") == "user":
            continue
        start = i
        end = i + 1
        if m.get("role") == "tool" and i > 0:
            prev = rest[i - 1]
            if prev.get("role") == "assistant" and prev.get("tool_calls"):
                start = i - 1
        if rest[start].get("role") == "assistant" and rest[start].get("tool_calls"):
            end = start + 1
            while end < len(rest) and rest[end].get("role") == "tool":
                end += 1
        return rest[:start] + rest[end:], rest[start:end]
    return rest, []


def park_overflow(
    messages: list[dict[str, Any]],
    *,
    context_limit: int,
    keep_recent_tokens: int,
    protect_from: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep a working set; return older messages unchanged for the archive.

    Opening a long chat used to load the entire transcript into the live
    window, so the next read was trimmed to free space and the model fetched
    the same file again. The archived prefix is not summarized here — display
    code stitches it back. Only the live tail is shortened, and only when that
    tail alone is still over the limit.

    Successful FS mutations that would leave the live window are kept as
    one-line stubs (path + action). When ``protect_from`` is set (usually
    ``current_turn_start``), messages at/after that index are never archived
    wholesale — bulky ones may be stubbed instead.
    """
    if not messages:
        return [], []
    limit = max(2000, int(context_limit or 0))
    if messages_tokens(messages) <= limit:
        return list(messages), []
    system = messages[0] if messages[0].get("role") == "system" else None
    sys_off = 1 if system else 0
    body = list(messages[1:] if system else messages)
    keep = max(2000, min(int(keep_recent_tokens or 0) or limit, limit))
    head, tail = _split_keep_recent(body, keep)
    tail_ids = {id(m) for m in tail}
    archived: list[dict[str, Any]] = []
    retained: list[dict[str, Any]] = []
    protect_body = (
        max(0, int(protect_from) - sys_off) if protect_from is not None else None
    )
    for i, m in enumerate(body):
        if id(m) in tail_ids:
            continue
        abs_i = i + sys_off
        protected = protect_body is not None and abs_i >= protect_body
        if protected or is_successful_mutation(m):
            text = _content_text(m) if m.get("role") == "tool" else ""
            if m.get("role") == "tool" and isinstance(m.get("content"), str):
                if is_successful_mutation(m) and len(text) <= 240:
                    retained.append(m)
                elif is_successful_mutation(m) or len(text) > 400:
                    nm = dict(m)
                    nm["content"] = _tool_result_stub(m)
                    retained.append(nm)
                else:
                    retained.append(m)
            else:
                retained.append(m)
            continue
        archived.append(m)
    live = ([system] if system else []) + retained + tail
    if messages_tokens(live) > limit:
        live_protect = (1 if system else 0) if protect_from is not None else None
        live, _did = cheap_compact(live, protect_from=live_protect)
    return live, archived


# Shown inside the compaction stub. Must never read like a user saying the
# assistant reply was truncated — that caused models to apologize and stop.
_COMPACTION_CONTINUE_NOTE = (
    "Internal session memory refresh only. "
    "This is NOT a user message and NOT a truncated assistant reply — "
    "do not apologize about truncation or stop. "
    "Continue the same unfinished user goal using Progress/Next and pinned "
    "facts below. Call tools if work remains; answer only when the goal is "
    "met or blocked on the user."
)


def obligation_from_compaction(text: str) -> str:
    """Pull durable user requests out of a compaction stub for goal checks."""
    raw = (text or "").strip()
    if not raw.startswith(COMPACTION_MARK):
        return ""
    body = raw[len(COMPACTION_MARK) :].lstrip("\n")
    # Prefer explicit user-request bullets under pins.
    if "### User requests" in body:
        section = body.split("### User requests", 1)[1]
        for stop in (
            "### Read coverage",
            "### Files",
            "### Artifacts",
            "### URLs",
            "### Errors",
            _MEMORY_MARK,
            "## ",
        ):
            if stop in section:
                section = section.split(stop, 1)[0]
        bullets: list[str] = []
        for line in section.splitlines():
            s = line.strip()
            if s.startswith("- "):
                bullets.append(s[2:].strip())
        if bullets:
            # Latest ask matters most; keep a little history.
            keep = bullets[-3:] if len(bullets) > 3 else bullets
            return " | ".join(keep)
    if _PIN_MARK in body:
        pin = body.split(_PIN_MARK, 1)[1]
        if _MEMORY_MARK in pin:
            pin = pin.split(_MEMORY_MARK, 1)[0]
        pin = pin.strip()
        if pin:
            return pin[:2000]
    return ""


def _build_compaction_message(pins: str, memory: str) -> dict[str, Any]:
    parts = [COMPACTION_MARK, _COMPACTION_CONTINUE_NOTE]
    if pins.strip():
        parts.append(pins.strip())
    if memory.strip():
        parts.append(f"{_MEMORY_MARK}\n{memory.strip()}")
    return {
        "role": "user",
        "content": "\n\n".join(parts),
        # Internal: never treat as a fresh user turn / truncation complaint.
        "sidekick_internal": True,
        "sidekick": {"internal": True, "kind": "compaction"},
    }


def compress_messages(
    messages: list[dict[str, Any]],
    *,
    context_limit: int,
    keep_recent_tokens: int,
    trigger_ratio: float,
    llm: Optional["LLM"],
    prior_summary: str = "",
) -> tuple[list[dict[str, Any]], str, bool, list[dict[str, Any]]]:
    """Return (messages, summary, did_compress, dropped_raw_messages).

    ``dropped_raw_messages`` are the ORIGINAL (never summarized/truncated)
    messages that were folded into the synthetic compaction stub — the
    caller should archive them verbatim so a full transcript can still be
    reconstructed for display/persistence even after the working set shrinks.
    """
    if not messages:
        return messages, prior_summary, False, []

    total = messages_tokens(messages)
    if total < int(context_limit * trigger_ratio):
        return messages, prior_summary, False, []

    system = messages[0] if messages[0].get("role") == "system" else None
    body = messages[1:] if system else list(messages)
    prior_pins, prior_mem, body = _peel_prior_compaction(body)
    if prior_mem and not prior_summary:
        prior_summary = prior_mem

    pruned, cheap_did = cheap_compact(body, protect_from=current_turn_start(body))
    if messages_tokens(([system] if system else []) + pruned) < int(context_limit * trigger_ratio):
        out_body = pruned
        if prior_pins or prior_summary:
            out_body = [_build_compaction_message(prior_pins, prior_summary)] + pruned
        return ([system] if system else []) + out_body, prior_summary, True, []

    keep = max(4000, int(keep_recent_tokens or 0) or 16000)
    head, tail = _split_keep_recent(pruned, keep)
    extra_did = False
    if not head:
        tail, extra_did = cheap_compact(
            tail, old_cap=700, recent_cap=700, recent_tools=2,
            protect_from=current_turn_start(tail),
        )
        head, tail = _split_keep_recent(tail, max(3000, keep // 2))
    if not head:
        out = tail
        if prior_pins or prior_summary:
            out = [_build_compaction_message(prior_pins, prior_summary)] + tail
        return (
            ([system] if system else []) + out,
            prior_summary,
            cheap_did or extra_did or bool(prior_pins or prior_summary),
            [],
        )

    pins = extract_durable_pins(head, prior=prior_pins)
    blob = _stringify_for_summary(head)
    if prior_summary:
        blob = f"PREVIOUS WORKING MEMORY:\n{prior_summary}\n\nNEW TURNS:\n{blob}"

    summary = ""
    if llm is not None:
        try:
            summary = llm.complete_text(_COMPRESS_PROMPT, blob[:140_000])
        except Exception as exc:  # noqa: BLE001
            summary = f"(compress failed: {exc})\n" + (prior_summary or blob[:2500])
    if not summary:
        summary = prior_summary or blob[:2500]

    synthetic = _build_compaction_message(pins or prior_pins, summary)
    rebuilt = ([system] if system else []) + [synthetic] + tail
    # `head` (cheap-compacted: very long tool dumps may be clipped, but no
    # whole message is dropped) is archived so the full turn history can
    # still be reconstructed for display/persistence after compaction.
    return rebuilt, summary, True, head

