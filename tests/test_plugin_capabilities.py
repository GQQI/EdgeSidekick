"""Plugin surfaces, install validation, and orphan-package reconciliation."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from metateam.plugins import store
from metateam.plugins.manifest import parse_manifest
from metateam.plugins.validation import validate_package


@pytest.fixture()
def tenant_plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(store, "tenant_dir", lambda user_id=None: tmp_path)
    monkeypatch.setattr(store, "packages_dir", lambda user_id=None: tmp_path / "plugins")
    (tmp_path / "plugins").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _manifest(**overrides):
    data = {
        "id": "surfaced",
        "name": "Surfaced",
        "version": "1.0.0",
        "description": "surfaces",
        "tools": [{"name": "greet", "description": "greet"}],
    }
    data.update(overrides)
    return data


def _write_package(root: Path, *, manifest: dict, main: str, ui: str | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "main.py").write_text(main, encoding="utf-8")
    if ui is not None:
        (root / "ui").mkdir(exist_ok=True)
        (root / "ui" / "index.html").write_text(ui, encoding="utf-8")
    return root


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_capabilities_combine_page_and_tools() -> None:
    manifest = parse_manifest(
        _manifest(ui={"entry": "ui/index.html", "slots": ["activity", "overlay", "settings"]})
    )
    assert manifest.surfaces() == ["app", "overlay", "settings", "tools"]
    caps = manifest.capabilities()
    assert caps["has_ui"] and caps["has_tools"]
    assert caps["tool_names"] == ["plugin_surfaced_greet"]
    assert manifest.public()["capabilities"] == caps


def test_validate_package_accepts_sync_tool_with_ui(tmp_path: Path) -> None:
    root = _write_package(
        tmp_path / "pkg",
        manifest=_manifest(ui={"entry": "ui/index.html", "slots": ["activity", "settings"]}),
        main="def greet(params, ctx):\n    return 'hi'\n",
        ui="<html><body>hi</body></html>",
    )
    report = validate_package(root)
    assert report.ok, report.errors
    assert report.surfaces() == ["app", "settings", "tools"]


def test_validate_package_rejects_missing_and_async_tools(tmp_path: Path) -> None:
    missing = _write_package(tmp_path / "missing", manifest=_manifest(), main="x = 1\n")
    report = validate_package(missing)
    assert not report.ok and "没有同名函数" in "；".join(report.errors)

    async_tool = _write_package(
        tmp_path / "async",
        manifest=_manifest(),
        main="async def greet(params, ctx):\n    return 'hi'\n",
    )
    report = validate_package(async_tool)
    assert not report.ok and "async" in "；".join(report.errors)


def test_install_rejects_broken_package(tenant_plugins: Path) -> None:
    package = _zip(
        {
            "manifest.json": json.dumps(_manifest(id="broken", name="Broken")),
            "main.py": "x = 1\n",
        }
    )
    with pytest.raises(store.PluginError, match="没有同名函数"):
        store.install_from_zip(package, source="upload")
    assert store.list_installed() == []


def test_routes_expose_capabilities_and_validation(data_dir: Path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from metateam.api.routes import plugins as routes

    manifest = _manifest(
        id="surfaced",
        name="Surfaced",
        ui={"entry": "ui/index.html", "slots": ["activity", "settings"]},
    )
    store.install_from_zip(
        _zip(
            {
                "manifest.json": json.dumps(manifest),
                "main.py": "def greet(params, ctx):\n    return 'hi'\n",
                "ui/index.html": "<html><body>hi</body></html>",
            }
        ),
        source="upload",
    )
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)

    listed = client.get("/api/plugins").json()
    assert listed[0]["capabilities"]["surfaces"] == ["app", "settings", "tools"]
    detail = client.get("/api/plugins/surfaced").json()
    assert detail["validation"]["ok"] is True
    assert detail["validation"]["surfaces"] == ["app", "settings", "tools"]


def test_reconcile_adopts_package_written_directly(tenant_plugins: Path) -> None:
    """A package dropped into the tenant folder is visible without plugins.json."""
    version = tenant_plugins / "plugins" / "surfaced" / "versions" / "1.0.0"
    _write_package(
        version,
        manifest=_manifest(id="surfaced", ui={"entry": "ui/index.html", "slots": ["activity"]}),
        main="def greet(params, ctx):\n    return 'hi'\n",
        ui="<html><body>hi</body></html>",
    )

    installed = store.list_installed()
    assert [p.id for p in installed] == ["surfaced"]
    plugin = store.get_installed("surfaced")
    assert plugin.enabled and plugin.state["source"] == "adopted"
    assert plugin.manifest.surfaces() == ["app", "tools"]
    assert store.state_path().is_file()
