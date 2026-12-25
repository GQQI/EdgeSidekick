"""多智能体协作加固：只读工具白名单 + 子代理最小 grounding + 编排提示词."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from metateam.core.config import Settings
from metateam.runtime.tool_registry import (
    READONLY_TOOLS,
    ToolRegistry,
    drop_delegate_schemas,
    filter_readonly_schemas,
)


def _schema(name: str) -> dict:
    return {
        "type": "function",
        "function": {"name": name, "description": "", "parameters": {}},
    }


def test_filter_readonly_schemas_keeps_observation_drops_mutating() -> None:
    schemas = [
        _schema("read_file"),
        _schema("search_text"),
        _schema("list_dir"),
        _schema("web_search"),
        _schema("write_file"),
        _schema("str_replace"),
        _schema("delete_file"),
        _schema("run_shell"),
        _schema("git_commit"),
        _schema("delegate_task"),
        _schema("ask_user"),
        _schema("skill_save"),
        _schema("memory_append"),
        _schema("create_scheduled_task"),
        _schema("skill_demo"),  # 动态 skill 工具一律不放行
    ]
    kept = [s["function"]["name"] for s in filter_readonly_schemas(schemas)]
    assert set(kept) == {"read_file", "search_text", "list_dir", "web_search"}


def test_filter_readonly_schemas_empty_and_malformed() -> None:
    assert filter_readonly_schemas([]) == []
    assert filter_readonly_schemas(None) == []
    assert filter_readonly_schemas([{"type": "function"}]) == []


def test_readonly_whitelist_has_no_mutating_tool() -> None:
    mutating = {
        "write_file",
        "str_replace",
        "delete_file",
        "run_shell",
        "verify_run",
        "shell_job_stop",
        "git_commit",
        "memory_append",
        "memory_remove",
        "memory_write",
        "create_scheduled_task",
        "cancel_scheduled_task",
        "skill_save",
        "delegate_task",
        "delegate_dialogue",
        "ask_agent",
        "ask_user",
        "browser_click",
        "browser_input",
        "browser_type",
    }
    assert not READONLY_TOOLS & mutating


def test_registered_registry_filters_real_tools(tmp_path: Path) -> None:
    """真实注册表走一遍过滤：文件/浏览器观察工具保留，写入/shell 工具剔除。"""
    from metateam.runtime.tools.browser import register_browser_tools
    from metateam.runtime.tools.context import ToolContext
    from metateam.runtime.tools.files import register_file_tools
    from metateam.runtime.tools.shell import register_shell_tools

    settings = Settings()
    settings.workspace = tmp_path
    reg = ToolRegistry()
    ctx = ToolContext(settings=settings, skills=[])
    register_file_tools(reg, ctx)
    register_shell_tools(reg, ctx)
    register_browser_tools(reg, ctx)

    kept = {s["function"]["name"] for s in filter_readonly_schemas(reg.schemas())}
    assert {"read_file", "list_dir", "search_text", "browser_observe"} <= kept
    assert "browser_navigate" not in kept
    assert not kept & {"write_file", "str_replace", "delete_file", "run_shell"}


def test_run_child_leaves_context_to_the_child_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spawn passes the brief through untouched.

    Grounding is written by the worker's own turn-start refresh, the same one
    the lead runs. Prepending a static copy here duplicated the authoritative
    block and left a stale one behind for a resumed worker.
    """
    import metateam.runtime.agent as agent_mod

    s = Settings()
    s.demo_mode = True
    s.api_key = ""
    s.workspace = tmp_path
    (tmp_path / "src").mkdir()
    (tmp_path / "README.md").write_text("hi", encoding="utf-8")

    parent = agent_mod.Agent(s)
    captured: dict = {}

    class StubChild:
        def __init__(self, *args, **kwargs) -> None:
            captured.update(kwargs)
            self.agent_id = "agent_stub"
            self.settings = s
            self.messages = []

    monkeypatch.setattr(agent_mod, "Agent", StubChild)
    monkeypatch.setattr(
        parent,
        "_wait_child_run",
        lambda child, text: SimpleNamespace(text="ok", iterations=1, cancelled=False),
    )
    monkeypatch.setattr(parent, "_ingest_canvas_subtree", lambda *a, **k: None)
    monkeypatch.setattr(parent, "_remember_canvas_child", lambda *a, **k: None)
    monkeypatch.setattr(parent, "_emit_canvas_sync", lambda: None)

    parent._run_child(goal="探路", context="只查 README")

    assert captured.get("is_subagent") is True
    assert captured.get("context") == "只查 README"


def test_leaf_worker_refreshes_its_own_context_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leaf turn maintains the same dynamic blocks as the lead, in its own system message."""
    import metateam.runtime.agent as agent_mod

    s = Settings()
    s.demo_mode = True
    s.api_key = ""
    s.workspace = tmp_path
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    s.skills_dir = skills_dir
    s.memory_file = tmp_path / "MEMORY.md"
    (tmp_path / "MEMORY.md").write_text(
        "# MEMORY\n\n- reply in bullet points\n", encoding="utf-8"
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "README.md").write_text("hi", encoding="utf-8")

    child = agent_mod.Agent(s, is_subagent=True, goal="探路", context="只查 README")
    assert "Top-level now" not in str(child.messages[0].get("content") or "")

    monkeypatch.setattr(
        child,
        "_run_agent_loop",
        lambda *a, **k: ("ok", 1, False, False),
    )
    child._run_turn("Begin now. Use tools, then summarize.")

    system = str(child.messages[0].get("content") or "")
    # SUBAGENT_CORE is kept; the turn-start refresh adds the live blocks.
    assert "你是Sidekick的专项子代理" in system
    assert "YOUR TASK:\n探路" in system
    assert f"WORKSPACE: {tmp_path.resolve()}" in system
    assert "Top-level now:" in system
    assert "dir:src" in system and "file:README.md" in system
    assert "reply in bullet points" in system


def test_run_child_keeps_full_agent_context_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """party/full 子代理已有 grounding 刷新，context 作为 user_text 不应被拼入清单。"""
    import metateam.runtime.agent as agent_mod

    s = Settings()
    s.demo_mode = True
    s.api_key = ""
    s.workspace = tmp_path

    parent = agent_mod.Agent(s)
    captured: dict = {}

    class StubChild:
        def __init__(self, *args, **kwargs) -> None:
            captured.update(kwargs)
            self.agent_id = "agent_stub"
            self.settings = s
            self.messages = []

    monkeypatch.setattr(agent_mod, "Agent", StubChild)
    seen_user_text: list[str] = []

    def fake_wait(child, text: str) -> SimpleNamespace:
        seen_user_text.append(text)
        return SimpleNamespace(text="ok", iterations=1, cancelled=False)

    monkeypatch.setattr(parent, "_wait_child_run", fake_wait)
    monkeypatch.setattr(parent, "_ingest_canvas_subtree", lambda *a, **k: None)
    monkeypatch.setattr(parent, "_remember_canvas_child", lambda *a, **k: None)
    monkeypatch.setattr(parent, "_emit_canvas_sync", lambda: None)

    parent._run_child(goal="扮演", context="你是谈判代表", role="leaf", kind="party")

    # full_agent 子代理的 context 走 user_text 通道（grounding 由刷新机制负责）
    ctx = str(captured.get("context") or "")
    assert ctx == ""
    assert seen_user_text and "你是谈判代表" in seen_user_text[0]


def test_disable_tools_agent_registry_yields_readonly_only(tmp_path: Path) -> None:
    """disable_tools 语义：能力降级而非静默——注册表过滤后只剩观察类工具。"""
    import metateam.runtime.agent as agent_mod

    s = Settings()
    s.demo_mode = True
    s.api_key = ""
    s.workspace = tmp_path
    agent = agent_mod.Agent(s)
    agent._disable_tools = True

    kept = {sch["function"]["name"] for sch in filter_readonly_schemas(agent.registry.schemas())}
    assert {"read_file", "search_text", "list_dir"} <= kept
    assert not kept & {
        "write_file",
        "str_replace",
        "run_shell",
        "delegate_task",
        "ask_user",
        "ask_agent",
    }


def test_drop_delegate_schemas_removes_nested_agents() -> None:
    kept = {
        item["function"]["name"]
        for item in drop_delegate_schemas(
            [
                _schema("read_file"),
                _schema("delegate_task"),
                _schema("delegate_dialogue"),
                _schema("ask_agent"),
                _schema("write_file"),
            ]
        )
    }
    assert kept == {"read_file", "write_file"}


def test_block_delegate_rejects_nested_spawn(tmp_path: Path) -> None:
    import metateam.runtime.agent as agent_mod

    settings = Settings()
    settings.demo_mode = True
    settings.api_key = ""
    settings.workspace = tmp_path
    agent = agent_mod.Agent(settings)
    agent._block_delegate = True
    result = agent._execute_one(
        {"id": "call_1", "function": {"name": "delegate_task", "arguments": "{}"}}
    )
    assert "group collaboration harness" in result["content"]


def test_social_prompt_requires_plan_first(tmp_path: Path) -> None:
    from metateam.runtime.prompts import build_social_system_prompt

    prompt = build_social_system_prompt(workspace=tmp_path)
    assert "编号计划" in prompt
    assert "不要等用户确认计划" in prompt
    assert "create_scheduled_task" in prompt
    assert "不要说这个功能不存在" in prompt
    assert f"WORKSPACE: {tmp_path.resolve()}" in prompt


def _build_sub_prompt(role: str, tmp_path: Path) -> str:
    from metateam.runtime.prompts import build_system_prompt

    return build_system_prompt(
        workspace=tmp_path,
        skills=[],
        memory_file=tmp_path / "MEMORY.md",
        skills_dir=None,
        is_subagent=True,
        role=role,
        goal="多流汇总",
        context="",
        depth=1,
        max_depth=2,
    )


def test_orchestrator_role_gets_orchestration_extra(tmp_path: Path) -> None:
    prompt = _build_sub_prompt("orchestrator", tmp_path)
    assert "编排工人" in prompt
    assert "不能再调用 delegate_task" in prompt
    assert "汇总" in prompt


def test_leaf_role_does_not_get_orchestration_extra(tmp_path: Path) -> None:
    prompt = _build_sub_prompt("leaf", tmp_path)
    assert "编排工人" not in prompt
    assert "你是叶子工人" in prompt


def test_core_prompt_carries_routing_and_brief_elements(tmp_path: Path) -> None:
    from metateam.runtime.prompts import build_system_prompt

    prompt = build_system_prompt(
        workspace=tmp_path,
        skills=[],
        memory_file=tmp_path / "MEMORY.md",
        skills_dir=None,
    )
    assert "只调用一次 delegate_task" in prompt
    assert "每个工人一个独立对象" in prompt
    assert "不要调用 delegate_task" in prompt
    assert '"tasks"' in prompt or "tasks" in prompt


def test_delegate_task_description_carries_brief_contract() -> None:
    from metateam.runtime.tools.context import ToolContext
    from metateam.runtime.tools.delegate import register_ask_and_delegate

    reg = ToolRegistry()
    register_ask_and_delegate(
        reg,
        ToolContext(settings=Settings(), skills=[], run_child=lambda **kw: "ok"),
    )
    desc = reg.get("delegate_task").description
    assert "tasks" in desc
    assert "一次调用" in desc
    assert "独立对象" in desc
    assert "delegate_dialogue" in desc
