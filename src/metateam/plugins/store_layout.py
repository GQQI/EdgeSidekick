"""Plugin paths, tenant state, and installed-plugin lookup."""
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


MAX_PACKAGE_BYTES = 10_000_000
MAX_UNPACKED_BYTES = 40_000_000
RUNNER = Path(__file__).resolve().parent / "runner.py"
_ENV_PASSTHROUGH = (
    "PATH",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "PYTHONPATH",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "all_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
)

_lock = threading.RLock()


class PluginError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class InstalledPlugin:
    manifest: Manifest
    path: Path
    state: dict[str, Any]

    @property
    def id(self) -> str:
        return self.manifest.id

    @property
    def enabled(self) -> bool:
        return bool(self.state.get("enabled", True))

    @property
    def active_version(self) -> str:
        return str(
            self.state.get("active_version")
            or self.state.get("version")
            or self.manifest.version
            or ""
        )


# ── paths & state ─────────────────────────────────────────────────────────


def _public(name: str):
    """Look up a name on the facade so tests can patch ``metateam.plugins.store``."""
    from metateam.plugins import store as facade

    return getattr(facade, name)


def packages_dir(user_id: Optional[str] = None) -> Path:
    current = _public("packages_dir")
    if current is not packages_dir:
        return current(user_id)
    p = _public("tenant_dir")(user_id) / "plugins"
    p.mkdir(parents=True, exist_ok=True)
    return p


def state_path(user_id: Optional[str] = None) -> Path:
    return _public("tenant_dir")(user_id) / "plugins.json"


def load_state(user_id: Optional[str] = None) -> dict[str, Any]:
    path = state_path(user_id)
    if not path.is_file():
        return {"plugins": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"plugins": {}}
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), dict):
        return {"plugins": {}}
    return data


def save_state(state: dict[str, Any], user_id: Optional[str] = None) -> None:
    path = state_path(user_id)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _entry(state: dict[str, Any], plugin_id: str) -> dict[str, Any]:
    return state.setdefault("plugins", {}).setdefault(plugin_id, {})


def version_slug(version: str) -> str:
    """Filesystem-safe directory name for a semver-like string."""
    raw = str(version or "").strip() or "0.0.0"
    cleaned = re.sub(r"[^\w.\-+]", "_", raw)
    return cleaned[:64] or "0.0.0"


def plugin_home(plugin_id: str, user_id: Optional[str] = None) -> Path:
    return packages_dir(user_id) / plugin_id


def state_dir_for(plugin: InstalledPlugin) -> Path:
    """Data directory beside the versioned package, so upgrades keep memory."""
    path = plugin.path.resolve()
    home = path.parent.parent if path.parent.name == "versions" else path
    state = home / "state"
    state.mkdir(parents=True, exist_ok=True)
    return state


def version_dir(plugin_id: str, version: str, user_id: Optional[str] = None) -> Path:
    return plugin_home(plugin_id, user_id) / "versions" / version_slug(version)


def _legacy_flat_package(home: Path) -> bool:
    return (home / MANIFEST_FILE).is_file() and not (home / "versions").is_dir()


def _migrate_legacy_flat(plugin_id: str, user_id: Optional[str] = None) -> None:
    """Move ``plugins/<id>/*`` into ``plugins/<id>/versions/<ver>/`` once."""
    home = plugin_home(plugin_id, user_id)
    if not _legacy_flat_package(home):
        return
    try:
        manifest = load_manifest(home)
    except ManifestError:
        return
    ver = manifest.version or "0.0.0"
    dest = version_dir(plugin_id, ver, user_id)
    if dest.exists():
        return
    staging = Path(tempfile.mkdtemp(prefix=f".migrate-{plugin_id}-", dir=packages_dir(user_id)))
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Move everything except versions/ into the version folder.
        dest.mkdir(parents=True, exist_ok=True)
        for child in list(home.iterdir()):
            if child.name in {"versions"} or child.name.startswith("."):
                continue
            os.replace(str(child), str(dest / child.name))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    with _lock:
        state = load_state(user_id)
        entry = _entry(state, plugin_id)
        entry["active_version"] = ver
        entry["version"] = ver
        versions = entry.setdefault("versions", {})
        if not isinstance(versions, dict):
            versions = {}
            entry["versions"] = versions
        versions.setdefault(
            ver,
            {
                "source": entry.get("source") or "migrated",
                "origin": entry.get("origin") or "",
                "author": manifest.author,
                "package_source": manifest.source,
                "installed_at": entry.get("installed_at") or time.time(),
                "updated_at": entry.get("updated_at") or time.time(),
            },
        )
        save_state(state, user_id)


def _resolve_active_path(
    plugin_id: str,
    entry: dict[str, Any],
    user_id: Optional[str] = None,
) -> tuple[Path, str] | None:
    """Return (package_dir, active_version) for the installed plugin."""
    home = plugin_home(plugin_id, user_id)
    if not home.exists():
        return None
    if _legacy_flat_package(home):
        _migrate_legacy_flat(plugin_id, user_id)
    versions_root = home / "versions"
    active = str(entry.get("active_version") or entry.get("version") or "").strip()
    if active:
        path = version_dir(plugin_id, active, user_id)
        if (path / MANIFEST_FILE).is_file():
            return path, active
    if versions_root.is_dir():
        candidates = sorted(
            (p for p in versions_root.iterdir() if p.is_dir() and (p / MANIFEST_FILE).is_file()),
            key=lambda p: p.name,
        )
        if candidates:
            path = candidates[-1]
            return path, path.name
    if (home / MANIFEST_FILE).is_file():
        try:
            ver = load_manifest(home).version
        except ManifestError:
            ver = "0.0.0"
        return home, ver
    return None


def is_managed_package_path(path: Path, user_id: Optional[str] = None) -> bool:
    """True when ``path`` lives under the installed-packages directory."""
    try:
        root = packages_dir(user_id).resolve()
        target = Path(path).resolve()
    except OSError:
        return False
    return target == root or root in target.parents


def _package_stamp(path: Path) -> float:
    try:
        return float((path / MANIFEST_FILE).stat().st_mtime)
    except OSError:
        return time.time()


def reconcile_installed(
    user_id: Optional[str] = None,
    *,
    state: Optional[dict[str, Any]] = None,
) -> list[str]:
    """Adopt package directories that are on disk but missing from ``plugins.json``.

    Packages can arrive by copying a folder, by restoring a backup, or because
    an agent wrote the tenant directory directly. Without reconciliation those
    files are invisible: ``get_installed()`` reports "not installed" even
    though the package is present. Only valid manifests are adopted, and an
    existing state entry is never overwritten.
    """
    with _lock:
        current = state if isinstance(state, dict) else load_state(user_id)
        plugins = current.setdefault("plugins", {})
        if not isinstance(plugins, dict):
            plugins = {}
            current["plugins"] = plugins
        adopted: list[str] = []
        root = packages_dir(user_id)
        for home in sorted(root.iterdir()):
            if not home.is_dir() or home.name.startswith("."):
                continue
            pid = home.name
            if pid in plugins:
                continue
            resolved = _resolve_active_path(pid, {}, user_id)
            if not resolved:
                continue
            path, active = resolved
            try:
                manifest = load_manifest(path)
            except ManifestError:
                continue
            # A package directory is addressed by its manifest id; adopting a
            # mismatched folder would make version paths point at the wrong id.
            if manifest.id != pid or not validate_package(path).ok:
                continue
            stamp = _package_stamp(path)
            plugins[pid] = {
                "enabled": True,
                "active_version": manifest.version or active,
                "version": manifest.version or active,
                "source": "adopted",
                "origin": str(path),
                "installed_at": stamp,
                "updated_at": stamp,
                "credentials": {},
                "versions": {
                    manifest.version: {
                        "source": "adopted",
                        "origin": str(path),
                        "author": manifest.author,
                        "package_source": manifest.source,
                        "installed_at": stamp,
                        "updated_at": stamp,
                    }
                },
            }
            adopted.append(pid)
        if adopted:
            save_state(current, user_id)
        return adopted


def list_version_records(
    plugin_id: str,
    user_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Public version rows for API/UI (active flagged)."""
    reconcile_installed(user_id)
    state = load_state(user_id)
    entry = state.get("plugins", {}).get(plugin_id)
    if not isinstance(entry, dict):
        return []
    resolved = _resolve_active_path(plugin_id, entry, user_id)
    if not resolved:
        return []
    _path, active = resolved
    versions_meta = entry.get("versions") if isinstance(entry.get("versions"), dict) else {}
    home = plugin_home(plugin_id, user_id)
    versions_root = home / "versions"
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    dirs: list[Path] = []
    if versions_root.is_dir():
        dirs = [p for p in versions_root.iterdir() if p.is_dir() and (p / MANIFEST_FILE).is_file()]
    elif (home / MANIFEST_FILE).is_file():
        dirs = [home]
    for path in sorted(dirs, key=lambda p: p.name):
        try:
            manifest = load_manifest(path)
        except ManifestError:
            continue
        ver = manifest.version
        key = version_slug(ver)
        if key in seen:
            continue
        seen.add(key)
        meta = versions_meta.get(ver) or versions_meta.get(key) or {}
        if not isinstance(meta, dict):
            meta = {}
        rows.append(
            {
                "version": ver,
                "active": version_slug(ver) == version_slug(active) or ver == active,
                "author": manifest.author or str(meta.get("author") or ""),
                "package_source": manifest.source or str(meta.get("package_source") or ""),
                "source": str(meta.get("source") or entry.get("source") or ""),
                "origin": str(meta.get("origin") or entry.get("origin") or ""),
                "installed_at": meta.get("installed_at") or entry.get("installed_at"),
                "updated_at": meta.get("updated_at") or entry.get("updated_at"),
            }
        )
    return rows


def list_installed(user_id: Optional[str] = None) -> list[InstalledPlugin]:
    reconcile_installed(user_id)
    state = load_state(user_id)
    out: list[InstalledPlugin] = []
    for pid, entry in sorted(state.get("plugins", {}).items()):
        if not isinstance(entry, dict):
            continue
        resolved = _resolve_active_path(pid, entry, user_id)
        if not resolved:
            continue
        path, active = resolved
        try:
            manifest = load_manifest(path)
        except ManifestError:
            continue
        # Keep entry mirrors fresh for callers that read version/source.
        merged = dict(entry)
        merged["active_version"] = active
        merged["version"] = manifest.version
        out.append(InstalledPlugin(manifest, path, merged))
    return out


def get_installed(plugin_id: str, user_id: Optional[str] = None) -> InstalledPlugin:
    for plugin in list_installed(user_id):
        if plugin.id == plugin_id:
            return plugin
    raise PluginError(f"插件 {plugin_id} 未安装", 404)


# ── plugin categories (user overrides + category management) ─────────────

DEFAULT_CATEGORY = "其他"


def _clean_category(name: Any) -> str:
    return str(name or "").strip()[:40]


def _category_lists(state: dict[str, Any]) -> tuple[dict[str, str], set[str], list[str]]:
    raw_renames = state.get("category_renames")
    renames = {
        str(k): str(v)
        for k, v in (raw_renames.items() if isinstance(raw_renames, dict) else [])
        if str(k).strip() and str(v).strip()
    }
    hidden = {
        str(x)
        for x in (state.get("category_hidden") if isinstance(state.get("category_hidden"), list) else [])
        if str(x).strip()
    }
    custom = [
        str(x)
        for x in (state.get("categories") if isinstance(state.get("categories"), list) else [])
        if str(x).strip()
    ]
    return renames, hidden, custom


def effective_category(
    raw: Any,
    state: Optional[dict[str, Any]] = None,
    user_id: Optional[str] = None,
) -> str:
    """Resolve a manifest/override category through user renames and deletions."""
    current = state if isinstance(state, dict) else load_state(user_id)
    renames, hidden, _custom = _category_lists(current)
    value = _clean_category(raw) or DEFAULT_CATEGORY
    seen: set[str] = set()
    while value in renames and value not in seen:
        seen.add(value)
        value = _clean_category(renames[value]) or DEFAULT_CATEGORY
    if value in hidden:
        return DEFAULT_CATEGORY
    return value


def list_categories(base: Optional[list[str]] = None, user_id: Optional[str] = None) -> list[str]:
    """All visible category names: effective base names + user categories."""
    state = load_state(user_id)
    _renames, _hidden, custom = _category_lists(state)
    names: set[str] = set()
    for raw in list(base or []) + custom:
        clean = _clean_category(raw)
        if not clean:
            continue
        names.add(effective_category(clean, state))
    names.add(DEFAULT_CATEGORY)
    ordered = sorted(n for n in names if n != DEFAULT_CATEGORY)
    ordered.append(DEFAULT_CATEGORY)
    return ordered


def set_plugin_category(
    plugin_id: str,
    category: str,
    user_id: Optional[str] = None,
) -> InstalledPlugin:
    clean = _clean_category(category)
    if not clean:
        raise PluginError("分类名称不能为空")
    with _lock:
        get_installed(plugin_id, user_id)
        state = load_state(user_id)
        clean = effective_category(clean, state)
        if clean in {
            _clean_category(x)
            for x in (state.get("category_hidden") if isinstance(state.get("category_hidden"), list) else [])
        }:
            clean = DEFAULT_CATEGORY
        entry = _entry(state, plugin_id)
        entry["category"] = clean
        renames, hidden, custom = _category_lists(state)
        # Assigning a plugin to a category makes that category visible again.
        if clean in hidden:
            state["category_hidden"] = [h for h in hidden if h != clean]
        if clean in renames:
            renames.pop(clean, None)
            state["category_renames"] = renames
        if clean not in custom:
            custom.append(clean)
        state["categories"] = custom
        save_state(state, user_id)
    return get_installed(plugin_id, user_id)


def add_plugin_category(name: str, user_id: Optional[str] = None) -> str:
    clean = _clean_category(name)
    if not clean:
        raise PluginError("分类名称不能为空")
    with _lock:
        state = load_state(user_id)
        renames, hidden, custom = _category_lists(state)
        clean = _clean_category(effective_category(clean, state))
        if clean in hidden:
            state["category_hidden"] = [h for h in hidden if h != clean]
        if clean in renames:
            renames.pop(clean, None)
            state["category_renames"] = renames
        if clean not in custom:
            custom.append(clean)
        state["categories"] = custom
        save_state(state, user_id)
    return clean


def rename_plugin_category(
    old_name: str,
    new_name: str,
    user_id: Optional[str] = None,
) -> str:
    old = _clean_category(old_name)
    new = _clean_category(new_name)
    if not old or not new:
        raise PluginError("分类名称不能为空")
    if old == DEFAULT_CATEGORY:
        raise PluginError("默认分类不能重命名")
    if old == new:
        return new
    with _lock:
        state = load_state(user_id)
        renames, hidden, custom = _category_lists(state)
        for key, value in list(renames.items()):
            if value == old:
                renames[key] = new
        renames[old] = new
        renames.pop(new, None)
        hidden.discard(new)
        custom = [new if c == old else c for c in custom]
        if new not in custom:
            custom.append(new)
        plugins = state.get("plugins")
        if isinstance(plugins, dict):
            for entry in plugins.values():
                if isinstance(entry, dict) and _clean_category(entry.get("category")) == old:
                    entry["category"] = new
        state["category_renames"] = renames
        state["category_hidden"] = sorted(hidden)
        state["categories"] = custom
        save_state(state, user_id)
    return new


def delete_plugin_category(name: str, user_id: Optional[str] = None) -> str:
    clean = _clean_category(name)
    if not clean:
        raise PluginError("分类名称不能为空")
    if clean == DEFAULT_CATEGORY:
        raise PluginError("默认分类不能删除")
    with _lock:
        state = load_state(user_id)
        renames, hidden, custom = _category_lists(state)
        for key, value in list(renames.items()):
            if value == clean:
                hidden.add(key)
                renames.pop(key, None)
        hidden.add(clean)
        custom = [c for c in custom if c != clean]
        plugins = state.get("plugins")
        if isinstance(plugins, dict):
            for entry in plugins.values():
                if isinstance(entry, dict) and _clean_category(entry.get("category")) == clean:
                    entry["category"] = DEFAULT_CATEGORY
        state["category_renames"] = renames
        state["category_hidden"] = sorted(hidden)
        state["categories"] = custom
        save_state(state, user_id)
    return clean


# ── install / uninstall ──────────────────────────────────────────────────

