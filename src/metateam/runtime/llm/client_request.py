"""Request shaping and the offline demo reply."""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Iterator, Optional

from openai import OpenAI

from ..think_tags import ThinkTagSplitter, split_think_tags
from ..text_tool_calls import (
    XmlToolStream,
    merge_text_tool_calls,
    split_before_tool_markup,
)
from ...core.config import Settings
from ...core.logutil import get_logger
from ...core.repetition import (
    MAX_REPEAT_SPAN,
    fold_trailing_repeats,
    normalize_content_text,
    reasoning_hard_looped,
    reasoning_looped,
    repeated_tail_span,
)

from .parse import *  # noqa: F403
from .stream import *  # noqa: F403
from .parse import _choice_reasoning_extras, _tool_call_slot_index
from .stream import (
    _RawTail,
    _absorb_reasoning_piece,
    _absorb_stream_piece,
    _stream_timeouts,
)

_log = get_logger("metateam.llm")
THINKING_TEMPERATURE_FLOOR = 0.6
SHORT_LOOP_MIN_SPAN = 24
SHORT_LOOP_HARD_REPS = 8
SHORT_LOOP_SOFT_REPS = 4
REASONING_MIN_SPAN = 16
REPEAT_CUT_SEC = 20.0
REASONING_REPEAT_CUT_SEC = 6.0
_THINK_PART_TYPES = frozenset(
    {
        "thinking",
        "reasoning",
        "reasoning_content",
        "reasoning_text",
        "reasoning.text",
        "thought",
    }
)
_REASONING_FIELD_KEYS = (
    "reasoning_content",
    "reasoning",
    "thinking",
    "thought",
)
_REASONING_TEXT_KEYS = (
    "thinking",
    "reasoning_content",
    "reasoning",
    "thought",
    "text",
    "content",
    "summary",
)
_PARTIAL_ARG_KEYS = (
    "goal",
    "task",
    "context",
    "role",
    "topic",
    "query",
    "prompt",
    "description",
    "path",
    "command",
    "content",
    "old_string",
    "new_string",
    "offset",
    "limit",
    "pattern",
    "why",
    "how",
    "stop",
    "need",
)
def _is_tool_choice_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return (
        "enable-auto-tool-choice" in msg
        or "tool-call-parser" in msg
        or '"auto" tool choice' in msg
        or "auto tool choice" in msg
        or ("tool_choice" in msg and ("invalid" in msg or "unsupported" in msg or "not support" in msg))
        or ("tool choice" in msg and ("invalid" in msg or "unsupported" in msg or "not support" in msg))
        or ("required" in msg and "tool" in msg and "choice" in msg)
    )

def _is_parallel_tool_calls_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    if "parallel_tool_calls" in msg or "parallel tool call" in msg:
        return True
    return "unexpected keyword" in msg and "parallel" in msg

def _is_system_position_error(exc: BaseException) -> bool:
    return "system message must be at the beginning" in str(exc).lower()

# Optional payload fields a gateway may reject. On an unknown 400/422 they are
# dropped one per attempt, cheapest first, until the request goes through.
_OPTIONAL_FIELDS = (
    "parallel_tool_calls",
    "reasoning_effort",
    "extra_body",
    "stream_options",
    "tool_choice",
)
# A 400 about the prompt itself cannot be repaired by reshaping the payload.
_NOT_SHAPE_ERROR_WORDS = (
    "context length",
    "maximum context",
    "too many tokens",
    "reduce the length",
    "content policy",
    "safety",
)

def _is_unknown_field_error(exc: BaseException) -> bool:
    """400/422 about the request shape — not about the prompt or context size."""
    status = getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )
    msg = str(exc).lower()
    if status not in (400, 422) and not any(
        word in msg
        for word in (
            "invalid_request_error",
            "unrecognized request argument",
            "extra fields not permitted",
        )
    ):
        return False
    return not any(word in msg for word in _NOT_SHAPE_ERROR_WORDS)

def _model_requires_leading_system(model: str) -> bool:
    """Qwen3 chat templates reject every system message after the first."""
    name = (model or "").strip().lower()
    return "qwen" in name or "qwq" in name

def _is_qwen3_family(model: str) -> bool:
    """Qwen3 / Qwen3.5 / Qwen3.8 / QwQ (any naming style: Qwen3.8-27B,
    Qwen/Qwen3.8-27B, qwen-3.8-27b, qwen38-27b)."""
    name = (model or "").strip().lower()
    compact = re.sub(r"[\s/_-]+", "", name)
    return "qwq" in compact or "qwen3" in compact


def _model_preserves_thinking(model: str) -> bool:
    """Qwen3 / Qwen3.8 render every past assistant turn inside a think block.

    The block is filled only from ``reasoning_content``. A one-shot greeting
    has no earlier assistant turn, so it still answers. On the next turn the
    template writes an empty think block, and the model repeats itself until
    the stream cutter stops the task.
    """
    return _is_qwen3_family(model)

def _assistant_reasoning_for_api(message: dict[str, Any]) -> str:
    for key in ("reasoning_content", "reasoning"):
        text = message.get(key)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return ""

def _fold_system_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leave at most one system message, and only at index 0.

    Session history keeps later nudges and the language pin as ``role=system``
    so they are not a new user turn. Qwen3 raises 400
    ("System message must be at the beginning.") unless that role is the first
    message. Fold their text onto the leading system message; rewriting them
    as ``user`` made the model answer the pin instead of the task.
    """
    if not messages:
        return messages
    indexes = [i for i, m in enumerate(messages) if m.get("role") == "system"]
    if not indexes or (len(indexes) == 1 and indexes[0] == 0):
        return messages
    parts: list[str] = []
    for i in indexes:
        text = str(messages[i].get("content") or "").strip()
        if text and text not in parts:
            parts.append(text)
    skip = set(indexes)
    rest = [m for i, m in enumerate(messages) if i not in skip]
    if not parts:
        return rest
    head = dict(messages[indexes[0]])
    head["role"] = "system"
    head["content"] = "\n\n".join(parts)
    return [head, *rest]

def _retry_kwargs_for_exc(kwargs: dict[str, Any], exc: BaseException) -> dict[str, Any] | None:
    msg = str(exc).lower()
    retry = dict(kwargs)
    changed = False
    if _is_system_position_error(exc):
        folded = _fold_system_messages(list(retry.get("messages") or []))
        if folded != retry.get("messages"):
            retry["messages"] = folded
            changed = True
    if _is_tool_choice_error(exc):
        # Prefer dropping only tool_choice so tools stay available for a soft
        # continuation. Stripping tools entirely made intent-only turns "finish"
        # with no way to call plugins/MCP.
        if "tool_choice" in retry:
            retry.pop("tool_choice", None)
            retry.pop("parallel_tool_calls", None)
            changed = True
        elif "tools" in retry:
            retry.pop("tools", None)
            retry.pop("parallel_tool_calls", None)
            changed = True
    if _is_parallel_tool_calls_error(exc):
        if "parallel_tool_calls" in retry:
            retry.pop("parallel_tool_calls", None)
            changed = True
    if "thinking" in msg or "reasoning" in msg or "extra_body" in msg:
        if "extra_body" in retry or "reasoning_effort" in retry:
            retry.pop("extra_body", None)
            retry.pop("reasoning_effort", None)
            changed = True
    if "stream_options" in msg or "include_usage" in msg:
        if "stream_options" in retry:
            retry.pop("stream_options", None)
            changed = True
    if changed:
        return retry
    if not _is_unknown_field_error(exc):
        return None
    # Nothing recognisable in the message: peel one optional field per attempt
    # so an unfamiliar gateway still gets a minimal payload it can accept.
    for field in _OPTIONAL_FIELDS:
        if field in retry:
            retry.pop(field, None)
            return retry
    return None

def _strip_for_api(
    messages: list[dict[str, Any]], *, keep_reasoning: bool = False
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in align_tool_chains(messages):
        item = {
            k: v
            for k, v in m.items()
            if k in ("role", "content", "tool_calls", "tool_call_id", "name")
        }
        calls = item.get("tool_calls")
        if isinstance(calls, list) and calls:
            item["tool_calls"] = [
                canonicalize_tool_call(tc)
                for tc in calls
                if isinstance(tc, dict)
            ]
        # Providers reject tool_calls: [] — omit the field when nothing was called.
        if not item.get("tool_calls"):
            item.pop("tool_calls", None)
        if item.get("role") == "assistant" and not item.get("content") and not item.get("tool_calls"):
            item["content"] = ""
        # A Qwen turn that only thought and stopped (blank answer, no tool
        # call) must not be sent back. The template would render a finished
        # <think> and the next turn repeats that plan.
        if (
            keep_reasoning
            and item.get("role") == "assistant"
            and not str(item.get("content") or "").strip()
            and not item.get("tool_calls")
        ):
            continue
        if keep_reasoning and item.get("role") == "assistant" and item.get("tool_calls"):
            reasoning = _assistant_reasoning_for_api(m)
            if reasoning:
                item["reasoning_content"] = reasoning
        out.append(item)
    return out

def _demo_chat(
    messages: list[dict[str, Any]], tools: Optional[list[dict[str, Any]]]
) -> dict[str, Any]:
    last_user = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user = str(m.get("content") or "")
            break

    if messages and messages[-1].get("role") == "tool":
        content = str(messages[-1].get("content") or "")
        if "Function skill:" in content or content.lstrip().startswith("# Function skill"):
            return {
                "role": "assistant",
                "content": (
                    "【Demo】当前是 Demo 模式，不会真正按 Skill 执行写文件/改代码。\n\n"
                    "Skill 工具只返回了流程说明；请到「设置 → 模型」配置可用的 API Key，"
                    "确认顶栏不是 Demo，然后新建会话再执行 `/skill`。"
                ),
            }
        return {
            "role": "assistant",
            "content": (
                "【Demo】工具结果已收到（Demo 模式不会继续真实执行）。\n\n"
                f"{content[:280]}"
            ),
        }

    tool_names = set()
    if tools:
        for t in tools:
            fn = t.get("function") or {}
            tool_names.add(fn.get("name"))

    low = last_user.lower()

    # Prefer skill_* function tools
    skill_tools = [n for n in tool_names if n and str(n).startswith("skill_")]
    skill_asked = (
        "skill" in low
        or "技能" in last_user
        or "/skill" in low
        or "【skill" in low
        or any(str(n) in last_user for n in skill_tools)
    )
    if skill_asked and skill_tools:
        # Match the requested skill_* name from the user text when possible.
        name = next((n for n in skill_tools if n and str(n) in last_user), None)
        if not name:
            # /skill html-deck-editorial → skill_html_deck_editorial
            m = re.search(r"/skill\s+([A-Za-z0-9._-]+)", last_user, re.I)
            if m:
                want = "skill_" + re.sub(r"[^a-z0-9]+", "_", m.group(1).lower()).strip("_")
                name = next((n for n in skill_tools if n == want or want in str(n)), None)
        if not name:
            name = (
                "skill_hello_workspace"
                if "skill_hello_workspace" in skill_tools
                else skill_tools[0]
            )
        # Keep task short — never pass the whole SKILL injection blob as task.
        task = last_user.strip()
        if "用户本次附加指令" in task:
            m = re.search(r"用户本次附加指令：\s*\n(.+?)(?:\n\n请按该 Skill|\Z)", task, re.S)
            task = (m.group(1).strip() if m else "") or "按该 Skill 的标准流程执行"
        elif len(task) > 240:
            task = task[:240]
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "demo_sk_1",
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps({"task": task}, ensure_ascii=False),
                    },
                }
            ],
        }

    if "并行" in last_user or "delegate" in low:
        if "delegate_task" in tool_names:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "demo_del_1",
                        "type": "function",
                        "function": {
                            "name": "delegate_task",
                            "arguments": json.dumps(
                                {
                                    "tasks": [
                                        {"goal": "List workspace", "context": "list_dir ."},
                                        {
                                            "goal": "Use hello skill",
                                            "context": "call skill_hello_workspace",
                                        },
                                    ]
                                },
                                ensure_ascii=False,
                            ),
                        },
                    }
                ],
            }

    if any(k in last_user for k in ("列出", "list", "目录", "workspace")) and "list_dir" in tool_names:
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "demo_ls_1",
                    "type": "function",
                    "function": {"name": "list_dir", "arguments": json.dumps({"path": "."})},
                }
            ],
        }

    if ("写" in last_user or "write" in low or "hello" in low) and "write_file" in tool_names:
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "demo_w_1",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": json.dumps(
                            {
                                "path": "notes/demo.md",
                                "content": "# Demo\n\nHello from Sidekick.\n",
                            },
                            ensure_ascii=False,
                        ),
                    },
                }
            ],
        }

    return {
        "role": "assistant",
        "content": (
            "【Demo 模式】配置模型 API Key 后可使用真实推理。\n"
            "可试：列出 workspace / 调用 hello skill / 并行委派。"
        ),
    }

