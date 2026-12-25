"""Account-level UI / runtime preferences (not model or workspace)."""

from __future__ import annotations

import json
import os
from typing import Any

from .tenant_context import tenant_prefs_path

_DEFAULTS = {
    "auto_approve_tools": True,
    # Master chat binding for extensions (启用 ≠ 绑定).
    # Configured MCP servers / plugins stay installed; these gates whether
    # their tools are injected into agent chat turns.
    "mcp_in_chat": True,
    "plugins_in_chat": True,
    # What happens after the agent edits files:
    #   off    — no post-write check at all
    #   hint   — report leftover diagnostics, never block or auto-run tests
    #   strict — block the turn until type errors are fixed + auto verify_run
    "code_verify_mode": "hint",
    # Per-workspace override of the mode above: {workspace_key: mode}.
    "code_verify_mode_by_workspace": {},
    "systemone_url": "",
    "systemone_model": "",
    "systemone_key": "",
    # Security policy (empty lists = permissive; configured rules narrow access).
    "security_deny_paths": [],
    "security_allow_write_paths": [],
    "security_deny_commands": [],
    "security_allow_commands": [],
    "security_audit_enabled": True,
    "security_redact_tool_output": True,
    # Automatic verification after edits.
    "auto_verify_tests": True,
    # Optional OpenAI-compatible embeddings endpoint for semantic code search.
    # Empty base_url falls back to the built-in local hashed embeddings.
    "embedding_enabled": True,
    "embedding_base_url": "",
    "embedding_model": "",
    "embedding_api_key": "",
}

_CODE_VERIFY_MODES = ("off", "hint", "strict")

_SYSTEMONE_KEYS = ("systemone_url", "systemone_model", "systemone_key")
_LIST_KEYS = (
    "security_deny_paths",
    "security_allow_write_paths",
    "security_deny_commands",
    "security_allow_commands",
)
_EMBEDDING_KEYS = ("embedding_base_url", "embedding_model", "embedding_api_key")


def load_app_prefs() -> dict[str, Any]:
    path = tenant_prefs_path()
    data: dict[str, Any] = dict(_DEFAULTS)
    existed = path.exists()
    if existed:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update(raw)
        except Exception:
            pass
    # Allow-all ON by default. Missing key stays on.
    data["auto_approve_tools"] = bool(data.get("auto_approve_tools", True))
    data["mcp_in_chat"] = bool(data.get("mcp_in_chat", True))
    data["plugins_in_chat"] = bool(data.get("plugins_in_chat", True))
    data["code_verify_mode"] = _clean_verify_mode(data.get("code_verify_mode"))
    for key in _SYSTEMONE_KEYS:
        data[key] = str(data.get(key) or "").strip()
    for key in _LIST_KEYS:
        raw = data.get(key)
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.splitlines() if x.strip()]
        data[key] = [str(x).strip() for x in (raw or []) if str(x).strip()] if isinstance(raw, (list, tuple)) else []
    for key in ("security_audit_enabled", "security_redact_tool_output", "auto_verify_tests", "embedding_enabled"):
        data[key] = bool(data.get(key, True))
    for key in _EMBEDDING_KEYS:
        data[key] = str(data.get(key) or "").strip()
    if not existed:
        # First launch after install: write defaults so UI/settings match code.
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass
    return data


def save_app_prefs(patch: dict[str, Any] | None = None) -> dict[str, Any]:
    current = load_app_prefs()
    if patch:
        if "auto_approve_tools" in patch:
            current["auto_approve_tools"] = bool(patch.get("auto_approve_tools"))
        if "mcp_in_chat" in patch:
            current["mcp_in_chat"] = bool(patch.get("mcp_in_chat"))
        if "plugins_in_chat" in patch:
            current["plugins_in_chat"] = bool(patch.get("plugins_in_chat"))
        if "code_verify_mode" in patch:
            mode = _clean_verify_mode(patch.get("code_verify_mode"))
            key = _workspace_key()
            modes = _workspace_modes(current)
            if str(patch.get("code_verify_scope") or "account").strip().lower() == "workspace" and key:
                modes[key] = mode
                current["code_verify_mode_by_workspace"] = modes
            else:
                current["code_verify_mode"] = mode
                if key and key in modes:
                    modes.pop(key, None)
                    current["code_verify_mode_by_workspace"] = modes
        for key in _SYSTEMONE_KEYS:
            if key in patch:
                current[key] = str(patch.get(key) or "").strip()
        for key in _LIST_KEYS:
            if key in patch:
                raw = patch.get(key)
                if isinstance(raw, str):
                    raw = [x.strip() for x in raw.splitlines() if x.strip()]
                current[key] = (
                    [str(x).strip() for x in (raw or []) if str(x).strip()]
                    if isinstance(raw, (list, tuple))
                    else []
                )
        for key in ("security_audit_enabled", "security_redact_tool_output", "auto_verify_tests", "embedding_enabled"):
            if key in patch:
                current[key] = bool(patch.get(key))
        for key in _EMBEDDING_KEYS:
            if key in patch:
                current[key] = str(patch.get(key) or "").strip()
        # Selecting a verify mode ("hint" or "strict") automatically turns on
        # post-write verification so the agent checks its own edits.
        chosen = str(patch.get("code_verify_mode") or "").strip().lower()
        if patch.get("auto_verify_tests") is not False and (
            chosen in ("hint", "strict") or current.get("code_verify_mode") in ("hint", "strict")
        ):
            current["auto_verify_tests"] = True
    path = tenant_prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current


def auto_approve_tools() -> bool:
    return bool(load_app_prefs().get("auto_approve_tools"))


def set_auto_approve_tools(enabled: bool) -> bool:
    return bool(save_app_prefs({"auto_approve_tools": bool(enabled)}).get("auto_approve_tools"))


def mcp_in_chat() -> bool:
    return bool(load_app_prefs().get("mcp_in_chat", True))


def plugins_in_chat() -> bool:
    return bool(load_app_prefs().get("plugins_in_chat", True))


def _clean_verify_mode(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    return value if value in _CODE_VERIFY_MODES else "hint"


def _workspace_key() -> str:
    """Stable id of the active workspace folder, or "" when none is open."""
    try:
        from .tenant_context import tenant_saved_workspace_path, workspace_settings_key

        path = tenant_saved_workspace_path()
        return workspace_settings_key(path) if path else ""
    except Exception:
        return ""


def _workspace_modes(data: dict[str, Any]) -> dict[str, str]:
    raw = data.get("code_verify_mode_by_workspace")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        mode = str(value or "").strip().lower()
        if str(key) and mode in _CODE_VERIFY_MODES:
            out[str(key)] = mode
    return out


def code_verify_mode() -> str:
    """off / hint / strict — how much the agent must verify after editing files.

    A workspace override wins over the account default, so one project can stay
    strict while the rest of the account only reports.
    """
    data = load_app_prefs()
    key = _workspace_key()
    if key:
        override = _workspace_modes(data).get(key)
        if override:
            return override
    return _clean_verify_mode(data.get("code_verify_mode"))


def code_verify_scope() -> str:
    """Which level the effective mode comes from: workspace or account."""
    key = _workspace_key()
    return "workspace" if key and key in _workspace_modes(load_app_prefs()) else "account"



def security_redact_tool_output() -> bool:
    return bool(load_app_prefs().get("security_redact_tool_output", True))


def auto_verify_tests() -> bool:
    value = os.environ.get("SIDEKICK_AUTO_VERIFY_TESTS", "").strip().lower()
    if value in {"0", "false", "off", "no"}:
        return False
    if value in {"1", "true", "on", "yes"}:
        return True
    # Any active post-write verify mode implies automatic verification.
    if code_verify_mode() != "off":
        return True
    return bool(load_app_prefs().get("auto_verify_tests", True))
