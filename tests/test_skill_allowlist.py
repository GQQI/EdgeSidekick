"""Skill allowlist: empty means every skill, a list keeps only those names."""

from pathlib import Path

from metateam.extensions.skills.load import normalize_skill_allowlist, select_skills
from metateam.extensions.skills.models import Skill


def _skill(name: str) -> Skill:
    return Skill(name=name, description="", path=Path("SKILL.md"), body="")


def test_empty_allowlist_keeps_every_skill():
    skills = [_skill("alpha"), _skill("beta")]
    assert normalize_skill_allowlist(None) is None
    assert normalize_skill_allowlist([]) is None
    assert [sk.name for sk in select_skills(skills, None)] == ["alpha", "beta"]
    assert [sk.name for sk in select_skills(skills, [])] == ["alpha", "beta"]


def test_named_allowlist_keeps_only_matches():
    skills = [_skill("alpha"), _skill("Beta"), _skill("gamma")]
    picked = select_skills(skills, [" beta ", "beta", "missing"])
    assert [sk.name for sk in picked] == ["Beta"]
    assert normalize_skill_allowlist([" beta ", "beta", ""]) == ["beta"]
