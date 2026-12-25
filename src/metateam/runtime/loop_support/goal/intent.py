"""Tool-id mention resolution over prose.

Natural-language intent decisions (is this a greeting? does the reply promise
a tool call? is the turn finished?) are made by the LLM judges, not by
hardcoded phrase tables. This module keeps only structural helpers: detecting
prefixed tool ids (plugin_/mcp_/skill_/builtin_), mapping display names to
installed tools, and normalising probe text.
"""

from __future__ import annotations

import re
from typing import Any

_TOOL_ID_TOKEN = r"(?:plugin_|mcp_|skill_|builtin_)[A-Za-z0-9][A-Za-z0-9_.-]{2,}"

_NAMED_TOOL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(" + _TOOL_ID_TOKEN + r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)


def extract_named_tool_ids(text: str) -> list[str]:
    """Return plugin_*/mcp_*/skill_*/builtin_* ids mentioned in prose.

    Order-preserving, de-duplicated. Used to validate intent against the
    live tool schema (generic — not product-specific).
    """
    seen: set[str] = set()
    out: list[str] = []
    for match in _NAMED_TOOL_RE.finditer(text or ""):
        name = match.group(1)
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def tool_leaf_aliases(
    full_name: str,
    *,
    known_plugin_ids: list[str] | set[str] | frozenset[str] | None = None,
) -> list[str]:
    """Short aliases for a registry tool id (generic over plugin_/mcp_/skill_).

    ``plugin_offline_docker_generate_dockerfile`` → also
    ``generate_dockerfile``. Used so prose can name the manifest tool leaf
    without the session prefix. Never invents names outside the full id.
    """
    name = str(full_name or "").strip()
    if not name:
        return []
    out: list[str] = [name]
    low = name.lower()
    body = ""
    if low.startswith("plugin_"):
        body = name[7:]
    elif low.startswith("mcp_"):
        body = name[4:]
    elif low.startswith("skill_"):
        body = name[6:]
    elif low.startswith("builtin_"):
        body = name[8:]
    if not body:
        return out
    known = sorted(
        {
            str(x).strip().replace("-", "_").lower()
            for x in (known_plugin_ids or [])
            if str(x).strip()
        },
        key=len,
        reverse=True,
    )
    stripped = False
    body_low = body.lower()
    for kid in known:
        prefix = kid + "_"
        if body_low == kid:
            stripped = True
            break
        if body_low.startswith(prefix):
            leaf = body[len(prefix) :]
            if leaf and leaf.lower() not in {a.lower() for a in out}:
                out.append(leaf)
            stripped = True
            break
    if not stripped and "_" in body:
        # Fallback: drop the first path segment (source id guess).
        leaf = body.split("_", 1)[1]
        if leaf and leaf.lower() not in {a.lower() for a in out}:
            out.append(leaf)
    return out


def resolve_mentioned_tools(
    text: str,
    known_tool_names: set[str] | frozenset[str] | list[str] | None = None,
    *,
    known_plugin_ids: list[str] | set[str] | frozenset[str] | None = None,
) -> list[str]:
    """Tool ids named in prose that exist in the current schema/registry.

    Prefers prefixed ids (plugin_/mcp_/skill_/builtin_), then any exact
    known_tool_names hit, then short leaf aliases derived from those names.
    Never invents names outside the provided registry.
    """
    raw = text or ""
    known = {str(n) for n in (known_tool_names or []) if str(n).strip()}
    known_lower = {n.lower(): n for n in known}
    found: list[str] = []
    seen: set[str] = set()

    for name in extract_named_tool_ids(raw):
        key = name.lower()
        if key in seen:
            continue
        # Prefixed ids are candidates; if a registry is provided, require membership.
        if known and key not in known_lower:
            continue
        seen.add(key)
        found.append(known_lower.get(key, name))

    if known:
        # Exact registry names as whole tokens.
        for key, canon in known_lower.items():
            if key in seen:
                continue
            if re.search(
                r"(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])",
                raw,
                re.IGNORECASE,
            ):
                seen.add(key)
                found.append(canon)
        # Leaf aliases: prose says generate_dockerfile → full plugin_* id.
        # Prefer unique leaves; if several tools share a leaf, include all
        # matches so schema pinning can surface them without guessing one.
        leaf_map: dict[str, list[str]] = {}
        for canon in known:
            for alias in tool_leaf_aliases(canon, known_plugin_ids=known_plugin_ids):
                if alias.lower() == canon.lower():
                    continue
                leaf_map.setdefault(alias.lower(), []).append(canon)
        for leaf, canons in leaf_map.items():
            if not re.search(
                r"(?<![A-Za-z0-9_])" + re.escape(leaf) + r"(?![A-Za-z0-9_])",
                raw,
                re.IGNORECASE,
            ):
                continue
            for canon in canons:
                key = canon.lower()
                if key in seen:
                    continue
                seen.add(key)
                found.append(canon)
    return found


def intent_probe_text(content: str | None = None, reasoning: str | None = None) -> str:
    """Text used for tool-intent detection.

    Reasoning models often put the plan in `reasoning` and leave `content`
    empty (or duplicate the same plan into both). Probe both, de-duplicated.
    """
    parts: list[str] = []
    seen: set[str] = set()
    for piece in (content, reasoning):
        raw = (piece or "").strip()
        if not raw:
            continue
        key = raw.casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(raw)
    joined = "\n".join(parts).strip()
    return joined[:1200] if len(joined) > 1200 else joined


def resolve_display_named_plugin_tools(
    text: str,
    plugin_summaries: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Map human plugin display names/ids in prose to installed tool ids.

    Generic over the plugin registry (manifest `name` / `id` / tool names).
    Never hardcodes a product brand.
    """
    raw = text or ""
    if not raw or not plugin_summaries:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for plugin in plugin_summaries:
        if not isinstance(plugin, dict):
            continue
        labels = [
            str(plugin.get("name") or "").strip(),
            str(plugin.get("id") or "").strip(),
        ]
        labels = [x for x in labels if x]
        if not labels:
            continue
        hit = False
        for label in labels:
            if re.search(
                r"(?<![A-Za-z0-9_])" + re.escape(label) + r"(?![A-Za-z0-9_])",
                raw,
                re.IGNORECASE,
            ):
                hit = True
                break
        if not hit:
            continue
        for tool in plugin.get("tools") or []:
            if isinstance(tool, dict):
                name = str(tool.get("name") or "").strip()
            else:
                name = str(tool or "").strip()
            if not name:
                continue
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            found.append(name)
    return found


def tool_intent_unavailable_message(
    text: str,
    known_tool_names: set[str] | frozenset[str] | list[str] | None = None,
    plugin_summaries: list[dict[str, Any]] | None = None,
) -> str | None:
    """Explain when the model named a concrete tool absent from this schema.

    Only structural signals are used (prefixed tool ids or installed plugin
    display names); natural-language intent itself is decided by the LLM judge.
    """
    named = extract_named_tool_ids(text or "")
    mapped = resolve_display_named_plugin_tools(text or "", plugin_summaries)
    known_list = [str(n) for n in (known_tool_names or []) if str(n).strip()]
    known = {n.lower() for n in known_list}
    plugin_tools_in_schema = [n for n in known_list if n.lower().startswith("plugin_")]

    if named:
        if known:
            missing = [n for n in named if n.lower() not in known]
            if not missing:
                return None
            shown = ", ".join(missing[:6])
            return (
                f"当前会话的工具列表中没有这些工具：{shown}。"
                "请在设置中启用对应插件/MCP，并确认已加入本会话后再试。"
            )
        shown = ", ".join(named[:6])
        return (
            f"当前会话没有可用工具，无法调用：{shown}。"
            "请确认 plugins_in_chat / mcp_in_chat 已开启，且工具已注册到本会话。"
        )

    if mapped and known and not plugin_tools_in_schema:
        missing = [n for n in mapped if n.lower() not in known]
        if missing:
            shown = ", ".join(missing[:6])
            return (
                f"当前会话未注入对应插件工具（例如 {shown}）。"
                "请确认插件已安装、凭据已配置，且 plugins_in_chat 已开启并绑定到本会话。"
            )
    return None
