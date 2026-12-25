"""Sequential multi-party session using live subagents (not a code simulator)."""

from __future__ import annotations

import re
from typing import Any, Callable

MAX_SPEAKERS = 8
MAX_ROUNDS = 8
TURN_CHARS = 1200

_COLOR_SIDE = re.compile(
    r"^(?:红方|蓝方|红队|蓝队|红色方|蓝色方|"
    r"red(?:\s*team)?|blue(?:\s*team)?|team\s*red|team\s*blue)$",
    re.IGNORECASE,
)


def neutralize_party_name(name: str, index: int) -> str:
    raw = (name or "").strip()
    if not raw or _COLOR_SIDE.match(raw):
        return f"智能体{index + 1}"
    return raw


def clip_turn_text(text: str, max_chars: int = TURN_CHARS) -> str:
    t = (text or "").strip()
    if len(t) <= max_chars:
        return t
    return t[: max_chars - 1] + "…"


def format_transcript(turns: list[dict[str, Any]]) -> str:
    if not turns:
        return "(no prior turns — you act first)"
    parts: list[str] = []
    for t in turns:
        name = str(t.get("name") or "party")
        rnd = t.get("round") or "?"
        text = clip_turn_text(str(t.get("text") or ""))
        parts.append(f"[Round {rnd}] {name}:\n{text}")
    return "\n\n".join(parts)


def last_opponent_excerpt(turns: list[dict[str, Any]], current_name: str) -> str:
    for t in reversed(turns):
        if str(t.get("name") or "") != current_name:
            who = str(t.get("name") or "peer")
            return f"{who}:\n{clip_turn_text(str(t.get('text') or ''))}"
    return ""


def normalize_speakers(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("speakers must be a non-empty list")
    out: list[dict[str, str]] = []
    for item in raw[:MAX_SPEAKERS]:
        if isinstance(item, str):
            name = item.strip()
            brief = ""
        elif isinstance(item, dict):
            name = str(
                item.get("name") or item.get("role") or item.get("side") or ""
            ).strip()
            brief = str(
                item.get("brief")
                or item.get("stance")
                or item.get("goal")
                or item.get("position")
                or item.get("objective")
                or ""
            ).strip()
        else:
            continue
        if not name:
            continue
        out.append({"name": neutralize_party_name(name, len(out)), "brief": brief})
    if len(out) < 2:
        raise ValueError("need at least 2 parties")
    return out


def party_identity(
    *,
    name: str,
    brief: str,
    topic: str,
    mode: str = "",
    extra: str = "",
) -> str:
    brief_line = f"你的职责：{brief}\n" if brief else ""
    mode_line = f"会话类型：{mode}\n" if mode else ""
    extra_line = f"附加规则：{extra}\n" if extra else ""
    return (
        f"你是{name}，正在一场进行中的多智能体会话里。\n"
        f"场景：{topic}\n"
        f"{mode_line}"
        f"{brief_line}"
        f"{extra_line}"
        "你是完整智能体：可以使用搜索、文件、浏览和终端。深度允许时，可以用 delegate_task 或 delegate_dialogue 再派出其他智能体。\n"
        "对外发言保持这个角色。\n"
        "不要把自己或别人叫做红方、蓝方、Red 或 Blue，那会和屏幕上的颜色冲突。用上面的名字，或保持角色。\n"
        "每一轮公开发言不超过 400 个汉字（或 250 个英文词）。不要复述整场讨论。"
    ).strip()


def party_turn_prompt(*, round_no: int, rounds: int, opponent: str) -> str:
    if not opponent:
        return (
            f"这是第 {round_no} 轮，共 {rounds} 轮。你先说。"
            "说短一些。不要写红方或蓝方。"
        )
    return (
        f"这是第 {round_no} 轮，共 {rounds} 轮。对方刚刚说：\n"
        f"{opponent}\n\n"
        "按角色回复。不要粘贴或复述全文，你已经记得自己先前的发言。这一轮公开发言保持简短。"
    )


def run_sequential_dialogue(
    *,
    run_child: Callable[..., str],
    topic: str,
    speakers: list[dict[str, str]],
    rounds: int = 3,
    extra: str = "",
    mode: str = "",
) -> dict[str, Any]:
    """One persistent full agent per party; later turns see only the last opponent line."""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("topic is required")
    n_rounds = max(1, min(int(rounds or 3), MAX_ROUNDS))
    extra_s = (extra or "").strip()
    mode_s = (mode or "").strip()
    turns: list[dict[str, Any]] = []

    for rnd in range(1, n_rounds + 1):
        for sp in speakers:
            name = sp["name"]
            brief = sp.get("brief") or sp.get("stance") or ""
            identity = party_identity(
                name=name,
                brief=brief,
                topic=topic,
                mode=mode_s,
                extra=extra_s,
            )
            turn_user = party_turn_prompt(
                round_no=rnd,
                rounds=n_rounds,
                opponent=last_opponent_excerpt(turns, name),
            )
            text = run_child(
                goal=identity,
                context=turn_user,
                role="orchestrator",
                kind="party",
                persist_key=name,
            )
            turns.append(
                {
                    "round": rnd,
                    "name": name,
                    "text": clip_turn_text(text or "") or "(empty)",
                }
            )

    lines = [f"# {topic}", ""]
    if mode_s:
        lines.append(f"_{mode_s}_")
        lines.append("")
    for t in turns:
        lines.append(f"**{t['name']}** (round {t['round']})")
        lines.append(t["text"])
        lines.append("")
    return {
        "topic": topic,
        "mode": mode_s,
        "rounds": n_rounds,
        "speakers": [s["name"] for s in speakers],
        "turns": turns,
        "transcript": "\n".join(lines).strip(),
    }
