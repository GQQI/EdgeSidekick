"""Stopping a turn must not erase the context it already gathered.

The UI stop button aborts the stream, the server cancels the agent, and the
user then sends "继续". Everything the paused turn read or ran before the stop
is context for that next instruction; only an unfinished tool-call chain has
to be repaired so the provider accepts the history.
"""
from __future__ import annotations

import json
from pathlib import Path

from metateam.core.config import Settings
from metateam.runtime.agent import Agent

EVIDENCE = "EVIDENCE_MARKER_123"


class _PauseLLM:
    """Round 1: read a file. Round 2: simulate the user's stop.

    Any later call is the resumed turn; it records the history it was given.
    """

    def __init__(self, doc: Path) -> None:
        self.doc = doc
        self.calls = 0
        self.agent = None
        self.resumed_messages: list[dict] | None = None

    def close_active_stream(self) -> None:
        return None

    def stream_chat(self, messages, tools=None, temperature=None, cancel_check=None, tool_choice=None):
        self.calls += 1
        if self.calls == 1:
            tc = {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "read_file",
                    "arguments": json.dumps({"path": str(self.doc)}),
                },
            }
            yield ("delta", "我先读一下文档：")
            yield (
                "done",
                {"role": "assistant", "content": "我先读一下文档：", "tool_calls": [tc]},
            )
            return
        if self.calls == 2:
            self.agent.request_cancel()
            raise RuntimeError("cancelled by user")
        self.resumed_messages = [dict(m) for m in messages]
        answer = f"根据刚才读到的 {EVIDENCE}，结论如下。"
        yield ("delta", answer)
        yield ("done", {"role": "assistant", "content": answer, "tool_calls": []})

    def chat(self, messages, tools=None, temperature=None, tool_choice=None):
        return {"role": "assistant", "content": "done", "tool_calls": []}

    def complete_text(self, *args, **kwargs):
        return '{"state": "done", "plan": false}'


def _agent(tmp_path: Path) -> tuple[Agent, _PauseLLM]:
    doc = tmp_path / "doc.md"
    doc.write_text(f"{EVIDENCE}\nline2\n", encoding="utf-8")
    settings = Settings(
        root=tmp_path,
        workspace=tmp_path,
        demo_mode=False,
        api_key="stub",
        base_url="http://127.0.0.1:9/v1",
        model="stub",
        mcp_enabled=False,
    )
    agent = Agent(settings)
    agent.session_id = None
    llm = _PauseLLM(doc)
    llm.agent = agent
    agent.llm = llm
    agent.compress_llm = llm
    return agent, llm


def test_stopped_turn_keeps_its_evidence_for_the_next_turn(tmp_path: Path) -> None:
    agent, llm = _agent(tmp_path)

    first = agent.run("读一下 doc.md 并总结", mode="agent", skip_plan=True, do_review=False)
    assert first.cancelled is True

    tool_rows = [m for m in agent.messages if m.get("role") == "tool"]
    assert tool_rows, "the read_file result gathered before the stop must stay"
    assert EVIDENCE in str(tool_rows[0]["content"])
    # The interrupted round is kept and its call is answered, so a provider
    # accepts the history instead of rejecting a dangling tool_call.
    assistant = [m for m in agent.messages if m.get("role") == "assistant"]
    assert any(m.get("tool_calls") for m in assistant)
    answered = {str(m.get("tool_call_id")) for m in tool_rows}
    for m in assistant:
        for tc in m.get("tool_calls") or []:
            assert str(tc.get("id")) in answered

    second = agent.run("继续", mode="agent", skip_plan=True, do_review=False)
    assert second.cancelled is False
    seen = "\n".join(str(m.get("content") or "") for m in (llm.resumed_messages or []))
    assert EVIDENCE in seen, "the resumed turn must see what the paused turn read"
    assert "用户已停止本轮生成" not in seen, "stop control stays internal"
