# -*- coding: utf-8 -*-
"""ReAct goal completion owns stop/continue; tool-intent is auxiliary only."""

from __future__ import annotations

from typing import Any, Iterator, Optional


class _GoalAwareCompress:
    """Return continue until a tool result exists in the prompt, else done."""

    def __init__(self, *, default_done: bool = False) -> None:
        self.default_done = default_done
        self.calls: list[str] = []

    def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
        self.calls.append(user)
        low = (user or "").lower()
        # Evidence section non-empty beyond "(none)" => goal can settle.
        if "tool evidence:" in low:
            after = low.split("tool evidence:", 1)[1]
            evidence_part = after.split("candidate final reply:", 1)[0]
            if evidence_part.strip() and "(none)" not in evidence_part:
                return '{"state": "done", "reason": "evidence present"}'
        if self.default_done:
            return '{"state": "done", "reason": "conversational complete"}'
        return '{"state": "continue", "reason": "action still missing", "next_action": true}'


class _ScriptedJudge:
    """Model-driven judge stub: returns scripted verdicts in order."""

    def __init__(self, verdicts: list[str]) -> None:
        self.verdicts = list(verdicts)
        self.calls: list[str] = []

    def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
        self.calls.append(user)
        if self.verdicts:
            return self.verdicts.pop(0)
        return '{"state": "done", "reason": "finished", "next_action": false}'


class _FakeLLM:
    """First reply narrates a tool; second emits a native tool_call."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._n = 0

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        cancel_check: Optional[Any] = None,
        tool_choice: Optional[Any] = None,
    ) -> Iterator[tuple[str, Any]]:
        self.calls.append({"tools": tools, "tool_choice": tool_choice})
        self._n += 1
        if self._n == 1:
            text = "用户让我查询数据。我需要使用plugin_demo_search_messages来搜索最新记录。"
            yield ("delta", text)
            yield (
                "done",
                {"role": "assistant", "content": text, "tool_calls": []},
            )
            return
        tc = {
            "id": "call_demo_1",
            "type": "function",
            "function": {
                "name": "plugin_demo_search_messages",
                "arguments": '{"q":"latest"}',
            },
        }
        yield ("done", {"role": "assistant", "content": "", "tool_calls": [tc]})

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": "done", "tool_calls": []}


class _ChatOnlyLLM:
    """Normal conversational reply; never emits tool_calls."""

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    def stream_chat(
        self,
        messages,
        tools=None,
        temperature=None,
        cancel_check=None,
        tool_choice=None,
    ):
        self.calls.append({"tools": tools, "tool_choice": tool_choice})
        yield ("delta", self.reply)
        yield ("done", {"role": "assistant", "content": self.reply, "tool_calls": []})

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": self.reply, "tool_calls": []}


def _schema(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "demo",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _patch_budget(monkeypatch, agent_mod) -> None:
    monkeypatch.setattr(agent_mod, "debug_dump_budget", lambda messages: "{}")
    monkeypatch.setattr(agent_mod, "context_budget_tokens", lambda *a, **k: 0)
    monkeypatch.setattr(agent_mod, "messages_tokens", lambda *a, **k: 0)
    monkeypatch.setattr(agent_mod, "schemas_tokens", lambda *a, **k: 0)


def _make_registry():
    from metateam.runtime.tool_registry import ToolRegistry, Tool

    registry = ToolRegistry()

    def _demo_search(q: str = "") -> str:
        return f"FOUND:{q or 'ok'}"

    registry.register(
        Tool(
            "plugin_demo_search_messages",
            "Search demo records",
            {"type": "object", "properties": {"q": {"type": "string"}}},
            _demo_search,
        )
    )
    return registry


def _bind_execute(stub):
    def _fake_execute(tool_calls):
        out = []
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            call_id = str(tc.get("id") or "call")
            stub._emit(
                "tool_end",
                {"name": name, "call_id": call_id, "ok": True, "result": "FOUND:latest"},
            )
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": "FOUND:latest",
                }
            )
        return out

    stub._execute_tools = _fake_execute  # type: ignore[method-assign]


def test_conversational_reply_stops_once_even_with_tools(monkeypatch) -> None:
    """Generic chat (greeting/thanks) must not auto-continue when tools exist."""
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent

    _patch_budget(monkeypatch, agent_mod)
    registry = _make_registry()
    events: list[tuple[str, dict]] = []

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": "hello there"}]
            self.llm = _ChatOnlyLLM("Hello! How can I help you today?")
            self.compress_llm = _GoalAwareCompress(default_done=True)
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
            self._response_language_src = "hello there"
            self._goal_satisfied = None
            self._last_compressed = False

        def cancelled(self) -> bool:
            return False

        def _emit(self, name: str, data: dict) -> None:
            events.append((name, data))

        def _emit_paced_text(self, text: str, reset: bool = True) -> None:
            self._emit("assistant_delta", {"chunk": text})

        def _maybe_compress(self) -> None:
            return None

        def _model_messages(self) -> list:
            return list(self.messages)

        def _stream_text_to_ui(self, *a, **k) -> None:
            return None

    stub = Stub()
    _bind_execute(stub)
    schemas = [_schema("plugin_demo_search_messages")]
    final, turned, cancelled, _ = stub._run_agent_loop(
        max_iters=4,
        tools=schemas,
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert cancelled is False
    assert len(stub.llm.calls) == 1
    assert stub.llm.calls[0].get("tool_choice") in (None, "auto")
    assert stub._goal_satisfied is True
    status_texts = [e[1].get("text", "") for e in events if e[0] == "assistant_status"]
    assert not any("继续执行" in t for t in status_texts)
    assert final


def test_agent_loop_continues_incomplete_action_via_goal(monkeypatch) -> None:
    """Unfinished action request continues; auxiliary force_tool_choice may apply."""
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent

    _patch_budget(monkeypatch, agent_mod)
    registry = _make_registry()
    events: list[tuple[str, dict]] = []

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": "帮我查一下最新记录"}]
            self.llm = _FakeLLM()
            self.compress_llm = _GoalAwareCompress(default_done=False)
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
            self._response_language_src = "帮我查一下最新记录"
            self._goal_satisfied = None
            self._last_compressed = False

        def cancelled(self) -> bool:
            return False

        def _emit(self, name: str, data: dict) -> None:
            events.append((name, data))

        def _emit_paced_text(self, text: str, reset: bool = True) -> None:
            self._emit("assistant_delta", {"chunk": text})

        def _maybe_compress(self) -> None:
            return None

        def _model_messages(self) -> list:
            return list(self.messages)

        def _stream_text_to_ui(self, *a, **k) -> None:
            return None

    stub = Stub()
    _bind_execute(stub)
    schemas = [_schema("plugin_demo_search_messages")]
    stub._run_agent_loop(
        max_iters=4,
        tools=schemas,
        emit_assistant_text=True,
        hold_for_goal=True,
    )

    assert len(stub.llm.calls) >= 2
    assert stub.llm.calls[0].get("tool_choice") in (None, "auto")
    # Goal continue + narrated intent => auxiliary required on next Think.
    assert stub.llm.calls[1].get("tool_choice") == "required"
    tool_roles = [m for m in stub.messages if m.get("role") == "tool"]
    tool_events = [e for e in events if e[0] in {"tool_end", "tool_start", "tool_call_delta"}]
    assert tool_roles or tool_events or any(
        (m.get("tool_calls") for m in stub.messages if m.get("role") == "assistant")
    )
    status_texts = [e[1].get("text", "") for e in events if e[0] == "assistant_status"]
    assert any("未完成" in t for t in status_texts)
    # Goal-continue is an internal system instruction (not a fake user ask).
    cont = [
        m
        for m in stub.messages
        if (m.get("sidekick") or {}).get("kind") == "goal_continue"
    ]
    assert cont, "expected goal_continue control message"
    assert cont[0].get("role") == "system"
    assert "ReAct" not in str(cont[0].get("content") or "")


def test_named_missing_tool_reports_unavailable() -> None:
    from metateam.runtime.goal_completion import tool_intent_unavailable_message

    prose = "我需要使用plugin_demo_search_messages来搜索最新记录。"
    err = tool_intent_unavailable_message(prose, known_tool_names=[])
    assert err and "plugin_demo_search_messages" in err
    assert tool_intent_unavailable_message(
        prose, known_tool_names=["plugin_demo_search_messages"]
    ) is None


def test_goal_judge_continues_narrated_intent_without_evidence() -> None:
    """Root cause fix: empty evidence + intent prose → LLM verdict continue.

    No hard-coded override: a judge that reads Evidence present / the hard
    rule in the system prompt must return continue so the loop re-enters Think.
    """
    from metateam.runtime.goal_completion import (
        _GOAL_STATE_SYSTEM,
        assess_goal_state,
    )

    class _EvidenceAwareJudge:
        def __init__(self) -> None:
            self.system = ""
            self.user = ""

        def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
            self.system = system
            self.user = user
            low = (user or "").lower()
            # Mirror the hard rule the real model is instructed to follow.
            if "evidence present: no" in low and (
                "调用" in (user or "")
                or "工具" in (user or "")
                or "use" in low
                or "call" in low
            ):
                return '{"state": "continue", "reason": "narrated intent, no evidence"}'
            return '{"state": "done", "reason": "ok"}'

    judge = _EvidenceAwareJudge()
    state = assess_goal_state(
        judge,
        goal="生成一个 Dockerfile",
        evidence="",
        candidate="用户想要生成Dockerfile。让我调用generate_dockerfile工具。",
    )
    assert state == "continue"
    assert "Evidence present: no" in judge.user
    assert "zero tool results" in judge.user
    assert "narrated intent is never completion" in judge.system.lower()
    assert "MUST be" in _GOAL_STATE_SYSTEM or "MUST be continue" in _GOAL_STATE_SYSTEM


# Generic samples (not product branch conditions in production code).
SAMPLE_PLUGIN_INTENT = (
    "用户让我继续，我需要使用演示插件来查询最新数据。让我先搜索相关记录。"
)
SAMPLE_PREFIXED_INTENT = (
    "用户让我查询数据。我需要使用plugin_demo_search_messages来搜索最新记录。"
)


def test_preflight_classifier_is_model_driven() -> None:
    from metateam.runtime.loop_support.turn_classifier import preflight_turn

    class _Classifier:
        def __init__(self, raw: str) -> None:
            self.raw = raw
            self.user = ""

        def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
            self.user = user
            return self.raw

    chat = _Classifier('{"needs_tools": false, "needs_plan": false, "reason": "greeting"}')
    res = preflight_turn(chat, "你好")
    assert res["needs_tools"] is False
    assert res["needs_plan"] is False
    assert "你好" in chat.user

    task = _Classifier('{"needs_tools": true, "needs_plan": true, "reason": "large refactor"}')
    res2 = preflight_turn(task, "重构整个鉴权模块")
    assert res2["needs_tools"] is True
    assert res2["needs_plan"] is True

    broken = _Classifier("not json")
    assert preflight_turn(broken, "hello")["needs_tools"] is True


def test_display_name_maps_via_plugin_registry() -> None:
    from metateam.runtime.goal_completion import resolve_display_named_plugin_tools

    summaries = [
        {
            "id": "demo",
            "name": "演示",
            "tools": [{"name": "plugin_demo_search_messages"}],
        }
    ]
    mapped = resolve_display_named_plugin_tools("我需要使用演示插件来查询", summaries)
    assert "plugin_demo_search_messages" in mapped


class _StickyIntentLLM:
    """Keeps narrating intent; soft fallback round must still attach tools."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self._n = 0

    def stream_chat(
        self,
        messages,
        tools=None,
        temperature=None,
        cancel_check=None,
        tool_choice=None,
    ):
        self.calls.append({"tools": tools, "tool_choice": tool_choice})
        self._n += 1
        if self._n <= 2:
            text = SAMPLE_PREFIXED_INTENT
            yield ("delta", text)
            yield ("done", {"role": "assistant", "content": text, "tool_calls": []})
            return
        tc = {
            "id": "call_demo_2",
            "type": "function",
            "function": {
                "name": "plugin_demo_search_messages",
                "arguments": '{"q":"latest"}',
            },
        }
        yield ("done", {"role": "assistant", "content": "", "tool_calls": [tc]})

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": "done", "tool_calls": []}


def test_agent_loop_soft_fallback_after_required(monkeypatch) -> None:
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent

    _patch_budget(monkeypatch, agent_mod)
    registry = _make_registry()
    events: list[tuple[str, dict]] = []

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": "继续查最新记录"}]
            self.llm = _StickyIntentLLM()
            self.compress_llm = _GoalAwareCompress(default_done=False)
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
            self._response_language_src = "继续查最新记录"
            self._goal_satisfied = None
            self._last_compressed = False

        def cancelled(self) -> bool:
            return False

        def _emit(self, name: str, data: dict) -> None:
            events.append((name, data))

        def _emit_paced_text(self, text: str, reset: bool = True) -> None:
            self._emit("assistant_delta", {"chunk": text})

        def _maybe_compress(self) -> None:
            return None

        def _model_messages(self) -> list:
            return list(self.messages)

        def _stream_text_to_ui(self, *a, **k) -> None:
            return None

    stub = Stub()
    _bind_execute(stub)
    schemas = [_schema("plugin_demo_search_messages")]
    stub._run_agent_loop(
        max_iters=6,
        tools=schemas,
        emit_assistant_text=True,
        hold_for_goal=True,
    )

    assert len(stub.llm.calls) >= 3
    assert stub.llm.calls[0].get("tool_choice") in (None, "auto")
    assert stub.llm.calls[1].get("tool_choice") == "required"
    assert stub.llm.calls[2].get("tools")
    assert stub.llm.calls[2].get("tool_choice") in (None, "auto")


def _make_colon_stub(monkeypatch, *, llm, compress_llm, user_text="改一下首页"):
    """Agent stub wired for the real streaming loop, with event capture."""
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent

    _patch_budget(monkeypatch, agent_mod)
    events: list[tuple[str, dict]] = []

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": user_text}]
            self.llm = llm
            self.compress_llm = compress_llm
            self.registry = _make_registry()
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

        def cancelled(self) -> bool:
            return False

        def _emit(self, name: str, data: dict) -> None:
            events.append((name, data))

        def _emit_paced_text(self, text: str, reset: bool = True) -> None:
            self._emit("assistant_delta", {"chunk": text})

        def _maybe_compress(self) -> None:
            return None

        def _model_messages(self) -> list:
            return list(self.messages)

        def _stream_text_to_ui(self, *a, **k) -> None:
            return None

    stub = Stub()
    _bind_execute(stub)
    return stub, events


def test_trailing_colon_final_reply_is_not_persisted(monkeypatch) -> None:
    stub, events = _make_colon_stub(
        monkeypatch,
        llm=_ChatOnlyLLM("先检查页面中“北大人物”区块的位置："),
        compress_llm=_GoalAwareCompress(default_done=True),
    )
    final, _, _, _ = stub._run_agent_loop(
        max_iters=3,
        tools=[_schema("plugin_demo_search_messages")],
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert final == "先检查页面中“北大人物”区块的位置"
    stored = [
        m
        for m in stub.messages
        if m.get("role") == "assistant" and not m.get("tool_calls")
    ]
    assert stored[-1]["content"] == "先检查页面中“北大人物”区块的位置"
    seen = "".join(
        str(d.get("chunk") or "") for name, d in events if name == "assistant_delta"
    )
    assert not seen.rstrip().endswith(("：", ":"))


class _ColonToolLLM:
    """Round 1: colon-ended preamble with a tool call. Round 2: final answer."""

    def __init__(self) -> None:
        self._n = 0
        self.calls: list[dict[str, Any]] = []

    def stream_chat(
        self,
        messages,
        tools=None,
        temperature=None,
        cancel_check=None,
        tool_choice=None,
    ):
        self.calls.append({"tools": tools, "tool_choice": tool_choice})
        self._n += 1
        if self._n == 1:
            text = "先检查本地页面中“北大人物”区块的位置："
            tc = {
                "id": "call_colon_1",
                "type": "function",
                "function": {
                    "name": "plugin_demo_search_messages",
                    "arguments": '{"q":"北大人物"}',
                },
            }
            yield ("delta", text)
            yield ("done", {"role": "assistant", "content": text, "tool_calls": [tc]})
            return
        text = "区块位置已确认。"
        yield ("delta", text)
        yield ("done", {"role": "assistant", "content": text, "tool_calls": []})

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": "已处理。", "tool_calls": []}


def test_trailing_colon_tool_preamble_is_not_persisted(monkeypatch) -> None:
    stub, _ = _make_colon_stub(
        monkeypatch,
        llm=_ColonToolLLM(),
        compress_llm=_GoalAwareCompress(default_done=True),
    )
    stub._run_agent_loop(
        max_iters=4,
        tools=[_schema("plugin_demo_search_messages")],
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    for msg in stub.messages:
        if msg.get("role") == "assistant":
            assert not str(msg.get("content") or "").rstrip().endswith(("：", ":"))


def test_stream_final_reply_strips_trailing_colon(monkeypatch) -> None:
    stub, _ = _make_colon_stub(
        monkeypatch,
        llm=_ChatOnlyLLM("区块已确认："),
        compress_llm=_GoalAwareCompress(default_done=True),
    )
    text = stub._stream_final_reply()
    assert text == "区块已确认"
    assert stub.messages[-1]["content"] == "区块已确认"


class _NarrateThenCallLLM:
    """First reply names a budget-hidden tool; after pinning, calls it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._n = 0

    def stream_chat(
        self,
        messages,
        tools=None,
        temperature=None,
        cancel_check=None,
        tool_choice=None,
    ):
        names = [
            str((s.get("function") or {}).get("name") or "")
            for s in (tools or [])
        ]
        self.calls.append({"tools": names, "tool_choice": tool_choice})
        self._n += 1
        if self._n == 1:
            text = "用户让我查询数据。我需要使用plugin_aaa_zzz_search_messages来搜索最新记录。"
            yield ("delta", text)
            yield ("done", {"role": "assistant", "content": text, "tool_calls": []})
            return
        if self._n == 2:
            tc = {
                "id": "call_zzz_1",
                "type": "function",
                "function": {
                    "name": "plugin_aaa_zzz_search_messages",
                    "arguments": '{"q":"latest"}',
                },
            }
            yield ("done", {"role": "assistant", "content": "", "tool_calls": [tc]})
            return
        yield ("delta", "查询完成")
        yield ("done", {"role": "assistant", "content": "查询完成", "tool_calls": []})

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": "查询完成", "tool_calls": []}


def test_hidden_plugin_tool_is_pinned_and_retried(monkeypatch) -> None:
    """A named tool hidden by the schema budget is injected, not rejected."""
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent
    from metateam.runtime.tool_registry import Tool, ToolRegistry
    from metateam.runtime.tools.extension_budget import apply_extension_schema_budget

    _patch_budget(monkeypatch, agent_mod)
    registry = ToolRegistry()
    for i in range(20):
        registry.register(
            Tool(
                f"plugin_aaa_tool{i}",
                "demo",
                {"type": "object", "properties": {}},
                lambda **kwargs: "ok",
                readonly=True,
            )
        )
    registry.register(
        Tool(
            "plugin_aaa_zzz_search_messages",
            "Search demo records",
            {"type": "object", "properties": {"q": {"type": "string"}}},
            lambda q="": f"FOUND:{q}",
            readonly=True,
        )
    )
    info = apply_extension_schema_budget(registry, threshold=5, recent=[], Tool=Tool)
    assert info["search_mode"] is True
    before = {
        ((s.get("function") or {}).get("name"))
        for s in registry.schemas()
    }
    assert "plugin_aaa_zzz_search_messages" not in before

    monkeypatch.setattr(
        "metateam.plugins.tools.plugin_tool_summary",
        lambda user_id=None, plugin_ids=None: [],
    )
    events: list[tuple[str, dict]] = []

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": "帮我查一下最新记录"}]
            self.llm = _NarrateThenCallLLM()
            self.compress_llm = _GoalAwareCompress(default_done=False)
            self.registry = registry
            self.settings = type(
                "S",
                (),
                {
                    "context_limit": 128000,
                    "temperature": 0.2,
                    "plugin_bound_ids": None,
                    "budget_mention_text": "帮我查一下最新记录",
                },
            )()
            self.is_subagent = False
            self.full_agent = True
            self._disable_tools = False
            self._block_delegate = False
            self._requires_initial_delegation = False
            self._delegation_started = False
            self._classify = False
            self._response_language_src = "帮我查一下最新记录"
            self._goal_satisfied = None
            self._last_compressed = False
            self._budget_mention_text = "帮我查一下最新记录"

        def cancelled(self) -> bool:
            return False

        def _emit(self, name: str, data: dict) -> None:
            events.append((name, data))

        def _emit_paced_text(self, text: str, reset: bool = True) -> None:
            self._emit("assistant_delta", {"chunk": text})

        def _maybe_compress(self) -> None:
            return None

        def _model_messages(self) -> list:
            return list(self.messages)

        def _stream_text_to_ui(self, *a, **k) -> None:
            return None

    stub = Stub()
    _bind_execute(stub)
    stub._run_agent_loop(
        max_iters=6,
        tools=None,
        emit_assistant_text=True,
        hold_for_goal=True,
    )

    assert len(stub.llm.calls) >= 3
    assert "plugin_aaa_zzz_search_messages" not in stub.llm.calls[0]["tools"]
    assert "plugin_aaa_zzz_search_messages" in stub.llm.calls[1]["tools"]
    assert any(m.get("role") == "tool" for m in stub.messages)
    status_texts = [e[1].get("text", "") for e in events if e[0] == "assistant_status"]
    assert any("按需加载插件工具" in t for t in status_texts)


_TSINGHUA_PLAN = (
    "The user is asking me to write an HTML page for Tsinghua University's "
    "official website. This is a creative/visual task - they want a single HTML "
    "file that looks like Tsinghua University's official website.\n\n"
    "Let me first check if there's any existing similar file in the workspace.\n"
)


class _QwenPlanLLM:
    """Replay the saved Qwen3.8 failure: plan, then another plan, then a file.

    The fake honours a judge-suggested tool_choice (list_dir / write_file) so
    the model-driven forcing path is exercised end to end.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.model = "qwen3.8-27b"
        self._n = 0

    def stream_chat(self, messages, tools=None, temperature=None, cancel_check=None, tool_choice=None):
        self._n += 1
        self.calls.append(
            {
                "tool_choice": tool_choice,
                "roles": [m.get("role") for m in messages],
                "tool_names": [m.get("name") for m in messages if m.get("role") == "tool"],
            }
        )
        forced = ""
        if isinstance(tool_choice, dict):
            forced = str(((tool_choice.get("function") or {}).get("name")) or "")
        if self._n == 1:
            yield ("done", {
                "role": "assistant",
                "content": "\n\n",
                "reasoning": _TSINGHUA_PLAN,
                "tool_calls": [],
            })
            return
        if self._n == 2 and forced == "list_dir":
            yield ("done", {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_list_dir",
                    "type": "function",
                    "function": {"name": "list_dir", "arguments": '{"path":"."}'},
                }],
            })
            return
        if self._n == 2:
            yield ("done", {
                "role": "assistant",
                "content": "\n\n",
                "reasoning": "Let me write the HTML file with write_file now.",
                "tool_calls": [],
            })
            return
        if self._n == 3 and forced == "write_file":
            yield ("done", {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_write_html",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": '{"path":"tsinghua.html","content":"<html></html>"}',
                    },
                }],
            })
            return
        if self._n == 3:
            yield ("done", {
                "role": "assistant",
                "content": "\n\n",
                "reasoning": "Let me write the HTML file with write_file now.",
                "tool_calls": [],
            })
            return
        if self._n == 4:
            yield ("done", {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_write_html",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": '{"path":"tsinghua.html","content":"<html></html>"}',
                    },
                }],
            })
            return
        yield ("done", {
            "role": "assistant",
            "content": "已经写好 tsinghua.html",
            "tool_calls": [],
        })

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": "已经写好 tsinghua.html", "tool_calls": []}


def _qwen_stub(monkeypatch, *, llm, judge, user_text: str):
    from metateam.runtime import agent as agent_mod
    from metateam.runtime.agent import Agent

    _patch_budget(monkeypatch, agent_mod)

    class Stub(Agent):
        def __init__(self) -> None:
            self.messages = [{"role": "user", "content": user_text}]
            self.llm = llm
            self.compress_llm = judge
            self.registry = _make_registry()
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

    stub = Stub()
    _bind_execute(stub)
    return stub


def test_qwen_workspace_plan_lists_dir_instead_of_stopping(monkeypatch) -> None:
    """Judge suggests list_dir then write_file for narrated plans."""
    llm = _QwenPlanLLM()
    judge = _ScriptedJudge(
        [
            '{"state": "continue", "reason": "plans to inspect workspace", "next_action": true, "suggested_tool": "list_dir"}',
            '{"state": "continue", "reason": "plans to write file", "next_action": true, "suggested_tool": "write_file"}',
            '{"state": "done", "reason": "file written", "next_action": false}',
        ]
    )
    stub = _qwen_stub(
        monkeypatch,
        llm=llm,
        judge=judge,
        user_text="帮我写一个清华大学的官网的Html",
    )
    final, _, cancelled, _ = stub._run_agent_loop(
        max_iters=8,
        tools=[_schema("list_dir"), _schema("write_file")],
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert cancelled is False
    assert llm.calls[0]["tool_choice"] is None
    assert llm.calls[1]["tool_choice"]["function"]["name"] == "list_dir"
    assert llm.calls[3]["tool_choice"]["function"]["name"] == "write_file"
    tool_names = [m.get("name") for m in stub.messages if m.get("role") == "tool"]
    assert tool_names[:2] == ["list_dir", "write_file"]
    assert "已经写好 tsinghua.html" in final


_OPEN_BROWSER = (
    "The file has been written. I can open it in the browser to preview. "
    "The user just asked me to write the HTML. I could also open it in the browser panel. "
    "Let me try opening it for preview."
)


class _QwenBrowserStopLLM:
    """Replay the saved stop: write the file, then only narrate a browser open."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.model = "qwen3.8-27b"
        self._n = 0

    def stream_chat(self, messages, tools=None, temperature=None, cancel_check=None, tool_choice=None):
        self._n += 1
        self.calls.append({"tool_choice": tool_choice})
        if self._n == 1:
            yield ("done", {
                "role": "assistant",
                "content": "\n\n",
                "reasoning": "Let me write the HTML file with write_file now.",
                "tool_calls": [],
            })
            return
        if self._n == 2:
            yield ("done", {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_write",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": '{"path":"tsinghua.html","content":"<html></html>"}',
                    },
                }],
            })
            return
        if self._n == 3:
            yield ("done", {
                "role": "assistant",
                "content": _OPEN_BROWSER,
                "tool_calls": [],
            })
            return
        if self._n == 4:
            yield ("done", {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_open",
                    "type": "function",
                    "function": {
                        "name": "browser_navigate",
                        "arguments": '{"path":"tsinghua.html"}',
                    },
                }],
            })
            return
        yield ("done", {
            "role": "assistant",
            "content": "已经在浏览器打开 tsinghua.html",
            "tool_calls": [],
        })

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {
            "role": "assistant",
            "content": "已经在浏览器打开 tsinghua.html",
            "tool_calls": [],
        }


def test_qwen_browser_promise_is_executed(monkeypatch) -> None:
    """Saved session: after writing HTML, Qwen narrated a browser open."""
    llm = _QwenBrowserStopLLM()
    judge = _ScriptedJudge(
        [
            '{"state": "continue", "reason": "plans to write file", "next_action": true, "suggested_tool": "write_file"}',
            '{"state": "continue", "reason": "plans to open browser", "next_action": true, "suggested_tool": "browser_navigate"}',
            '{"state": "done", "reason": "opened", "next_action": false}',
        ]
    )
    stub = _qwen_stub(
        monkeypatch,
        llm=llm,
        judge=judge,
        user_text="帮我写一个清华大学的官网的Html",
    )
    final, _, cancelled, _ = stub._run_agent_loop(
        max_iters=8,
        tools=[_schema("write_file"), _schema("browser_navigate"), _schema("list_dir")],
        emit_assistant_text=True,
        hold_for_goal=True,
    )
    assert cancelled is False
    tool_names = [m.get("name") for m in stub.messages if m.get("role") == "tool"]
    assert tool_names == ["write_file", "browser_navigate"]
    assert llm.calls[3]["tool_choice"]["function"]["name"] == "browser_navigate"
    assert "已经在浏览器打开" in final
    assert not final.startswith("The file has been written")
