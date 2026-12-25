"""Plan task coalescing, generation, and formatting."""

from __future__ import annotations

import json
import re
from typing import Any, Optional, TYPE_CHECKING

from ....core.events import new_id
from .prep import (
    _PLAN_SYSTEM,
    _extract_json_string_field,
    _looks_like_raw_json_blob,
    _parse_plan_json,
    _plan_host_hint,
    _salvage_plan_fields,
)

if TYPE_CHECKING:
    from ...llm import LLM

_FILE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])"
    r"((?:[A-Za-z]:[\\/])?(?:[\w.-]+[\\/])*[\w.-]+\."
    r"(?:html?|js|mjs|cjs|css|py|ts|tsx|jsx|vue|json|md|go|rs|java|cs|cpp|h|hpp|rb|php|toml|yml|yaml|xml|sql))"
)
_VERIFY_RE = re.compile(r"测试|验证|验收|\bverify\b|\btest\b", re.IGNORECASE)
_BUILD_RE = re.compile(
    r"创建|写入|实现|搭建|新增|编写|定义|生成|write|implement|create|scaffold",
    re.IGNORECASE,
)


def _norm_path(path: str) -> str:
    return path.replace("\\", "/").lower()


def _same_file(a: str, b: str) -> bool:
    aa, bb = _norm_path(a), _norm_path(b)
    return aa == bb or aa.endswith("/" + bb) or bb.endswith("/" + aa)


def _unique_files(paths: list[str]) -> list[str]:
    out: list[str] = []
    for path in paths:
        for i, prev in enumerate(out):
            if _same_file(path, prev):
                if len(path) > len(prev):
                    out[i] = path
                break
        else:
            out.append(path)
    return out


def _mentioned_files(*parts: str) -> list[str]:
    found: list[str] = []
    for part in parts:
        for match in _FILE_RE.findall(part or ""):
            # Skip versioned CDN paths such as 0.160.0/build/three.module.js.
            if match[0].isdigit():
                continue
            found.append(match)
    return _unique_files(found)


def _is_verify_task(title: str, detail: str, files: list[str]) -> bool:
    blob = f"{title}\n{detail}"
    if not _VERIFY_RE.search(blob):
        return False
    if files and _BUILD_RE.search(blob):
        return False
    return True


def _merge_write_tasks(group: list[dict[str, Any]], path_hint: str) -> dict[str, Any]:
    first = group[0]
    if len(group) == 1:
        return dict(first)
    name = path_hint or (_mentioned_files(first.get("title", ""), first.get("detail", "")) or [""])[0]
    base = name.replace("\\", "/").rsplit("/", 1)[-1] if name else "该文件"
    parts = []
    for i, task in enumerate(group, 1):
        title = str(task.get("title") or "").strip()
        detail = str(task.get("detail") or "").strip()
        parts.append(f"{i}. {title}" + (f": {detail}" if detail else ""))
    return {
        "id": first.get("id") or new_id("task"),
        "title": f"写完 {base}",
        "detail": (
            f"Write {name or base} once as a finished file (one write_file). "
            "Include every behavior below in that single write. "
            "Do not leave a skeleton, and do not patch this file in a later step.\n"
            + "\n".join(parts)
        ),
        "status": str(first.get("status") or "pending"),
    }


def coalesce_layered_writes(
    tasks: list[dict[str, Any]],
    shape_contract: Optional[dict[str, str]] = None,
) -> list[dict[str, Any]]:
    """Collapse skeleton-then-patch steps on one new file into one write, then verify.

    Distinct files stay separate. A verification step stays after the write.
    """
    contract = shape_contract or {}
    contract_files = _mentioned_files(
        str(contract.get("reuse") or ""),
        str(contract.get("create_only_if") or ""),
        str(contract.get("why_not_smaller") or ""),
    )
    sole = contract_files[0] if len(contract_files) == 1 else ""

    classed: list[tuple[dict[str, Any], list[str], bool]] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        title = str(task.get("title") or "")
        detail = str(task.get("detail") or "")
        files = _mentioned_files(title, detail)
        classed.append((task, files, _is_verify_task(title, detail, files)))

    if sole:
        impl = [item for item in classed if not item[2]]
        verifies = [item for item in classed if item[2]]
        owned = all(
            (not files) or all(_same_file(path, sole) for path in files)
            for _task, files, _verify in impl
        )
        if owned and len(impl) >= 2:
            merged = [_merge_write_tasks([item[0] for item in impl], sole)]
            if len(verifies) == 1:
                merged.append(dict(verifies[0][0]))
            elif len(verifies) > 1:
                head = dict(verifies[0][0])
                head["detail"] = "\n".join(
                    (
                        f"{i}. {str(task.get('title') or '').strip()}: "
                        f"{str(task.get('detail') or '').strip()}"
                    ).rstrip(": ")
                    for i, (task, _files, _verify) in enumerate(verifies, 1)
                )
                merged.append(head)
            return merged

    out: list[dict[str, Any]] = []
    buffer: list[dict[str, Any]] = []
    buffer_key = ""

    def flush() -> None:
        nonlocal buffer, buffer_key
        if not buffer:
            return
        out.append(_merge_write_tasks(buffer, buffer_key) if len(buffer) >= 2 else dict(buffer[0]))
        buffer = []
        buffer_key = ""

    for task, files, verify in classed:
        if verify or len(files) != 1:
            flush()
            out.append(dict(task))
            continue
        key = _norm_path(files[0])
        if buffer and buffer_key and not _same_file(buffer_key, key):
            flush()
        if not buffer:
            buffer_key = key
        buffer.append(task)
    flush()
    return out


# A confirmable plan is never a single "do everything" step. The planner is
# asked to emit one task per listed item (or 2–8 tasks otherwise). A short
# draft is re-asked once, then rebuilt from those listed lines instead of a
# hardcoded catch-all task.
_PLAN_MIN_TASKS = 2
_PLAN_MAX_TASKS = 8
_PLAN_GENERATE_ATTEMPTS = 2

_PLAN_TOO_FEW_TASKS_HINT = (
    "The previous attempt returned too few tasks. Re-emit the full JSON with "
    "at least 2 distinct, non-overlapping tasks: the implementation work first, "
    "then a verification task as the final step. Do not fold verification into "
    "the implementation task, and do not pad with clarifying questions."
)

# Line-oriented lists. "1.写登录页" and "1）写登录页" have no space after the
# marker; "1.2" is a version, not an item, so a dot must not be followed by a digit.
_LIST_ITEM_RE = re.compile(
    r"^(?:"
    r"[-*•](?![-*•])\s*"
    r"|(?:[(（]\d{1,2}[)）])\s*"
    r"|\d{1,2}[、]\s*"
    r"|\d{1,2}[.)）．](?!\d)\s*"
    r"|[一二三四五六七八九十][、.．](?!\d)\s*"
    r")(\S.*)$"
)


def _listed_goal_items(goal: str) -> list[str]:
    """Distinct deliverables the user already wrote as separate lines."""
    items: list[str] = []
    seen: set[str] = set()
    for line in (goal or "").splitlines():
        match = _LIST_ITEM_RE.match(line.strip())
        if not match:
            continue
        text = match.group(1).strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(text)
        if len(items) >= _PLAN_MAX_TASKS:
            break
    return items


def _norm_label(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip().lower())


def _title_owns_item(title: str, item: str) -> bool:
    """True when this title is that listed deliverable, not a mention in passing.

    The full item must show up in the title (a verb prefix is fine). A shortened
    title counts only when it is most of the item, so a short shared word cannot
    claim several lines. Text that appears only in the detail does not count:
    that is how a single lumped step hides the list.
    """
    label = _norm_label(title)
    wanted = _norm_label(item)
    if len(label) < 2 or len(wanted) < 2:
        return False
    if label == wanted or wanted in label:
        return True
    if label in wanted and len(label) >= max(4, (len(wanted) * 3) // 5):
        return True
    return False


def _listed_items_covered(tasks: list[dict[str, Any]], listed: list[str]) -> bool:
    """Each listed line has its own task. One title cannot cover two lines."""
    unused = set(range(len(tasks)))
    for item in listed:
        owner = None
        for index in unused:
            if _title_owns_item(str(tasks[index].get("title") or ""), item):
                owner = index
                break
        if owner is None:
            return False
        unused.remove(owner)
    return True


def _plan_acceptable(tasks: list[dict[str, Any]], goal: str) -> bool:
    """A listed request is accepted only when every line has its own title.

    Matching the count is not enough: two stand-in tasks do not cover two
    listed deliverables. An unlisted goal still needs two steps.
    """
    listed = _listed_goal_items(goal)
    if len(listed) >= _PLAN_MIN_TASKS:
        return _listed_items_covered(tasks, listed)
    return len(tasks) >= _PLAN_MIN_TASKS


def _retry_hint(goal: str) -> str:
    listed = _listed_goal_items(goal)
    if len(listed) < _PLAN_MIN_TASKS:
        return _PLAN_TOO_FEW_TASKS_HINT
    preview = "\n".join(f"{i}. {item}" for i, item in enumerate(listed, 1))
    return (
        "The previous attempt merged or dropped items the user listed. "
        "Re-emit JSON with one task per listed item below, in the same order. "
        "Do not collapse them into one implementation task. "
        "Append a verification task only when the total stays within 8.\n"
        + preview
    )


def _plan_prompt(goal: str, gathered: str = "", *, retry_hint: str = "") -> str:
    """Build the planner prompt; the retry hint sits before the JSON marker."""
    parts = [f"User goal:\n{(goal or '').strip()}"]
    extra = (gathered or "").strip()
    if extra:
        parts.append(
            "Already gathered (do not re-ask; fold into the plan; "
            "no 'confirm requirements' tasks):\n" + extra[:8000]
        )
    parts.append(_plan_host_hint())
    if retry_hint:
        parts.append(retry_hint)
    parts.append("JSON plan:")
    return "\n\n".join(parts)


def _plan_summary(data: dict[str, Any], goal: str) -> str:
    """Human summary, falling back to the goal's first line on a bad parse."""
    summary = str(data.get("summary") or "").strip()
    if _looks_like_raw_json_blob(summary):
        summary = _extract_json_string_field(summary, "summary") or ""
    if not summary or _looks_like_raw_json_blob(summary):
        summary = (goal.strip().splitlines()[0].strip()[:40] if goal.strip() else "执行计划")
    return summary


def _plan_tasks_from_data(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize the planner's ``tasks`` list into the runtime task shape."""
    raw_tasks = data.get("tasks") or []
    tasks: list[dict[str, Any]] = []
    if not isinstance(raw_tasks, list):
        return tasks
    for item in raw_tasks[:_PLAN_MAX_TASKS]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()
        if not title:
            continue
        tasks.append(
            {
                "id": new_id("task"),
                "title": title,
                "detail": str(item.get("detail") or item.get("description") or "").strip(),
                "status": "pending",
            }
        )
    return tasks


def _verification_task(shape_contract: dict[str, str], goal: str) -> dict[str, Any]:
    """A generic final verification step derived from the planner's own contract.

    Reuses the planner's ``verify_command`` when present; otherwise asks for a
    plain acceptance check. No product-specific command is hardcoded here.
    """
    command = str(shape_contract.get("verify_command") or "").strip()
    detail = (
        f"运行验证并确认结果：{command}"
        if command
        else "确认实现结果满足需求、无报错，并符合形态合同约束。"
    )
    return {
        "id": new_id("task"),
        "title": "验证结果",
        "detail": detail,
        "status": "pending",
    }


def _tasks_from_listed_items(
    goal: str,
    shape_contract: dict[str, str],
) -> list[dict[str, Any]]:
    """One visible task per listed line. Do not hide the list inside one detail."""
    tasks: list[dict[str, Any]] = []
    for item in _listed_goal_items(goal):
        tasks.append(
            {
                "id": new_id("task"),
                "title": item[:120],
                "detail": item if len(item) > 120 else "",
                "status": "pending",
            }
        )
    if (
        tasks
        and len(tasks) < _PLAN_MAX_TASKS
        and not _is_verify_task(tasks[-1]["title"], tasks[-1]["detail"], [])
    ):
        tasks.append(_verification_task(shape_contract, goal))
    return tasks


def _ensure_minimum_tasks(
    tasks: list[dict[str, Any]],
    goal: str,
    shape_contract: dict[str, str],
) -> list[dict[str, Any]]:
    """Fill a short draft from the user's own list, not a hardcoded catch-all.

    When the user listed several deliverables and the planner returned fewer,
    those lines become the task titles. Otherwise keep a single usable step
    and append verification, or derive one implementation step from the goal's
    first line.
    """
    listed = _listed_goal_items(goal)
    if len(listed) >= _PLAN_MIN_TASKS and not _listed_items_covered(tasks, listed):
        return _tasks_from_listed_items(goal, shape_contract)
    if len(tasks) >= _PLAN_MIN_TASKS:
        return tasks
    if tasks:
        # One usable step and no enumerated list: keep it and append verification.
        return tasks + [_verification_task(shape_contract, goal)]
    # Nothing usable: derive the implementation brief from the goal itself.
    brief = (goal or "").strip()
    title = brief.splitlines()[0].strip()[:60] if brief else ""
    impl = {
        "id": new_id("task"),
        "title": title or "实现需求",
        "detail": brief[:2000],
        "status": "pending",
    }
    return [impl, _verification_task(shape_contract, goal)]


def generate_plan(llm: "LLM", goal: str, *, gathered: str = "") -> dict[str, Any]:
    """Return {plan_id, summary, shape_contract, tasks: [...]}.

    Accepts a draft only when each listed line has its own task title, or when
    an unlisted goal has at least two steps. A draft that merely has the right
    count is re-asked once, then replaced by those listed lines. Listed items
    are not merged just because they name the same file. An unlisted goal still
    gets a derived verification step instead of a hardcoded catch-all. A planner
    that never answers raises — it does not invent a plan.
    """
    from ...coherence import normalize_shape_contract

    data: dict[str, Any] = {}
    tasks: list[dict[str, Any]] = []
    summary = ""
    shape_contract: dict[str, str] = normalize_shape_contract(None)
    saw_response = False
    last_error: Optional[Exception] = None
    listed_goal = len(_listed_goal_items(goal)) >= _PLAN_MIN_TASKS
    for attempt in range(_PLAN_GENERATE_ATTEMPTS):
        retry_hint = _retry_hint(goal) if attempt else ""
        try:
            raw = llm.complete_text(_PLAN_SYSTEM, _plan_prompt(goal, gathered, retry_hint=retry_hint))
        except Exception as exc:
            last_error = exc
            break
        saw_response = True
        data = _parse_plan_json(raw)
        summary = _plan_summary(data, goal)
        shape_contract = normalize_shape_contract(data.get("shape_contract"))
        vc = str(shape_contract.get("verify_command") or "")
        if len(vc) > 120 or "powershell -Command" in vc:
            shape_contract["verify_command"] = ""
        parsed = _plan_tasks_from_data(data)
        # Same-file merging would hide listed deliverables behind one title.
        tasks = parsed if listed_goal else coalesce_layered_writes(parsed, shape_contract)
        if _plan_acceptable(tasks, goal):
            break

    if not saw_response and last_error is not None:
        raise last_error
    if not _plan_acceptable(tasks, goal):
        tasks = _ensure_minimum_tasks(tasks, goal, shape_contract)
    if not summary:
        summary = _plan_summary(data, goal)
    return {
        "plan_id": new_id("plan"),
        "summary": summary,
        "shape_contract": shape_contract,
        "tasks": tasks,
    }


def snapshot_plan_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deep-copy task dicts so later status mutations cannot rewrite queued SSE events."""
    import copy

    out: list[dict[str, Any]] = []
    for item in tasks:
        if isinstance(item, dict):
            out.append(copy.deepcopy(item))
    return out


def apply_confirmed_plan(
    plan: dict[str, Any],
    *,
    summary: str = "",
    tasks: Optional[list[Any]] = None,
) -> dict[str, Any]:
    """Merge UI-edited summary/tasks into the in-flight plan before execute."""
    if summary and str(summary).strip():
        plan["summary"] = str(summary).strip()
    if not isinstance(tasks, list) or not tasks:
        return plan
    original = [t for t in (plan.get("tasks") or []) if isinstance(t, dict)]
    out: list[dict[str, Any]] = []
    for i, item in enumerate(tasks[:8]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()
        if not title:
            continue
        orig = original[i] if i < len(original) else {}
        tid = str(item.get("id") or orig.get("id") or new_id("task")).strip()
        out.append(
            {
                "id": tid,
                "title": title,
                "detail": str(
                    item.get("detail")
                    or item.get("description")
                    or orig.get("detail")
                    or ""
                ).strip(),
                "status": "pending",
            }
        )
    if out:
        plan["tasks"] = out
    return plan


def format_plan_markdown(plan: dict[str, Any], *, awaiting_confirm: bool = False) -> str:
    from ...coherence import format_shape_contract_markdown, normalize_shape_contract

    lines = [f"## {plan.get('summary') or '计划'}", ""]
    contract = normalize_shape_contract(plan.get("shape_contract"))
    if any(contract.values()):
        lines.append(format_shape_contract_markdown(contract))
        lines.append("")
    for i, task in enumerate(plan.get("tasks") or [], 1):
        title = task.get("title") or f"步骤 {i}"
        detail = task.get("detail") or ""
        lines.append(f"{i}. **{title}**")
        if detail:
            lines.append(f"   {detail}")
    lines.append("")
    if awaiting_confirm:
        lines.append("_请在下方确认方案后执行，或取消。_")
    else:
        lines.append("_方案已取消，未执行。可切换到 Agent 模式后重试。_")
    return "\n".join(lines)

