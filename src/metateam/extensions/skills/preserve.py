"""Keep user-made skills across reinstall.

Bundled skills are copied from the install tree on first launch. That tree is
replaced on every upgrade, so a skill the user created, edited, or uploaded is
also copied to %APPDATA%/Sidekick/user-skills/<uid>/ and put back if the
live library was replaced by a fresh bundled seed.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from ...core.config import ROOT, SRC_ROOT
from ...core.logutil import get_logger, log_exception

_log = get_logger("metateam.skills.preserve")
_done: set[str] = set()


def reset_preserve_cache() -> None:
    _done.clear()


def bundled_skills_root() -> Path:
    return SRC_ROOT / "skills"


def backup_root() -> Path:
    env = os.environ.get("SIDEKICK_SKILL_BACKUP", "").strip().strip('"')
    if env:
        return Path(env).expanduser()
    return _stable_user_data_root() / "user-skills"


def restore_user_skills(live: Path, user_id: str) -> None:
    """Copy user packages missing from ``live`` (or overwritten by a bundled seed)."""
    key = f"restore:{_safe_uid(user_id)}:{_path_key(live)}"
    if key in _done:
        return
    try:
        for src in _legacy_skill_dirs(user_id):
            _merge_user_packages(src, live)
        _merge_user_packages(_backup_dir(user_id), live)
    except Exception as exc:
        log_exception(_log, "restore user skills failed", exc)
        return
    _done.add(key)


def harvest_user_skills(live: Path, user_id: str) -> None:
    """Snapshot user packages from the live library into the durable backup."""
    key = f"harvest:{_safe_uid(user_id)}:{_path_key(live)}"
    if key in _done:
        return
    try:
        dest_root = _backup_dir(user_id)
        for rel, folder in _packages(live):
            if not _is_user_package(folder, rel):
                continue
            dest = dest_root / rel
            try:
                if dest.exists() and dest.resolve() == folder.resolve():
                    continue
            except OSError:
                pass
            if dest.exists() and _same_tree(folder, dest):
                continue
            _replace_tree(folder, dest)
    except Exception as exc:
        log_exception(_log, "harvest user skills failed", exc)
        return
    _done.add(key)


def note_saved_skill(skills_dir: Path | None, folder: Path) -> None:
    """Update the durable copy after a user create / edit / upload."""
    try:
        library = Path(skills_dir) if skills_dir is not None else folder.parent
        if not _under_user_library(library):
            return
        uid = _uid_from_library(library) or _uid_from_library(folder) or _current_uid()
        rel = _relative_package(library, folder)
        if rel is None:
            return
        if not _is_user_package(folder, rel):
            _forget(uid, rel)
            return
        _replace_tree(folder, _backup_dir(uid) / rel)
    except Exception as exc:
        log_exception(_log, "note saved skill failed", exc)


def forget_saved_skill(skills_dir: Path, folder: Path) -> None:
    """Drop a deleted skill so the next launch does not restore it."""
    try:
        library = Path(skills_dir)
        if not _under_user_library(library):
            return
        uid = _uid_from_library(library) or _current_uid()
        rel = _relative_package(library, folder)
        if rel is None:
            return
        _forget(uid, rel)
    except Exception as exc:
        log_exception(_log, "forget saved skill failed", exc)


def _stable_user_data_root() -> Path:
    env = (os.environ.get("SIDEKICK_DATA_DIR") or "").strip().strip('"')
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "Sidekick"
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "Sidekick"


def _safe_uid(user_id: str) -> str:
    uid = (user_id or "default").strip() or "default"
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in uid)[:64] or "default"


def _current_uid() -> str:
    from ...session.tenant_context import get_user_id

    return _safe_uid(get_user_id())


def _backup_dir(user_id: str) -> Path:
    return backup_root() / _safe_uid(user_id)


def _path_key(path: Path) -> str:
    try:
        return str(path.resolve())
    except OSError:
        return str(path)


def _legacy_skill_dirs(user_id: str) -> list[Path]:
    safe = _safe_uid(user_id)
    found = [
        SRC_ROOT / "data" / "tenants" / safe / "skills",
        ROOT / "data" / "tenants" / safe / "skills",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata)
        found.append(base / "Sidekick" / "data" / "tenants" / safe / "skills")
    return found


def _uid_from_library(path: Path) -> str | None:
    try:
        parts = path.resolve().parts
    except OSError:
        parts = path.parts
    for i, part in enumerate(parts):
        if part == "tenants" and i + 2 < len(parts) and parts[i + 2] == "skills":
            return parts[i + 1]
    return None


def _under_user_library(path: Path) -> bool:
    return _uid_from_library(path) is not None


def _relative_package(skills_dir: Path, folder: Path) -> Path | None:
    try:
        rel = folder.resolve().relative_to(Path(skills_dir).resolve())
    except (OSError, ValueError):
        return None
    if not rel.parts or any(part in ("..", ".") or part.startswith(".") for part in rel.parts):
        return None
    return rel


def _packages(root: Path) -> list[tuple[Path, Path]]:
    if not root.is_dir():
        return []
    try:
        root_res = root.resolve()
    except OSError:
        return []
    found: list[tuple[Path, Path]] = []
    try:
        skill_mds = list(root.rglob("SKILL.md"))
    except OSError:
        return []
    for skill_md in skill_mds:
        if not skill_md.is_file():
            continue
        folder = skill_md.parent
        if _nested_package(root_res, folder):
            continue
        try:
            rel = folder.resolve().relative_to(root_res)
        except (OSError, ValueError):
            continue
        if not rel.parts or any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        found.append((rel, folder))
    return found


def _nested_package(root: Path, folder: Path) -> bool:
    parent = folder.parent
    while True:
        try:
            parent_res = parent.resolve()
            if parent_res == root:
                return False
            parent_res.relative_to(root)
        except (OSError, ValueError):
            return False
        if (parent / "SKILL.md").is_file() or (parent / "skill.md").is_file():
            return True
        if parent.parent == parent:
            return False
        parent = parent.parent


def _is_user_package(folder: Path, rel: Path) -> bool:
    bundled = bundled_skills_root() / rel
    if not bundled.is_dir():
        return True
    return not _same_tree(folder, bundled)


def _same_tree(a: Path, b: Path) -> bool:
    try:
        return _fingerprint(a) == _fingerprint(b)
    except OSError:
        return False


def _fingerprint(folder: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    if not folder.is_dir():
        return out
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        try:
            rel = path.relative_to(folder).as_posix()
        except ValueError:
            continue
        if rel.startswith(".") or "/." in rel:
            continue
        out[rel] = path.read_bytes()
    return out


def _merge_user_packages(src_root: Path, live: Path) -> None:
    if not src_root.is_dir():
        return
    try:
        if src_root.resolve() == live.resolve():
            return
    except OSError:
        return
    live.mkdir(parents=True, exist_ok=True)
    for rel, folder in _packages(src_root):
        if not _is_user_package(folder, rel):
            continue
        dest = live / rel
        if not dest.exists():
            _copy_tree(folder, dest)
            continue
        # A skill the user already has stays as they left it. The only
        # replacement is a pristine bundled copy left by reinstall/seed,
        # which is not their work.
        if not _is_user_package(dest, rel):
            _replace_tree(folder, dest)


def _forget(user_id: str, rel: Path) -> None:
    dest = _backup_dir(user_id) / rel
    if dest.exists():
        shutil.rmtree(dest)


def _copy_tree(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest)


def _replace_tree(src: Path, dest: Path) -> None:
    if dest.is_dir():
        shutil.rmtree(dest)
    elif dest.exists():
        dest.unlink()
    _copy_tree(src, dest)
