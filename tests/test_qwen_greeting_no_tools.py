# -*- coding: utf-8 -*-
"""Model-driven turn preflight and goal verdicts (no phrase hardcoding)."""

from __future__ import annotations

from typing import Any


class _GreetingLLM:
    def __init__(self, content: str, reasoning: str = "") -> None:
        self.model = "Qwen3.8-27B"
        self.content = content
        self.reasoning = reasoning
        self.calls: list[dict[str, Any]] = []

    def stream_chat(self, messages, tools=None, temperature=None, cancel_check=None, tool_choice=None):
        self.calls.append({"tools": tools, "tool_choice": tool_choice})
        yield ("done", {
            "role": "assistant",
            "content": self.content,
            "reasoning": self.reasoning,
            "tool_calls": [],
        })

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": self.content, "tool_calls": []}


class _Judge:
    def __init__(self, replies: list[str] | None = None, default: str = '{"state": "done", "reason": "ok", "next_action": false}') -> None:
        self.replies = list(replies or [])
        self.default = default
        self.calls: list[str] = []

    def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
        self.calls.append(user)
        if self.replies:
            return self.replies.pop(0)
        return self.default


def _schema(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "demo",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _make_stub(monkeypatch, *, user_text: str, llm, judge=None, needs_tools: bool = True):
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent
    from metateam.runtime.tool_registry import Tool, ToolRegistry

    monkeypatch.setattr(agent_mod, "debug_dump_budget", lambda messages: "{}")
    monkeypatch.setattr(agent_mod, "context_budget_tokens", lambda *a, **k: 0)
    monkeypatch.setattr(agent_mod, "messages_tokens", lambda *a, **k: 0)
    monkeypatch.setattr(agent_mod, "schemas_tokens", lambda *a, **k: 0)

    registry = ToolRegistry()
    registry.register(
        Tool("browser_navigate", "open a page", {"type": "object", "properties": {}}, lambda: "ok")
    )
    registry.register(
        Tool("read_file", "read", {"type": "object", "properties": {}}, lambda: "code")
    )
    registry.register(
        Tool("list_dir", "list", {"type": "object", "properties": {}}, lambda: "a.py")
    )

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": user_text}]
            self.llm = llm
            self.compress_llm = judge or _Judge()
            self.registry = registry
            self.settings = type(
                "S",
                (),
                {"context_limit": 128000, "temperature": 0.2, "plugin_bound_ids": None},
            )()
            self.is_subagent = False
            self.full_agent = True
            self._disable_tools = False
            self._block_delegate = False
            self._requires_initial_delegation = False
            self._delegation_started = False
            self._classify = False
            self._response_language_src = user_text
            self._goal_satisfied = None
            self._last_compressed = False
            self._turn_needs_tools = needs_tools
            self.executed: list[str] = []

        def cancelled(self) -> bool:
            return False

        def _emit(self, name: str, data: dict) -> None:
            return None

        def _emit_paced_text(self, text: str, reset: bool = True) -> None:
            return None

        def _maybe_compress(self) -> None:
            return None

        def _model_messages(self) -> list:
            return list(self.messages)

        def _stream_text_to_ui(self, *a, **k) -> None:
            return None

        def _execute_tools(self, tool_calls):
            out = []
            for tc in tool_calls:
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                self.executed.append(name)
                out.append({
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or "call"),
                    "name": name,
                    "content": "tool ran",
                })
            return out

    return Stub()


def test_preflight_parse_and_defaults() -> None:
    from metateam.runtime.loop_support.turn_classifier import (
        parse_preflight_reply,
        preflight_turn,
    )

    assert parse_preflight_reply('{"needs_tools": false, "needs_plan": true}') == {
        "needs_tools": False,
        "needs_plan": False,
        "reason": "",
    }
    assert parse_preflight_reply('{"needs_tools": true, "needs_plan": true, "reason": "x"}')["needs_plan"] is True
    assert parse_preflight_reply("garbage")["needs_tools"] is True

    class _Broken:
        def complete_text(self, *a, **k):
            raise RuntimeError("down")

    assert preflight_turn(_Broken(), "你好")["needs_tools"] is True
    assert preflight_turn(None, "你好")["needs_tools"] is True


def test_qwen_greeting_offers_no_tools(monkeypatch) -> None:
    llm = _GreetingLLM(
        "你好！我是Sidekick，现在可以帮你打开网页、读取文件、写代码。",
        "用户只是打招呼，不需要调用任何工具，直接回复即可。",
    )
    stub = _make_stub(monkeypatch, user_text="你好", llm=llm, needs_tools=False)
    final, turned, cancelled, _ = stub._run_agent_loop(
        max_iters=6,
        tools=None,
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert cancelled is False
    assert len(llm.calls) == 1
    assert not llm.calls[0]["tools"]
    assert stub.executed == []
    assert "你好" in final


def test_judge_next_action_forces_tool(monkeypatch) -> None:
    """Real session: narrated '接着测试…' must continue with a forced tool."""
    class _ContinuationLLM(_GreetingLLM):
        def __init__(self) -> None:
            super().__init__("", "")
            self._n = 0

        def stream_chat(self, messages, tools=None, temperature=None, cancel_check=None, tool_choice=None):
            self._n += 1
            self.calls.append({"tool_choice": tool_choice, "tools": tools})
            if self._n == 1:
                yield ("done", {
                    "role": "assistant",
                    "content": "空表单校验通过。接着测试短密码校验",
                    "tool_calls": [],
                })
                return
            if self._n == 2:
                yield ("done", {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_next",
                        "type": "function",
                        "function": {"name": "list_dir", "arguments": "{}"},
                    }],
                })
                return
            yield ("done", {
                "role": "assistant",
                "content": "全部测试完成。",
                "tool_calls": [],
            })

    judge = _Judge([
        '{"state": "continue", "reason": "announced next step", "next_action": true, "suggested_tool": "list_dir"}',
        '{"state": "done", "reason": "finished", "next_action": false}',
    ])
    llm = _ContinuationLLM()
    stub = _make_stub(monkeypatch, user_text="帮我在浏览器打开并点击测试", llm=llm, judge=judge)
    final, _, cancelled, _ = stub._run_agent_loop(
        max_iters=6,
        tools=[_schema("list_dir"), _schema("browser_navigate")],
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert cancelled is False
    assert len(llm.calls) == 3
    assert llm.calls[1]["tool_choice"] == {
        "type": "function",
        "function": {"name": "list_dir"},
    }
    assert stub.executed == ["list_dir"]
    assert "全部测试完成" in final


def test_capability_intro_is_done_when_judge_says_done(monkeypatch) -> None:
    llm = _GreetingLLM(
        "你好！我是Sidekick，随时准备帮你处理各种任务——写代码、查资料、"
        "操作文件、调用插件，都可以直接说。有什么需要帮忙的吗？",
        "用户只是打了个招呼，不需要调用任何工具。",
    )
    stub = _make_stub(monkeypatch, user_text="能介绍一下你自己吗", llm=llm)
    final, _, cancelled, _ = stub._run_agent_loop(
        max_iters=6,
        tools=[_schema("browser_navigate"), _schema("read_file"), _schema("list_dir")],
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert cancelled is False
    assert len(llm.calls) == 1
    assert stub.executed == []
    assert "当前会话没有可用工具" not in final
    assert "Sidekick" in final
