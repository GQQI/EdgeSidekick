"""Encrypted plugin credential storage."""
from __future__ import annotations

import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from ..services.secret_store import decrypt_secret, encrypt_secret
from ..services.tenant_context import get_user_id, tenant_dir
from .manifest import MANIFEST_FILE, Manifest, ManifestError, load_manifest
from .validation import validate_package

from .store_layout import (
    _lock,
    PluginError,
    InstalledPlugin,
    load_state,
    save_state,
    _entry,
    get_installed,
)

def set_credentials(
    plugin_id: str,
    values: dict[str, Any],
    *,
    clear: Optional[list[str]] = None,
    user_id: Optional[str] = None,
) -> InstalledPlugin:
    """Merge credential values. An empty secret keeps the stored one; use ``clear`` to remove."""
    plugin = get_installed(plugin_id, user_id)
    with _lock:
        state = load_state(user_id)
        stored = _entry(state, plugin_id).setdefault("credentials", {})
        for name in clear or []:
            stored.pop(name, None)
        for name, raw in (values or {}).items():
            field = plugin.manifest.credential(name)
            if field is None:
                raise PluginError(f"未知凭据字段：{name}")
            value = str(raw if raw is not None else "").strip()
            if field.type == "secret":
                if value:
                    stored[name] = encrypt_secret(value)
                continue
            if field.type == "select" and value and value not in {o["value"] for o in field.options}:
                raise PluginError(f"「{field.label}」的取值无效")
            if value:
                stored[name] = value
            else:
                stored.pop(name, None)
        save_state(state, user_id)
    return get_installed(plugin_id, user_id)


def credentials_for(plugin: InstalledPlugin) -> dict[str, str]:
    stored = plugin.state.get("credentials") or {}
    out: dict[str, str] = {}
    for field in plugin.manifest.credentials:
        raw = str(stored.get(field.name) or "")
        value = decrypt_secret(raw) if field.type == "secret" else raw
        out[field.name] = value or field.default
    return out


def credential_status(plugin: InstalledPlugin) -> dict[str, Any]:
    stored = plugin.state.get("credentials") or {}
    fields: dict[str, Any] = {}
    missing: list[str] = []
    for field in plugin.manifest.credentials:
        raw = str(stored.get(field.name) or "")
        has = bool(raw) or bool(field.default)
        info: dict[str, Any] = {"set": bool(raw)}
        if field.type != "secret":
            info["value"] = raw
        fields[field.name] = info
        if field.required and not has:
            missing.append(field.name)
    return {"configured": not missing, "missing": missing, "fields": fields}


