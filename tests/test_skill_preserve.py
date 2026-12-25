"""User skills survive a reinstall that puts the bundled seed back."""
from __future__ import annotations

from pathlib import Path

import metateam.extensions.skills.preserve as preserve


def _skill(root: Path, name: str, body: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(body, encoding="utf-8")
    return folder


def test_reinstall_restores_uploaded_skill_and_keeps_bundled(
    tmp_path: Path, monkeypatch
) -> None:
    bundled = tmp_path / "bundled"
    _skill(bundled, "builtin", "bundled body\n")
    monkeypatch.setattr(preserve, "bundled_skills_root", lambda: bundled)
    monkeypatch.setenv("SIDEKICK_SKILL_BACKUP", str(tmp_path / "backup"))
    preserve.reset_preserve_cache()

    live = tmp_path / "live"
    _skill(live, "builtin", "bundled body\n")
    _skill(live, "my-upload", "uploaded by user\n")
    preserve.harvest_user_skills(live, "u_test")

    # Reinstall: live library replaced by the bundled seed.
    import shutil

    shutil.rmtree(live)
    _skill(live, "builtin", "bundled body\n")
    preserve.reset_preserve_cache()
    preserve.restore_user_skills(live, "u_test")

    assert (live / "my-upload" / "SKILL.md").read_text(encoding="utf-8") == "uploaded by user\n"
    assert (live / "builtin" / "SKILL.md").read_text(encoding="utf-8") == "bundled body\n"


def test_reinstall_restores_edit_of_bundled_skill(tmp_path: Path, monkeypatch) -> None:
    bundled = tmp_path / "bundled"
    _skill(bundled, "builtin", "bundled body\n")
    monkeypatch.setattr(preserve, "bundled_skills_root", lambda: bundled)
    monkeypatch.setenv("SIDEKICK_SKILL_BACKUP", str(tmp_path / "backup"))
    preserve.reset_preserve_cache()

    live = tmp_path / "live"
    _skill(live, "builtin", "user edited body\n")
    preserve.harvest_user_skills(live, "u_test")

    import shutil

    shutil.rmtree(live)
    _skill(live, "builtin", "bundled body\n")
    preserve.reset_preserve_cache()
    preserve.restore_user_skills(live, "u_test")
    assert (live / "builtin" / "SKILL.md").read_text(encoding="utf-8") == "user edited body\n"


def test_restore_does_not_replace_existing_user_skill(tmp_path: Path, monkeypatch) -> None:
    bundled = tmp_path / "bundled"
    _skill(bundled, "builtin", "bundled body\n")
    monkeypatch.setattr(preserve, "bundled_skills_root", lambda: bundled)
    monkeypatch.setenv("SIDEKICK_SKILL_BACKUP", str(tmp_path / "backup"))
    preserve.reset_preserve_cache()

    live = tmp_path / "live"
    _skill(live, "builtin", "older user\n")
    preserve.harvest_user_skills(live, "u_test")
    (live / "builtin" / "SKILL.md").write_text("current user\n", encoding="utf-8")
    preserve.reset_preserve_cache()
    preserve.restore_user_skills(live, "u_test")
    assert (live / "builtin" / "SKILL.md").read_text(encoding="utf-8") == "current user\n"


def test_note_saved_skill_ignores_temp_dirs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SIDEKICK_SKILL_BACKUP", str(tmp_path / "backup"))
    preserve.reset_preserve_cache()
    folder = _skill(tmp_path / "scratch", "temp-skill", "nope\n")
    preserve.note_saved_skill(tmp_path / "scratch", folder)
    assert not (tmp_path / "backup").exists()
