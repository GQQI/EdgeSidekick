"""In-flight live snapshot used when re-attaching to a streaming session."""
from __future__ import annotations

import threading
from types import SimpleNamespace

from metateam.api.sse import gate_replay_events
from metateam.runtime.agent.core import Agent


def _bare_agent() -> Agent:
    agent = object.__new__(Agent)
    agent._abandoned = False
    agent._live_lock = threading.Lock()
    agent._live_state = {
        "active": False,
        "text": "",
        "reasoning": "",
        "text_parts": [],
        "reasoning_parts": [],
        "text_streaming": False,
        "reasoning_streaming": False,
        "tools": {},
        "updated_at": 0.0,
    }
    return agent


def test_live_state_tracks_reasoning_and_text_prefix():
    agent = _bare_agent()
    Agent._track_live_state(agent, "turn_start", {"text": "hi"})
    Agent._track_live_state(agent, "assistant_reasoning_delta", {"chunk": "先想"})
    Agent._track_live_state(agent, "assistant_reasoning_delta", {"chunk": "一下"})
    Agent._track_live_state(agent, "assistant_delta", {"chunk": "你"})
    Agent._track_live_state(agent, "assistant_delta", {"chunk": "好"})

    snap = Agent.live_snapshot(agent)
    assert snap["active"] is True
    assert snap["reasoning"] == "先想一下"
    assert snap["reasoning_streaming"] is True
    assert snap["text"] == "你好"
    assert snap["text_streaming"] is True

    # A new round resets the live buffers, not just appends.
    Agent._track_live_state(agent, "assistant_reasoning_delta", {"chunk": "", "reset": True})
    Agent._track_live_state(agent, "assistant_delta", {"chunk": "", "reset": True})
    snap = Agent.live_snapshot(agent)
    assert snap["reasoning"] == ""
    assert snap["text"] == ""


def test_live_state_merges_streamed_tool_into_started_tool():
    agent = _bare_agent()
    Agent._track_live_state(agent, "turn_start", {})
    Agent._track_live_state(
        agent,
        "tool_call_delta",
        {
            "index": 0,
            "id": "",
            "name": "read_file",
            "arguments_delta": '{"path":',
        },
    )
    Agent._track_live_state(
        agent,
        "tool_call_delta",
        {
            "index": 0,
            "id": "call_1",
            "name": "read_file",
            "arguments_delta": '"a.txt"}',
        },
    )
    snap = Agent.live_snapshot(agent)
    assert len(snap["tools"]) == 1
    assert snap["tools"][0]["callId"] == "call_1"
    assert snap["tools"][0]["argsRaw"] == '{"path":"a.txt"}'

    Agent._track_live_state(
        agent,
        "tool_start",
        {
            "call_id": "call_1",
            "name": "read_file",
            "args": {"path": "a.txt"},
            "summary": "读取 a.txt",
        },
    )
    snap = Agent.live_snapshot(agent)
    assert len(snap["tools"]) == 1
    assert snap["tools"][0]["status"] == "running"
    assert snap["tools"][0]["args"] == {"path": "a.txt"}

    Agent._track_live_state(
        agent,
        "tool_end",
        {"call_id": "call_1", "name": "read_file", "ok": True, "result": "alpha"},
    )
    snap = Agent.live_snapshot(agent)
    assert snap["tools"][0]["status"] == "done"
    assert snap["tools"][0]["result"] == "alpha"


def test_gate_replay_includes_live_snapshot_for_busy_session(monkeypatch):
    class _FakeAgent:
        agent_id = "agent_live"
        settings = SimpleNamespace(demo_mode=False)

        def live_snapshot(self):
            return {
                "active": True,
                "text": "正在回答",
                "reasoning": "已经想过一半",
                "text_streaming": True,
                "reasoning_streaming": False,
                "tools": [],
            }

        def canvas_tree(self):
            return []

    sess = SimpleNamespace(id="sess_live", busy=True, agent=_FakeAgent())
    monkeypatch.setattr(
        "metateam.api.sse.STORE.runtime_snapshot",
        lambda _sess: {
            "busy": True,
            "pending_approvals": [],
            "pending_asks": [],
            "pending_plugin_interactions": [],
            "pending_plans": [],
            "active_plan": None,
            "live_subagents": [],
        },
    )
    events = gate_replay_events(sess)
    types = [e["type"] for e in events]
    assert "live_snapshot" in types
    snap = next(e for e in events if e["type"] == "live_snapshot")["data"]
    assert snap["reasoning"] == "已经想过一半"
    assert snap["text"] == "正在回答"


def test_gate_replay_omits_live_snapshot_when_idle(monkeypatch):
    class _FakeAgent:
        agent_id = "agent_idle"
        settings = SimpleNamespace(demo_mode=False)

        def live_snapshot(self):  # pragma: no cover - must not be consulted
            raise AssertionError("idle session must not replay live state")

        def canvas_tree(self):
            return []

    sess = SimpleNamespace(id="sess_idle", busy=False, agent=_FakeAgent())
    monkeypatch.setattr(
        "metateam.api.sse.STORE.runtime_snapshot",
        lambda _sess: {
            "busy": False,
            "pending_approvals": [],
            "pending_asks": [],
            "pending_plugin_interactions": [],
            "pending_plans": [],
            "active_plan": None,
            "live_subagents": [],
        },
    )
    events = gate_replay_events(sess)
    assert all(e["type"] != "live_snapshot" for e in events)
