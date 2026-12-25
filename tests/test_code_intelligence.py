from __future__ import annotations

from pathlib import Path

import pytest

from metateam.workspace import codebase_memory as cbm


@pytest.fixture(autouse=True)
def _no_lsp(monkeypatch):
    monkeypatch.setenv("SIDEKICK_LSP", "0")


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _sample_workspace(tmp_path: Path) -> Path:
    _write(
        tmp_path,
        "pkg/auth.py",
        "class AuthService:\n"
        "    def login(self, user):\n"
        "        return self._check(user)\n\n"
        "    def _check(self, user):\n"
        "        return bool(user)\n\n"
        "def helper(x):\n"
        "    return x + 1\n",
    )
    _write(
        tmp_path,
        "app.py",
        "from pkg.auth import AuthService, helper\n\n"
        "class App:\n"
        "    def run(self):\n"
        "        svc = AuthService()\n"
        "        return helper(svc.login('a'))\n",
    )
    return tmp_path


def test_ast_call_graph_extracted(tmp_path: Path) -> None:
    ws = _sample_workspace(tmp_path)
    index = cbm.build_index(ws)
    callers = cbm.find_callers(index, "helper")
    assert any(c["caller"] == "run" and c["path"] == "app.py" for c in callers)
    callees = cbm.find_callees(index, "run")
    names = {c["callee"] for c in callees}
    assert {"AuthService", "helper", "login"} <= names


def test_codebase_outline_and_search_snippets(tmp_path: Path) -> None:
    ws = _sample_workspace(tmp_path)
    index = cbm.build_index(ws)
    outline = cbm.file_outline(ws, "pkg/auth.py")
    names = {s["name"] for s in outline["symbols"]}
    assert {"AuthService", "login", "_check", "helper"} <= names

    hits = cbm.search_code(index, "AuthService login check", limit=5)
    assert hits
    auth_hit = next(h for h in hits if h["path"] == "pkg/auth.py")
    assert auth_hit["definitions"]
    assert auth_hit["snippets"]
    assert auth_hit["snippets"][0]["text"]


def test_read_file_symbol_reads_only_symbol_range(tmp_path: Path) -> None:
    from metateam.core.config import Settings
    from metateam.runtime.tool_registry import ToolRegistry
    from metateam.runtime.tools.context import ToolContext
    from metateam.runtime.tools.files import register_file_tools

    ws = _sample_workspace(tmp_path)
    ctx = ToolContext(settings=Settings(workspace=ws, demo_mode=True, api_key=""), skills=[])
    reg = ToolRegistry()
    register_file_tools(reg, ctx)
    read_file = reg.get("read_file").handler

    out = read_file("pkg/auth.py", symbol="helper")
    assert "[symbol=helper" in out
    assert "return x + 1" in out
    assert "class AuthService" not in out
    assert "lines 8-9" in out

    out2 = read_file("pkg/auth.py", symbol="AuthService.login")
    assert "return self._check(user)" in out2
    assert "def _check" not in out2

    missing = read_file("pkg/auth.py", symbol="does_not_exist")
    assert missing.startswith("ERROR:")
    assert "Available symbols" in missing


def _file_tools(tmp_path: Path):
    from metateam.services import fs_api
    from metateam.core.config import Settings
    from metateam.runtime.tool_registry import ToolRegistry
    from metateam.runtime.tools.context import ToolContext
    from metateam.runtime.tools.files import register_file_tools

    token = fs_api.bind_active_workspace(tmp_path)
    ctx = ToolContext(settings=Settings(workspace=tmp_path, demo_mode=True, api_key=""), skills=[])
    reg = ToolRegistry()
    register_file_tools(reg, ctx)
    return reg, token


def test_multi_edit_is_atomic_and_validates_all_edits(tmp_path: Path) -> None:
    from metateam.services import fs_api

    _write(tmp_path, "a.py", "x = 1\ny = 2\n")
    reg, token = _file_tools(tmp_path)
    try:
        multi = reg.get("multi_edit").handler
        out = multi("a.py", [{"old_string": "x = 1", "new_string": "x = 10"}, {"old_string": "y = 2", "new_string": "y = 20"}])
        assert "2 edits" in out
        assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 10\ny = 20\n"

        bad = multi("a.py", [{"old_string": "x = 10", "new_string": "x = 11"}, {"old_string": "missing", "new_string": "z"}])
        assert bad.startswith("ERROR")
        # Nothing was written when the second edit failed.
        assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 10\ny = 20\n"
    finally:
        fs_api.reset_active_workspace(token)


def test_apply_patch_updates_multiple_files_atomically(tmp_path: Path) -> None:
    from metateam.services import fs_api

    _write(tmp_path, "a.py", "def foo():\n    return 1\n\ndef bar():\n    return 2\n")
    _write(tmp_path, "b.py", "value = 1\n")
    reg, token = _file_tools(tmp_path)
    try:
        apply_patch = reg.get("apply_patch").handler
        patch = """--- a/a.py
+++ b/a.py
@@ -1,5 +1,6 @@
 def foo():
-    return 1
+    return 10
+    # changed

 def bar():
     return 2
--- a/b.py
+++ b/b.py
@@ -1 +1 @@
-value = 1
+value = 2
"""
        out = apply_patch(patch)
        assert out.startswith("patched 2 file(s)")
        assert "return 10" in (tmp_path / "a.py").read_text(encoding="utf-8")
        assert (tmp_path / "b.py").read_text(encoding="utf-8") == "value = 2\n"

        bad_patch = """--- a/a.py
+++ b/a.py
@@ -1,2 +1,2 @@
 def nope():
-    return 1
+    return 3
--- a/b.py
+++ b/b.py
@@ -1 +1 @@
-value = 2
+value = 3
"""
        bad = apply_patch(bad_patch)
        assert bad.startswith("ERROR")
        # Atomic: b.py must not change when a.py hunk fails.
        assert (tmp_path / "b.py").read_text(encoding="utf-8") == "value = 2\n"
    finally:
        fs_api.reset_active_workspace(token)


def test_syntax_check_works_without_lsp(tmp_path: Path, monkeypatch) -> None:
    from metateam.runtime.agent.diagnostics_gate import quick_section, stop_message

    monkeypatch.setenv("SIDEKICK_LSP", "0")
    monkeypatch.setenv("SIDEKICK_CODE_VERIFY", "strict")
    (tmp_path / "broken.py").write_text("def f(:\n    pass\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    quick = quick_section(tmp_path, ["broken.py"])
    assert "Python syntax error" in quick
    assert "broken.py:1" in quick
    assert quick_section(tmp_path, ["ok.py"]) == ""
    assert stop_message(tmp_path, ["broken.py"]).startswith("[系统强制检查")
    assert stop_message(tmp_path, ["ok.py"]) == ""


def test_tokens_split_camel_and_cjk_bigrams() -> None:
    from metateam.workspace.codebase.search import tokens

    toks = tokens("AuthService 登录页面")
    assert "auth" in toks and "service" in toks and "authservice" in toks
    assert "登录" in toks and "页面" in toks


def test_cross_file_imports_and_callers(tmp_path: Path) -> None:
    ws = _sample_workspace(tmp_path)
    index = cbm.build_index(ws)
    imports = cbm.file_imports(index, "app.py")
    assert any(
        i["module"] == "pkg.auth" and "pkg/auth.py" in i["targets"]
        for i in imports
    )
    importers = cbm.find_importers(index, "pkg/auth.py")
    assert any(i["path"] == "app.py" for i in importers)

    callers = cbm.find_callers(index, "helper")
    assert any(c["path"] == "app.py" and c["caller"] == "run" for c in callers)


def test_inline_edit_route_strips_fences(monkeypatch, tmp_path: Path) -> None:
    from metateam.api.routes import files as files_route

    class _FakeLLM:
        model = "fake"

        def __init__(self, *a, **k):
            pass

        def complete_text(self, system, user, temperature=0.2):
            assert "return x + 1" in user
            assert "double the result" in user
            return "```python\nreturn x * 2\n```"

    monkeypatch.setattr("metateam.runtime.llm.LLM", _FakeLLM)
    body = files_route.InlineEditBody(
        path="a.py",
        selected_text="return x + 1",
        instruction="double the result",
        before="def f(x):\n    ",
        after="\n",
    )
    out = files_route.api_files_inline_edit(body)
    assert out["replacement"] == "return x * 2"
