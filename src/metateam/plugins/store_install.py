"""Install, activate, and remove plugin packages."""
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
    MAX_PACKAGE_BYTES,
    MAX_UNPACKED_BYTES,
    _lock,
    PluginError,
    InstalledPlugin,
    packages_dir,
    load_state,
    save_state,
    _entry,
    version_slug,
    plugin_home,
    version_dir,
    _legacy_flat_package,
    _migrate_legacy_flat,
    list_version_records,
    get_installed,
)

def _find_package_root(folder: Path) -> Path:
    if (folder / MANIFEST_FILE).is_file():
        return folder
    children = [c for c in folder.iterdir() if c.is_dir() and not c.name.startswith(("__MACOSX", "."))]
    if len(children) == 1 and (children[0] / MANIFEST_FILE).is_file():
        return children[0]
    raise PluginError("压缩包里找不到 manifest.json（应位于根目录或唯一的顶层文件夹内）")


def _safe_extract(raw: bytes, dest: Path) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise PluginError("不是有效的 zip 插件包") from exc
    total = 0
    root = dest.resolve()
    with zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            target = (dest / name).resolve()
            if root not in target.parents:
                raise PluginError(f"插件包包含非法路径：{info.filename}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise PluginError(f"插件包不能包含符号链接：{info.filename}")
            total += info.file_size
            if total > MAX_UNPACKED_BYTES:
                raise PluginError("插件包解压后过大（上限 40MB）")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def install_from_dir(
    source_dir: Path,
    *,
    source: str,
    user_id: Optional[str] = None,
    origin: str = "",
    expected_id: str = "",
    activate: bool = True,
) -> InstalledPlugin:
    """Install or replace one version of a plugin; other versions stay on disk.

    ``activate`` (default True) switches the active version to the package just
    installed. Pass False to stage a version without switching the running one.
    """
    report = validate_package(source_dir)
    if not report.ok or report.manifest is None:
        detail = "；".join(report.errors) or "插件清单无效"
        prefix = "插件清单无效" if report.manifest is None else "插件包校验失败"
        raise PluginError(f"{prefix}：{detail}")
    manifest = report.manifest
    if expected_id and manifest.id != expected_id:
        raise PluginError(f"插件包 id 是 {manifest.id}，与市场条目 {expected_id} 不一致")
    root = packages_dir(user_id)
    home = plugin_home(manifest.id, user_id)
    # Migrate legacy flat package before writing a new version beside it.
    if home.exists() and _legacy_flat_package(home):
        _migrate_legacy_flat(manifest.id, user_id)
    target = version_dir(manifest.id, manifest.version, user_id)
    with _lock:
        staging = Path(tempfile.mkdtemp(prefix=f".{manifest.id}-", dir=root))
        try:
            shutil.copytree(
                source_dir,
                staging / "pkg",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git", ".DS_Store"),
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if target.exists():
                backup = root / f".{manifest.id}-{version_slug(manifest.version)}.old-{int(time.time() * 1000)}"
                os.replace(target, backup)
            os.replace(staging / "pkg", target)
            if backup is not None:
                shutil.rmtree(backup, ignore_errors=True)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        state = load_state(user_id)
        entry = _entry(state, manifest.id)
        is_upgrade = bool(entry.get("installed_at"))
        now = time.time()
        versions = entry.setdefault("versions", {})
        if not isinstance(versions, dict):
            versions = {}
            entry["versions"] = versions
        prev_meta = versions.get(manifest.version) if isinstance(versions.get(manifest.version), dict) else {}
        versions[manifest.version] = {
            "source": source,
            "origin": origin,
            "author": manifest.author,
            "package_source": manifest.source,
            "installed_at": prev_meta.get("installed_at") or now,
            "updated_at": now,
        }
        entry.update(
            {
                "source": source,
                "origin": origin,
                "installed_at": entry.get("installed_at") or now,
                "updated_at": now,
            }
        )
        if activate or not entry.get("active_version"):
            entry["active_version"] = manifest.version
            entry["version"] = manifest.version
        else:
            entry.setdefault("version", entry.get("active_version") or manifest.version)
        entry.setdefault("enabled", True)
        entry.setdefault("credentials", {})
        # When activating a new version, drop credentials the new manifest
        # no longer declares (same as previous single-version upgrade).
        if activate and is_upgrade:
            names = {c.name for c in manifest.credentials}
            entry["credentials"] = {
                k: v for k, v in (entry.get("credentials") or {}).items() if k in names
            }
        save_state(state, user_id)
        plugin = get_installed(manifest.id, user_id)
    try:
        from .mcp_bridge import sync_plugin_mcp

        sync_plugin_mcp(plugin.id, plugin.manifest, enabled=plugin.enabled, user_id=user_id)
    except Exception:
        pass
    return plugin


def set_active_version(
    plugin_id: str,
    version: str,
    *,
    user_id: Optional[str] = None,
) -> InstalledPlugin:
    """Switch which installed version is active for tool registration."""
    ver = str(version or "").strip()
    if not ver:
        raise PluginError("需要指定版本号")
    path = version_dir(plugin_id, ver, user_id)
    if not (path / MANIFEST_FILE).is_file():
        # Also accept exact folder name match under versions/
        home = plugin_home(plugin_id, user_id) / "versions"
        alt = home / version_slug(ver)
        if (alt / MANIFEST_FILE).is_file():
            path = alt
        else:
            raise PluginError(f"插件 {plugin_id} 没有已安装版本 {ver}", 404)
    try:
        manifest = load_manifest(path)
    except ManifestError as exc:
        raise PluginError(f"插件清单无效：{exc}") from exc
    with _lock:
        state = load_state(user_id)
        if plugin_id not in state.get("plugins", {}):
            raise PluginError(f"插件 {plugin_id} 未安装", 404)
        entry = _entry(state, plugin_id)
        entry["active_version"] = manifest.version
        entry["version"] = manifest.version
        entry["updated_at"] = time.time()
        # Align credentials with the newly active manifest.
        names = {c.name for c in manifest.credentials}
        entry["credentials"] = {
            k: v for k, v in (entry.get("credentials") or {}).items() if k in names
        }
        save_state(state, user_id)
    plugin = get_installed(plugin_id, user_id)
    try:
        from .mcp_bridge import sync_plugin_mcp

        sync_plugin_mcp(plugin.id, plugin.manifest, enabled=plugin.enabled, user_id=user_id)
    except Exception:
        pass
    return plugin


def uninstall_version(
    plugin_id: str,
    version: str,
    *,
    user_id: Optional[str] = None,
) -> dict[str, Any]:
    """Remove one version. If it was the last, uninstall the whole plugin."""
    ver = str(version or "").strip()
    if not ver:
        raise PluginError("需要指定版本号")
    rows = list_version_records(plugin_id, user_id)
    if not rows:
        raise PluginError(f"插件 {plugin_id} 未安装", 404)
    match = next(
        (r for r in rows if r["version"] == ver or version_slug(r["version"]) == version_slug(ver)),
        None,
    )
    if match is None:
        raise PluginError(f"插件 {plugin_id} 没有已安装版本 {ver}", 404)
    if len(rows) <= 1:
        uninstall(plugin_id, user_id=user_id)
        return {"status": "ok", "removed_plugin": True, "version": match["version"]}
    path = version_dir(plugin_id, match["version"], user_id)
    was_active = bool(match.get("active"))
    with _lock:
        shutil.rmtree(path, ignore_errors=True)
        state = load_state(user_id)
        entry = _entry(state, plugin_id)
        versions = entry.get("versions") if isinstance(entry.get("versions"), dict) else {}
        versions.pop(match["version"], None)
        versions.pop(version_slug(match["version"]), None)
        entry["versions"] = versions
        if was_active or entry.get("active_version") == match["version"]:
            home = plugin_home(plugin_id, user_id) / "versions"
            leftovers = sorted(
                (
                    p
                    for p in (home.iterdir() if home.is_dir() else [])
                    if p.is_dir() and (p / MANIFEST_FILE).is_file()
                ),
                key=lambda p: p.name,
            )
            if leftovers:
                try:
                    nxt = load_manifest(leftovers[-1]).version
                except ManifestError:
                    nxt = leftovers[-1].name
                entry["active_version"] = nxt
                entry["version"] = nxt
        entry["updated_at"] = time.time()
        save_state(state, user_id)
    plugin = get_installed(plugin_id, user_id)
    try:
        from .mcp_bridge import sync_plugin_mcp

        sync_plugin_mcp(plugin.id, plugin.manifest, enabled=plugin.enabled, user_id=user_id)
    except Exception:
        pass
    return {
        "status": "ok",
        "removed_plugin": False,
        "version": match["version"],
        "active_version": plugin.active_version,
    }

def install_from_zip(
    raw: bytes,
    *,
    source: str,
    user_id: Optional[str] = None,
    origin: str = "",
    expected_id: str = "",
) -> InstalledPlugin:
    if not raw:
        raise PluginError("插件包为空")
    if len(raw) > MAX_PACKAGE_BYTES:
        raise PluginError("插件包过大（上限 10MB）")
    with tempfile.TemporaryDirectory(prefix="sidekick-plugin-") as tmp:
        dest = Path(tmp)
        _safe_extract(raw, dest)
        return install_from_dir(
            _find_package_root(dest), source=source, user_id=user_id, origin=origin, expected_id=expected_id
        )


def download_package(url: str, *, http: Any = None) -> bytes:
    from ..core.netguard import blocked_http_reason

    reason = blocked_http_reason(url)
    if reason:
        raise PluginError(f"不能从这个地址下载插件：{reason}")
    import httpx

    client = http or httpx.Client(timeout=60, follow_redirects=True)
    try:
        with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise PluginError(f"下载插件失败：HTTP {resp.status_code}")
            buf = bytearray()
            for chunk in resp.iter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_PACKAGE_BYTES:
                    raise PluginError("插件包过大（上限 10MB）")
            return bytes(buf)
    except httpx.HTTPError as exc:
        raise PluginError(f"下载插件失败：{exc}") from exc
    finally:
        if http is None:
            client.close()


def uninstall(plugin_id: str, user_id: Optional[str] = None) -> None:
    try:
        from .mcp_bridge import remove_plugin_mcp

        remove_plugin_mcp(plugin_id, user_id=user_id)
    except Exception:
        pass
    with _lock:
        state = load_state(user_id)
        if plugin_id not in state.get("plugins", {}):
            raise PluginError(f"插件 {plugin_id} 未安装", 404)
        state["plugins"].pop(plugin_id, None)
        save_state(state, user_id)
        shutil.rmtree(plugin_home(plugin_id, user_id), ignore_errors=True)


def set_enabled(plugin_id: str, enabled: bool, user_id: Optional[str] = None) -> InstalledPlugin:
    with _lock:
        get_installed(plugin_id, user_id)
        state = load_state(user_id)
        _entry(state, plugin_id)["enabled"] = bool(enabled)
        save_state(state, user_id)
    plugin = get_installed(plugin_id, user_id)
    try:
        from .mcp_bridge import sync_plugin_mcp

        sync_plugin_mcp(plugin.id, plugin.manifest, enabled=bool(enabled), user_id=user_id)
    except Exception:
        pass
    return plugin


