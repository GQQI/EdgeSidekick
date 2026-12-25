"""Token estimation helpers for context budgeting."""

from __future__ import annotations

import json
from contextvars import ContextVar, Token
from typing import Any, Optional

# Qwen3.8 echoes reasoning_content on later turns. Count that text only while
# such a model is in use, so other providers still budget the payload they send.
_count_reasoning: ContextVar[bool] = ContextVar("sidekick_count_reasoning", default=False)

def estimate_tokens(text: str) -> int:
    """Heuristic token count (not a tokenizer). CJK ~1.6 chars/token, Latin/code ~3.2."""
    if not text:
        return 0
    cjk = 0
    other = 0
    for ch in text:
        o = ord(ch)
        if (
            0x4E00 <= o <= 0x9FFF
            or 0x3400 <= o <= 0x4DBF
            or 0x3000 <= o <= 0x303F
            or 0xFF00 <= o <= 0xFFEF
            or 0x3040 <= o <= 0x30FF
            or 0xAC00 <= o <= 0xD7AF
        ):
            cjk += 1
        else:
            other += 1
    return max(1, int(cjk / 1.6 + other / 3.2))


def _content_text(msg: dict[str, Any]) -> str:
    content = msg.get("content")
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for p in content:
            if isinstance(p, dict):
                parts.append(str(p.get("text") or p.get("content") or ""))
            else:
                parts.append(str(p))
        return "\n".join(parts)
    return str(content)


def bind_reasoning_tokens(enabled: bool) -> Token[bool]:
    """Count stored reasoning toward the context budget for this turn."""
    return _count_reasoning.set(bool(enabled))


def reset_reasoning_tokens(token: Token[bool]) -> None:
    _count_reasoning.reset(token)


def message_tokens(msg: dict[str, Any]) -> int:
    """Tokens that are actually sent.

    ``reasoning`` stays on the message for the thinking bubble. Most providers
    omit it from the next request, and counting it made compression delete file
    bodies the model still needed. Qwen3.8 sends it back as ``reasoning_content``;
    :func:`bind_reasoning_tokens` turns counting on for that turn only.
    """
    n = estimate_tokens(_content_text(msg))
    n += estimate_tokens(str(msg.get("name") or ""))
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        n += estimate_tokens(fn.get("name", "")) + estimate_tokens(fn.get("arguments", ""))
        n += 8
    n += estimate_tokens(str(msg.get("tool_call_id") or ""))
    if _count_reasoning.get():
        reasoning = msg.get("reasoning_content")
        if not isinstance(reasoning, str) or not reasoning.strip():
            reasoning = msg.get("reasoning")
        if isinstance(reasoning, str) and reasoning.strip():
            n += estimate_tokens(reasoning.strip())
    return n + 8


def messages_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(message_tokens(m) for m in messages)


def schemas_tokens(schemas: Optional[list[dict[str, Any]]]) -> int:
    """Estimate tokens for the tools[] payload sent every LLM turn."""
    if not schemas:
        return 0
    try:
        return estimate_tokens(json.dumps(schemas, ensure_ascii=False))
    except Exception:
        return 0


def context_budget_tokens(
    messages: list[dict[str, Any]],
    schemas: Optional[list[dict[str, Any]]] = None,
    *,
    overhead: int = 256,
) -> int:
    """Messages + tool schemas + small fixed overhead (closer to real API spend)."""
    return messages_tokens(messages) + schemas_tokens(schemas) + overhead
