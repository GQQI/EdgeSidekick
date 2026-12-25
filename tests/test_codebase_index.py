from __future__ import annotations

import os
from pathlib import Path

import pytest

from metateam.workspace import codebase_memory as cbm


@pytest.fixture(autouse=True)
def _index_tests_do_not_start_lsp(monkeypatch):
    """These tests exercise the SQLite index in isolation."""
    monkeypatch.setenv("SIDEKICK_LSP", "0")


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _workspace(tmp_path: Path) -> Path:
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
    _write(tmp_path, "README.md", "AuthService powers App.run. helper is used once.\n")
    return tmp_path


def test_build_index_collects_symbols_and_overview(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)

    assert index.file_count() == 3
    assert index.backend in {"regex", "tree-sitter"}
    assert not index.dirty
    paths = {fe.path for fe in index.files}
    assert paths == {"pkg/auth.py", "app.py", "README.md"}

    symbols = set()
    for fe in index.files:
        symbols.update(fe.symbols)
    assert {"AuthService", "helper", "App"} <= symbols

    ov = cbm.overview(index)
    assert ov["file_count"] == 3
    assert ov["symbol_count"] >= 3
    assert ov["by_suffix"][0]["suffix"] == ".py"
    assert {d["name"] for d in ov["top_dirs"]} == {".", "pkg"}


def test_references_are_exact_and_span_files(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    _write(ws, "other.py", "Unrelated = AuthServiceFactory()\n")
    index = cbm.build_index(ws)

    refs = cbm.find_references(ws, index, "AuthService", limit=30)
    kinds = {(r["path"], r["line"], r["kind"]) for r in refs}

    assert ("pkg/auth.py", 1, "definition") in kinds
    assert ("app.py", 1, "reference") in kinds
    assert ("app.py", 5, "reference") in kinds
    # Substring identifiers must not be reported as references.
    assert all(r["path"] != "other.py" for r in refs)


def test_path_impact_lists_importers(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)

    refs = cbm.find_references(ws, index, "pkg/auth.py", limit=20)
    assert any(
        r["path"] == "app.py" and r["kind"] == "import" for r in refs
    )


def test_find_similar_returns_definitions(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)

    hits = cbm.find_similar(index, "AuthService", limit=5)
    assert hits
    best = hits[0]
    assert best["path"] == "pkg/auth.py"
    assert best["definitions"]
    assert best["definitions"][0]["name"] == "AuthService"


def test_incremental_sync_picks_up_new_files(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)
    assert index.file_count() == 3

    _write(ws, "pkg/extra.py", "def extra():\n    return 1\n")
    cbm.invalidate_index(ws)
    refreshed = cbm.get_or_build_index(ws, max_age_sec=10_000)

    assert refreshed.file_count() == 4
    assert any(fe.path == "pkg/extra.py" for fe in refreshed.files)


def test_pinned_path_reparses_even_with_same_size_and_mtime(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    index = cbm.build_index(ws)

    target = ws / "pkg" / "auth.py"
    stat = os.stat(target)
    original = target.read_text(encoding="utf-8")
    renamed = original.replace("AuthService", "AuthSvcXXXX")
    assert len(renamed) == len(original)
    target.write_text(renamed, encoding="utf-8")
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    cbm.invalidate_index(ws, ["pkg/auth.py"])
    refreshed = cbm.get_or_build_index(ws)
    assert cbm.find_symbols(refreshed, "AuthSvcXXXX", limit=5)
    assert not cbm.find_symbols(refreshed, "AuthService", limit=5)

    # Callers still mention the old name, but the definition is gone.
    refs = cbm.find_references(ws, refreshed, "AuthService", limit=20)
    assert all(r["kind"] != "definition" for r in refs)


def test_tool_payload_separates_definitions_and_references(tmp_path: Path) -> None:
    import json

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

    payload = json.loads(impact.handler("AuthService", limit=20))
    assert payload["definition_count"] >= 1
    assert payload["references"]
    assert payload["definitions"][0]["kind"] == "definition"
    assert payload["resolved_symbol"] == "AuthService"

    partial = json.loads(impact.handler("Auth", limit=20))
    assert partial["resolved_symbol"] == "AuthService"
    assert partial["definition_count"] >= 1


def test_unicode_symbols_and_references(tmp_path: Path) -> None:
    _write(tmp_path, "计算.py", "def 求和(甲, 乙):\n    return 甲 + 乙\n")
    _write(tmp_path, "调用.py", "from 计算 import 求和\n结果 = 求和(1, 2)\n")

    index = cbm.build_index(tmp_path)

    assert cbm.find_symbols(index, "求和")
    refs = cbm.find_references(tmp_path, index, "求和", limit=20)
    assert any(r["path"] == "计算.py" and r["kind"] == "definition" for r in refs)
    assert any(r["path"] == "调用.py" and r["kind"] == "reference" for r in refs)


def test_gitignored_paths_are_not_indexed(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    _write(ws, ".gitignore", "generated/\n")
    _write(ws, "generated/skipme.py", "class SkipMe:\n    pass\n")

    index = cbm.build_index(ws)

    assert all(fe.path != "generated/skipme.py" for fe in index.files)
    assert not cbm.find_symbols(index, "SkipMe")


def test_time_budget_leaves_the_index_resumable(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    partial = cbm.sync_index(ws, time_budget_sec=0.0001)
    assert partial.dirty
    assert partial.file_count() < 3

    resumed = cbm.get_or_build_index(ws, force=True)
    assert resumed.file_count() == 3
    assert not resumed.dirty


def test_regex_parser_fallback_is_available(tmp_path: Path) -> None:
    parsed = cbm.parse_source(
        "sample.py",
        "class Foo:\n    def bar(self):\n        return Foo\n",
        use_treesitter=False,
    )
    assert parsed.backend == "regex"
    assert {s.name for s in parsed.symbols} >= {"Foo", "bar"}


def test_services_shim_exposes_symbol_api() -> None:
    from metateam.services import codebase_memory as shim

    assert callable(shim.find_references)
    assert callable(shim.find_symbols)
    assert callable(shim.get_or_build_index)
