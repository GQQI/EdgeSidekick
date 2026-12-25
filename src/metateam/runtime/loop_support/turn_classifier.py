"""Model-driven turn preflight: conversation vs task, and plan need.

Replaces hardcoded greeting/keyword tables. One structured LLM call decides
whether a user message needs tools at all and whether it needs a confirmed
plan before acting. On any failure the safe default is "needs tools, no plan".
"""

from __future__ import annotations

import json
import re
from typing import Any

_PREFLIGHT_SYSTEM = """You decide how a coding-agent runtime should handle one user message.
Reply with ONLY valid JSON (no markdown fences):
{"needs_tools": true|false, "needs_plan": true|false, "reason": "one short sentence"}

needs_tools=false ONLY when the message is pure conversation that can be
answered with text alone and requires no file, code, shell, browser, search,
memory, plugin, schedule, or multi-agent action:
- greetings, thanks, acknowledgements, small talk
- asking who the assistant is or what it can do (identity / capability question)
- purely rhetorical or closing remarks
needs_tools=true when the user asks for any action, lookup, inspection,
change, generation, verification, scheduling, or wants a tool/plugin used.
If unsure, true.

needs_plan=true ONLY for genuinely complex work where a wrong approach wastes
a lot of effort:
- multi-file / multi-module features or large refactors
- architecture or approach choices with several valid designs needing user buy-in
- multi-phase deliverables (new subsystem, migration, deploy pipeline)
- highly ambiguous goals where the first move could go in very different directions

needs_plan=false for ordinary work — even if it takes a few tool calls:
- edit / fix / tweak one file (HTML, CSS, copy, small bugfix)
- clear single-outcome asks
- questions, explanations, lookups
- spawning / running multiple agents or parallel workers
- anything a competent agent can finish without needing a roadmap approved

When unsure, needs_plan=false.
"""

_DEFAULT = {"needs_tools": True, "needs_plan": False, "reason": ""}


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def parse_preflight_reply(raw: str) -> dict[str, Any]:
    """Parse the preflight JSON; unknown fields fall back to safe defaults."""
    data = _parse_json_object(raw)
    if not data:
        return dict(_DEFAULT)
    out = dict(_DEFAULT)
    if "needs_tools" in data:
        out["needs_tools"] = bool(data.get("needs_tools"))
    if "needs_plan" in data:
        out["needs_plan"] = bool(data.get("needs_plan"))
    elif "plan" in data:
        out["needs_plan"] = bool(data.get("plan"))
    out["reason"] = str(data.get("reason") or "").strip()[:300]
    if not out["needs_tools"]:
        out["needs_plan"] = False
    return out


def preflight_turn(llm: Any, user_text: str) -> dict[str, Any]:
    """One model call: ``{needs_tools, needs_plan, reason}``.

    ``llm`` is the compress/judge model (or the main model). Failures return
    the safe default (offer tools, act without a plan).
    """
    goal = (user_text or "").strip()
    if not goal:
        return dict(_DEFAULT)
    complete = getattr(llm, "complete_text", None)
    if not callable(complete):
        return dict(_DEFAULT)
    try:
        raw = complete(
            _PREFLIGHT_SYSTEM,
            f"User message:\n{goal[:4000]}\n\nJSON:",
            temperature=0.0,
        )
    except Exception:
        return dict(_DEFAULT)
    return parse_preflight_reply(str(raw or ""))
