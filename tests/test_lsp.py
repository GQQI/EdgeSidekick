from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from metateam.workspace import codebase_memory as cbm
from metateam.workspace.codebase import lsp
from metateam.workspace.codebase.lsp import servers
from metateam.workspace.codebase.lsp.protocol import (
    apply_text_edits,
    path_to_uri,
    uri_to_path,
    utf16_length,
)


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _workspace(tmp_path: Path) -> Path:
    _write(
        tmp_path,
        "pkg/widget.py",
        "class Widget:\n"
        "    def render(self, name):\n"
        "        return name\n\n"
        "def helper():\n"
        "    return Widget()\n"
        "# BAD\n",
    )
    _write(
        tmp_path,
        "app.py",
        "from pkg.widget import Widget\n\n"
        "w = Widget()\n"
        "print(w.render('x'))\n",
    )
    return tmp_path


@pytest.fixture()
def fake_python_lsp(monkeypatch):
    fake = Path(__file__).with_name("fake_lsp.py")
    monkeypatch.setenv("SIDEKICK_LSP", "1")
    monkeypatch.setenv("SIDEKICK_LSP_INIT_TIMEOUT", "10")
    monkeypatch.setenv(
        "SIDEKICK_LSP_PYTHON", json.dumps([sys.executable, str(fake)])
    )
    servers.clear_cache()
    yield
    lsp.shutdown_all()
    servers.clear_cache()


def test_uri_roundtrip_handles_spaces_and_unicode(tmp_path: Path) -> None:
    target = tmp_path / "空 格.py"
    target.write_text("x = 1\n", encoding="utf-8")
    uri = path_to_uri(target)
    assert uri.startswith("file://")
    assert uri_to_path(uri) == target.resolve()


def test_utf16_edit_after_non_bmp_character() -> None:
    text = "x = '😀' + foo\n"
    prefix = text[: text.index("foo")]
    start = utf16_length(prefix)
    edit = {
        "range": {
            "start": {"line": 0, "character": start},
            "end": {"line": 0, "character": start + 3},
        },
        "newText": "bar",
    }
    updated, _summary = apply_text_edits(text, [edit])
    assert updated == "x = '😀' + bar\n"


def test_overlapping_edits_are_rejected() -> None:
    text = "abcdef\n"
    edits = [
        {
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": 0, "character": 4},
            },
            "newText": "x",
        },
        {
            "range": {
                "start": {"line": 0, "character": 2},
                "end": {"line": 0, "character": 5},
            },
            "newText": "y",
        },
    ]
    with pytest.raises(Exception):
        apply_text_edits(text, edits)


def test_language_mapping() -> None:
    assert servers.kind_for_suffix(".py") == "python"
    assert servers.kind_for_suffix(".tsx") == "typescript"
    assert servers.kind_for_suffix(".jsx") == "typescript"
    assert servers.kind_for_suffix(".go") is None
    assert servers.language_id(".tsx") == "typescriptreact"
    assert servers.language_id(".jsx") == "javascriptreact"


@pytest.mark.skipif(os.name != "nt", reason="Windows file URI spelling")
def test_windows_uri_variants_decode_to_the_same_path() -> None:
    decoded = uri_to_path("file:///c%3A/tmp/some%20file.py")
    assert decoded is not None
    assert decoded.name == "some file.py"


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd shim")
def test_local_cmd_shim_is_discovered_and_spawned(
    tmp_path: Path, monkeypatch
) -> None:
    fake = Path(__file__).with_name("fake_lsp.py")
    copied = tmp_path / "fake_lsp.py"
    shutil.copy(fake, copied)
    bin_dir = tmp_path / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    shim = f'@echo off\r\n"{sys.executable}" "{copied}" --stdio\r\n'
    (bin_dir / "typescript-language-server.cmd").write_text(
        shim, encoding="mbcs"
    )
    _write(tmp_path, "a.ts", "export class Widget {}\n")
    _write(
        tmp_path,
        "b.ts",
        "import { Widget } from './a';\nconst w = new Widget();\n",
    )
    monkeypatch.setenv("SIDEKICK_LSP", "1")
    monkeypatch.delenv("SIDEKICK_LSP_TYPESCRIPT", raising=False)
    servers.clear_cache()
    try:
        index = cbm.build_index(tmp_path)
        refs = cbm.find_references(tmp_path, index, "Widget", limit=20)
        assert refs
        assert all(r["engine"] == "lsp" for r in refs)
        assert {r["path"] for r in refs} >= {"a.ts", "b.ts"}
    finally:
        lsp.shutdown_all()
        servers.clear_cache()


def test_new_tools_are_registered_with_approval() -> None:
    from metateam.runtime.tool_registry import ToolRegistry
    from metateam.runtime.tools.codebase import register_codebase_tools

    class _Ctx:
        align_state = {"aligned": False, "queries": []}

        def live_ws(self) -> Path:
            return Path(".")

    registry = ToolRegistry()
    register_codebase_tools(registry, _Ctx())  # type: ignore[arg-type]

    diagnostics = registry.get("codebase_diagnostics")
    preview = registry.get("codebase_rename")
    apply_tool = registry.get("codebase_apply_rename")
    assert diagnostics is not None and diagnostics.readonly
    assert preview is not None and preview.readonly
    assert apply_tool is not None and apply_tool.requires_approval

    from metateam.runtime.gates.approval import approval_required

    assert approval_required(
        "codebase_apply_rename", args={}, workspace=Path(".")
    )


def test_lsp_references_are_used_when_a_server_exists(
    tmp_path: Path, fake_python_lsp
) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)

    refs = cbm.find_references(ws, index, "Widget", limit=30)

    assert refs
    assert all(r["engine"] == "lsp" for r in refs)
    assert any(
        r["path"] == "pkg/widget.py" and r["kind"] == "definition" for r in refs
    )
    assert any(r["path"] == "app.py" for r in refs)

    # A partial name resolves to the defined symbol before the LSP query.
    partial = cbm.find_references(ws, index, "Wid", limit=30)
    assert partial
    assert all(r["engine"] == "lsp" for r in partial)
    assert any(r["path"] == "app.py" for r in partial)


def test_lsp_diagnostics(tmp_path: Path, fake_python_lsp) -> None:
    ws = _workspace(tmp_path)
    result = lsp.diagnostics_for_path(ws, ws / "pkg" / "widget.py")

    assert result["ok"], result
    diagnostics = result["diagnostics"]
    assert diagnostics
    assert diagnostics[0]["severity"] == "error"
    assert diagnostics[0]["line"] == 1


def test_rename_preview_and_apply(tmp_path: Path, fake_python_lsp) -> None:
    ws = _workspace(tmp_path)
    cbm.build_index(ws)

    plan = lsp.preview_rename(ws, "Widget", "Gadget")

    assert plan["ok"], plan
    assert plan["total_edits"] >= 2
    paths = {item["path"] for item in plan["files"]}
    assert {"pkg/widget.py", "app.py"} <= paths
    assert any("Gadget" in item["diff"] for item in plan["files"])

    public = lsp.public_plan(plan)
    assert public["applied"] is False
    assert all("old_text" not in item for item in public["files"])

    applied = lsp.apply_rename(ws, "Widget", "Gadget")
    assert applied["ok"], applied
    assert applied["applied"] is True
    assert "Gadget" in (ws / "pkg" / "widget.py").read_text(encoding="utf-8")
    assert "Widget" not in (ws / "app.py").read_text(encoding="utf-8")

    refreshed = cbm.get_or_build_index(ws, force=True)
    assert cbm.find_symbols(refreshed, "Gadget")


def test_ambiguous_rename_requires_a_path(tmp_path: Path, fake_python_lsp) -> None:
    ws = _workspace(tmp_path)
    _write(
        ws,
        "other.py",
        "class Widget:\n"
        "    pass\n",
    )
    cbm.build_index(ws)

    plan = lsp.preview_rename(ws, "Widget", "Gadget")

    assert not plan["ok"]
    assert "definitions" in plan["reason"]
    assert plan["candidates"]


def test_tool_handlers_use_lsp(tmp_path: Path, fake_python_lsp) -> None:
    from metateam.runtime.tool_registry import ToolRegistry
    from metateam.runtime.tools.codebase import register_codebase_tools

    ws = _workspace(tmp_path)
    cbm.build_index(ws)

    class _Ctx:
        align_state = {"aligned": False, "queries": []}

        def live_ws(self) -> Path:
            return ws

    registry = ToolRegistry()
    register_codebase_tools(registry, _Ctx())  # type: ignore[arg-type]

    diagnostics = json.loads(
        registry.get("codebase_diagnostics").handler("pkg/widget.py")
    )
    assert diagnostics["ok"], diagnostics
    assert diagnostics["diagnostics"]

    preview = json.loads(
        registry.get("codebase_rename").handler("Widget", "Gadget")
    )
    assert preview["ok"], preview
    assert preview["applied"] is False

    applied = json.loads(
        registry.get("codebase_apply_rename").handler("Widget", "Gadget")
    )
    assert applied["ok"], applied
    assert applied["applied"] is True
    assert "Gadget" in (ws / "pkg" / "widget.py").read_text(encoding="utf-8")


def test_diagnostics_gate_and_quick_feedback(
    tmp_path: Path, fake_python_lsp, monkeypatch
) -> None:
    from metateam.runtime.agent.diagnostics_gate import (
        quick_section,
        residual_section,
        stop_message,
    )

    monkeypatch.setenv("SIDEKICK_CODE_VERIFY", "strict")
    ws = _workspace(tmp_path)
    cbm.build_index(ws)

    # Clean file: the gate stays quiet.
    assert stop_message(ws, ["app.py"]) == ""

    # Start the server and make sure the BAD file has an error.
    result = lsp.diagnostics_for_path(ws, ws / "pkg" / "widget.py", timeout=10)
    assert result["ok"], result
    assert result["diagnostics"]

    blocked = stop_message(ws, ["pkg/widget.py"])
    assert blocked
    assert "pkg/widget.py" in blocked
    assert "BAD marker found" in blocked
    assert quick_section(ws, ["pkg/widget.py"])
    assert residual_section(ws, ["pkg/widget.py"])

    # Unsupported or missing paths are ignored.
    assert stop_message(ws, ["README.md", "missing.py"]) == ""


def test_agent_diagnostics_gate_blocks_without_a_fixed_cap(
    tmp_path: Path, fake_python_lsp, monkeypatch
) -> None:
    from types import SimpleNamespace

    from metateam.runtime.agent.core import Agent

    ws = _workspace(tmp_path)
    cbm.build_index(ws)
    lsp.diagnostics_for_path(ws, ws / "pkg" / "widget.py", timeout=10)
    monkeypatch.setenv("SIDEKICK_CODE_VERIFY", "strict")
    monkeypatch.delenv("SIDEKICK_LSP_DIAG_MAX_NUDGES", raising=False)

    def fresh() -> object:
        class _Fake:
            is_subagent = False
            _disable_tools = False
            _turn_mutated = True
            _turn_mutated_paths = ["pkg/widget.py"]
            _diag_stop_nudges = 0
            _turn_mutated_epoch = 1
            _diag_last_block = ""
            _diag_last_epoch = None
            _diag_failed = False
            _diag_failure_text = ""

            def __init__(self) -> None:
                self.settings = SimpleNamespace(workspace=str(ws))
                self.events: list[tuple[str, dict]] = []

            def _emit(self, kind: str, payload: dict) -> None:
                self.events.append((kind, payload))

        return _Fake()

    agent = fresh()
    for _ in range(6):
        assert Agent._diagnostics_stop_block(agent)  # type: ignore[arg-type]
    assert agent._diag_failed is False

    monkeypatch.setenv("SIDEKICK_LSP_DIAG_MAX_NUDGES", "2")
    capped = fresh()
    assert Agent._diagnostics_stop_block(capped)  # type: ignore[arg-type]
    assert Agent._diagnostics_stop_block(capped)  # type: ignore[arg-type]
    assert Agent._diagnostics_stop_block(capped) == ""  # type: ignore[arg-type]
    assert capped._diag_failed is True
    assert capped._diag_failure_text
    assert any(kind == "verify_result" for kind, _ in capped.events)


def test_bundled_pylsp_is_discoverable() -> None:
    from metateam.workspace.codebase.lsp.servers import _runtime_bin

    assert _runtime_bin("pylsp")


def test_scoped_impact_tool_with_lsp(tmp_path: Path, fake_python_lsp) -> None:
    from metateam.runtime.tool_registry import ToolRegistry
    from metateam.runtime.tools.codebase import register_codebase_tools

    ws = _workspace(tmp_path)
    cbm.build_index(ws)

    class _Ctx:
        align_state = {"aligned": False, "queries": []}

        def live_ws(self) -> Path:
            return ws

    registry = ToolRegistry()
    register_codebase_tools(registry, _Ctx())  # type: ignore[arg-type]
    impact = registry.get("codebase_impact")
    assert impact is not None

    payload = json.loads(
        impact.handler(
            "render", limit=20, path="pkg/widget.py", container="Widget"
        )
    )
    assert payload["scope"] == {"path": "pkg/widget.py", "container": "Widget"}
    assert payload["engine"] == "lsp"
    assert payload["definitions"]


def test_bundled_language_server_paths(tmp_path: Path, monkeypatch) -> None:
    import sys

    app = tmp_path / "sidekick"
    (app / "lsp").mkdir(parents=True)
    (app / "lsp" / "node.exe").write_text("", encoding="utf-8")
    ts_cli = (
        app
        / "lsp"
        / "ts"
        / "node_modules"
        / "typescript-language-server"
        / "lib"
        / "cli.mjs"
    )
    ts_cli.parent.mkdir(parents=True)
    ts_cli.write_text("", encoding="utf-8")
    py_script = app / "lsp" / "py" / "node_modules" / "pyright" / "langserver.index.js"
    py_script.parent.mkdir(parents=True)
    py_script.write_text("", encoding="utf-8")
    (app / "python").mkdir()
    monkeypatch.setattr(sys, "prefix", str(app / "python"))

    from metateam.workspace.codebase.lsp.servers import (
        _bundled_python_spec,
        _bundled_typescript_spec,
    )

    ts = _bundled_typescript_spec(tmp_path)
    assert ts is not None
    assert ts.label.endswith("(bundled)")
    assert ts.command[0].endswith("node.exe")
    assert ts.command[1] == str(ts_cli)

    py = _bundled_python_spec(tmp_path)
    assert py is not None
    assert py.label == "pyright (bundled)"
    assert py.command[1] == str(py_script)


def test_missing_server_falls_back_to_index(tmp_path: Path, monkeypatch) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)
    monkeypatch.setenv("SIDEKICK_LSP", "1")
    monkeypatch.setenv(
        "SIDEKICK_LSP_PYTHON", json.dumps(["definitely-not-a-real-lsp-binary"])
    )
    servers.clear_cache()

    refs = cbm.find_references(ws, index, "Widget", limit=30)

    assert refs
    assert all(r["engine"] == "index" for r in refs)
