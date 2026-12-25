"""Durable pins and the file ledger kept across compaction."""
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
    _USER_REQUEST_PIN_CHARS,
    _URL_RE,
    _RANGE_TRAILER_RE,
    _FILE_LEDGER_TOOLS,
    _READ_LEDGER_RECENT,
    _READ_LEDGER_COMPACT,
)

def _as_positive_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _clean_path(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    while "//" in text:
        text = text.replace("//", "/")
    return text


def _tool_args(tc: dict[str, Any]) -> dict[str, Any]:
    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
    raw = (fn or {}).get("arguments")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _ok_tool_result(text: str) -> bool:
    head = (text or "").lstrip()[:120].lower()
    return bool(head) and not head.startswith(("error", "failed", "traceback"))


def _merge_ranges(items: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(items):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _file_ledger(messages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Files already read or changed, keyed by path, with observed ranges.

    Built from the tool CALLS (which carry the path) and their results (which
    carry the exact line span). This survives cheap compaction because the
    read_file stub keeps its ``lines a-b of total`` trailer.
    """
    calls: list[tuple[str, str, str, dict[str, Any]]] = []
    results: dict[str, str] = {}
    for m in messages:
        for tc in m.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = str((fn or {}).get("name") or "")
            if name not in _FILE_LEDGER_TOOLS:
                continue
            args = _tool_args(tc)
            path = _clean_path(args.get("path"))
            if path:
                calls.append((str(tc.get("id") or ""), name, path, args))
        if m.get("role") == "tool" and str(m.get("name") or "") in _FILE_LEDGER_TOOLS:
            cid = str(m.get("tool_call_id") or "")
            if cid:
                results[cid] = _content_text(m)

    entries: dict[str, dict[str, Any]] = {}

    def entry(path: str) -> dict[str, Any]:
        return entries.setdefault(path, {"ranges": [], "total": 0, "action": ""})

    for cid, name, path, args in calls:
        if name == "read_file":
            item = entry(path)
            match = _RANGE_TRAILER_RE.search(results.get(cid, ""))
            if match:
                start, end, total = (int(x) for x in match.groups())
                item["ranges"].append((start, end))
                item["total"] = max(item["total"], total)
            else:
                offset = _as_positive_int(args.get("offset"), 1)
                limit = _as_positive_int(args.get("limit"), 0)
                if limit > 0:
                    item["ranges"].append((offset, offset + limit - 1))
            continue
        # Mutations and listings count only after a successful result; a call
        # that never completed must not claim the work was done.
        if not _ok_tool_result(results.get(cid, "")):
            continue
        item = entry(path)
        if name == "list_dir":
            item["action"] = item["action"] or "listed"
        elif name == "delete_file":
            item["action"] = "deleted"
        elif name == "str_replace":
            item["action"] = "edited"
        else:
            item["action"] = "written"
    return entries


def _parse_read_pins(lines: list[str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Parse the previous ``### Read coverage`` section back into entries."""
    entries: dict[str, dict[str, Any]] = {}
    compact: list[str] = []
    for raw in lines:
        line = str(raw or "").strip()
        if line.lower().startswith("also read"):
            compact.extend(re.findall(r"`([^`]+)`", line))
            continue
        match = re.match(r"^`([^`]+)`\s*:\s*(.*)$", line)
        if not match:
            continue
        path = _clean_path(match.group(1))
        if not path:
            continue
        detail = match.group(2)
        item = entries.setdefault(path, {"ranges": [], "total": 0, "action": ""})
        for rm in _RANGE_TRAILER_RE.finditer(detail):
            item["ranges"].append((int(rm.group(1)), int(rm.group(2))))
            item["total"] = max(item["total"], int(rm.group(3)))
        low = detail.lower()
        for action in ("written", "edited", "deleted", "listed"):
            if action in low:
                item["action"] = action
                break
    return entries, compact


def _dedupe(items: list[str], *, key_len: int = 160) -> list[str]:
    """Dedup clipped copies of the same fact (prior pins are shorter)."""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = (normalize_content_text(item) or str(item).strip())[:key_len]
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _keep_ends(items: list[str], limit: int) -> list[str]:
    """Keep the earliest commitments and the latest asks, not just the tail."""
    if len(items) <= limit:
        return items
    first = max(1, limit // 3)
    return items[:first] + items[-(limit - first) :]


def _render_read_ledger(
    entries: dict[str, dict[str, Any]], compact_paths: list[str]
) -> list[str]:
    paths = [path for path in entries if path]
    if not paths and not compact_paths:
        return []
    shown = paths[-_READ_LEDGER_RECENT:]
    older = paths[:-_READ_LEDGER_RECENT] + compact_paths
    older = _dedupe([p for p in older if p not in shown])[:_READ_LEDGER_COMPACT]
    lines: list[str] = []
    for path in shown:
        item = entries[path]
        bits: list[str] = []
        ranges = _merge_ranges(list(item.get("ranges") or []))
        if ranges:
            span = ", ".join(f"{start}-{end}" for start, end in ranges)
            total = f" of {item['total']}" if item.get("total") else ""
            bits.append(f"lines {span}{total}")
        action = str(item.get("action") or "")
        if action:
            bits.append(action)
        lines.append(f"- `{path}`: " + ("; ".join(bits) if bits else "read"))
    if older:
        lines.append("Also read: " + ", ".join(f"`{p}`" for p in older))
    return lines


def _pin_sections(text: str) -> dict[str, list[str]]:
    """Parse a previous pin block back into its titled bullet lists."""
    sections: dict[str, list[str]] = {}
    current = ""
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("### "):
            current = stripped[4:].strip()
            sections.setdefault(current, [])
            continue
        if stripped.startswith("- ") and current:
            bullet = stripped[2:].strip()
            if bullet:
                sections.setdefault(current, []).append(bullet)
    return sections


def extract_durable_pins(messages: list[dict[str, Any]], *, prior: str = "") -> str:
    """Lossless-ish facts that must survive even if the LLM summary is lossy.

    Everything the previous compaction pinned is merged back in. Rebuilding
    only from the new head silently dropped older user requests and the very
    files the model had already read — which is what made long sessions repeat
    their document-reading work after every compaction.
    """
    previous = _pin_sections(prior)
    users: list[str] = list(previous.get("User requests") or [])
    artifacts: list[str] = list(previous.get("Artifacts") or [])
    errors: list[str] = list(previous.get("Errors") or [])
    urls: list[str] = []
    seen_url: set[str] = set()

    def add_url(u: str) -> None:
        u = (u or "").rstrip(").,;]")
        if u and u not in seen_url and not u.lower().endswith(
            (".png", ".jpg", ".jpeg", ".gif", ".webp")
        ):
            seen_url.add(u)
            urls.append(u)

    for m in messages:
        role = m.get("role")
        text = _content_text(m)
        if role == "user" and text and not text.startswith(COMPACTION_MARK):
            clip = text.strip()
            if clip:
                users.append(clip[:_USER_REQUEST_PIN_CHARS])
        if role == "tool":
            name = str(m.get("name") or "tool")
            if text.lstrip().upper().startswith("ERROR"):
                errors.append(f"{name}: {text.strip()[:360]}")
            if name not in _FILE_LEDGER_TOOLS and name in {
                "browser_navigate",
                "browser_screenshot",
            }:
                artifacts.append(f"{name}: {text.strip()[:240]}")
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = str((fn or {}).get("name") or "")
            args = str((fn or {}).get("arguments") or "")
            if name and args and name not in _FILE_LEDGER_TOOLS:
                artifacts.append(f"{name}({args[:180]})")
        for u in _URL_RE.findall(text):
            add_url(u)

    if prior:
        for line in prior.splitlines():
            for u in _URL_RE.findall(line):
                add_url(u)

    prior_reads, compact_paths = _parse_read_pins(
        previous.get("Read coverage") or []
    )
    reads = dict(prior_reads)
    for path, item in _file_ledger(messages).items():
        old = reads.pop(path, None)
        if old:
            item = {
                "ranges": list(old.get("ranges") or [])
                + list(item.get("ranges") or []),
                "total": max(int(old.get("total") or 0), int(item.get("total") or 0)),
                "action": item.get("action") or old.get("action") or "",
            }
        reads[path] = item
    read_lines = _render_read_ledger(reads, compact_paths)

    users = _keep_ends(_dedupe(users), 10)
    artifacts = _keep_ends(_dedupe(artifacts), 12)
    urls = _keep_ends(_dedupe(urls), 12)
    errors = _keep_ends(_dedupe(errors), 8)

    lines = [_PIN_MARK]
    if users:
        lines.append("### User requests")
        for u in users:
            lines.append(f"- {u.replace(chr(10), ' / ')[:_USER_REQUEST_PIN_CHARS]}")
    if read_lines:
        lines.append("### Read coverage")
        lines.extend(read_lines)
    if artifacts:
        lines.append("### Artifacts")
        for a in artifacts:
            lines.append(f"- {a.replace(chr(10), ' ')[:220]}")
    if urls:
        lines.append("### URLs")
        for u in urls:
            lines.append(f"- {u}")
    if errors:
        lines.append("### Errors")
        for e in errors:
            lines.append(f"- {e.replace(chr(10), ' ')[:220]}")
    return "\n".join(lines) if len(lines) > 1 else ""

