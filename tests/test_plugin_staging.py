"""Agent plugin drafts stay outside the user's workspace."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from metateam.core.config import Settings
from metateam.plugins import staging, store
from metateam.plugins.validation import validate_package
from metateam.runtime.tool_registry import ToolRegistry
from metateam.runtime.tools.context import ToolContext
from metateam.runtime.tools.plugin_author import register_plugin_author_tools


@pytest.fixture()
def tenant_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(staging, "tenant_dir", lambda user_id=None: tmp_path)
    return tmp_path


def _manifest() -> dict:
    return {
        "id": "draft-demo",
        "name": "Draft Demo",
        "version": "1.0.0",
        "description": "draft",
        "tools": [{"name": "greet", "description": "greet"}],
        "ui": {"entry": "ui/index.html", "slots": ["activity", "settings"]},
    }


def test_begin_write_validate_and_discard(tenant_home: Path) -> None:
    draft, path = staging.begin(name="Draft Demo", plugin_id="draft-demo")
    assert path.is_dir() and path.parent == tenant_home / "plugin_staging"

    staging.write_file(draft, "manifest.json", json.dumps(_manifest()))
    staging.write_file(draft, "main.py", "def greet(params, ctx):\n    return 'hi'\n")
    staging.write_file(draft, "ui/index.html", "<html><body>hi</body></html>")

    assert staging.list_files(draft) == ["main.py", "manifest.json", "ui/index.html"]
    report = validate_package(path)
    assert report.ok, report.errors
    assert report.surfaces() == ["app", "settings", "tools"]
    assert staging.read_draft_file(draft, "main.py").startswith("def greet")

    staging.discard(draft)
    assert not path.exists()
    with pytest.raises(staging.StagingError, match="不存在"):
        staging.draft_dir(draft)


def test_write_stays_inside_draft_and_rejects_binaries(tenant_home: Path) -> None:
    draft, _ = staging.begin(name="Demo")
    for bad in ("../escape.py", "/escape.py", "ui/../../escape.py", ""):
        with pytest.raises(staging.StagingError):
            staging.write_file(draft, bad, "x")
    with pytest.raises(staging.StagingError, match="文件类型"):
        staging.write_file(draft, "icon.png", "not really png")
    with pytest.raises(staging.StagingError, match="单个文件过大"):
        staging.write_file(draft, "big.txt", "x" * (staging.MAX_FILE_BYTES + 1))


def test_active_drafts_lists_only_valid_draft_dirs(tenant_home: Path) -> None:
    draft, _ = staging.begin(name="Demo")
    (tenant_home / "plugin_staging" / "not a draft").mkdir()
    assert staging.active_drafts() == [draft]


def test_authoring_tools_survive_plugin_tool_registration(data_dir: Path) -> None:
    """The ``plugin_`` extension prefix must not drop the authoring builtins.

    ``register_plugin_tools`` clears every ``plugin_*`` tool before binding
    installed plugins. Naming the authoring tools ``author_*`` keeps them in the
    schema; otherwise the model cannot see author_begin/author_install at all.
    """
    from metateam.runtime.tools.build import build_registry

    settings = Settings()
    settings.plugins_in_chat = True
    settings.workspace = data_dir / "workspace"
    settings.workspace.mkdir(parents=True, exist_ok=True)
    reg = build_registry(settings, skills=[])
    names = set(reg.names())
    schemas = {
        str((schema.get("function") or {}).get("name") or "")
        for schema in reg.schemas()
    }
    for name in ("author_read", "author_begin", "author_write", "author_validate", "author_install"):
        assert name in names, name
        assert name in schemas, name
    assert "plugin_begin" not in names


def test_agent_tools_install_from_draft_without_touching_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = tmp_path / "tenant"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (tenant / "plugins").mkdir(parents=True)
    monkeypatch.setattr(staging, "tenant_dir", lambda user_id=None: tenant)
    monkeypatch.setattr(store, "tenant_dir", lambda user_id=None: tenant)
    monkeypatch.setattr(store, "packages_dir", lambda user_id=None: tenant / "plugins")

    settings = Settings()
    settings.workspace = workspace
    reg = ToolRegistry()
    register_plugin_author_tools(reg, ToolContext(settings=settings, skills=[]))

    begin = reg.get("author_begin")
    write = reg.get("author_write")
    validate = reg.get("author_validate")
    install = reg.get("author_install")
    assert begin and write and validate and install
    assert {"author_read", "author_begin", "author_write", "author_discard",
            "author_validate", "author_install"} <= set(reg.names())

    out = begin.handler(name="Draft Demo", plugin_id="draft-demo")
    draft = re.search(r"draft_id=(\S+)", out)
    assert draft, out
    draft_id = draft.group(1)

    assert "wrote manifest.json" in write.handler(
        draft_id=draft_id, path="manifest.json", content=json.dumps(_manifest())
    )
    write.handler(draft_id=draft_id, path="main.py", content="def greet(params, ctx):\n    return 'hi'\n")
    write.handler(
        draft_id=draft_id,
        path="ui/index.html",
        content="<html><body>hi</body></html>",
    )

    checked = validate.handler(draft_id=draft_id)
    assert checked.startswith("OK"), checked

    installed = install.handler(draft_id=draft_id)
    assert "已安装插件" in installed, installed
    plugin = store.get_installed("draft-demo")
    assert plugin.manifest.version == "1.0.0"
    assert staging.active_drafts() == []
    assert list(workspace.iterdir()) == [], "authoring must not write into the user's workspace"
