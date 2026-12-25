from __future__ import annotations

from metateam.runtime.agent_history import (
    AgentHistoryMixin,
    is_cancel_control_text,
    strip_cancel_control,
)


class _Hist(AgentHistoryMixin):
    def __init__(self, messages):
        self.messages = messages


def test_internal_plan_step() -> None:
    h = _Hist([])
    assert h._is_internal_message({"role": "user", "content": "[Plan step 1] go"})
    assert h._is_internal_message({"role": "user", "sidekick_internal": True, "content": "x"})
    assert not h._is_internal_message({"role": "user", "content": "real question"})


def _asst(text: str, *call_ids: str) -> dict:
    return {
        "role": "assistant",
        "content": text,
        "tool_calls": [{"id": cid, "function": {"name": "read_file"}} for cid in call_ids],
    }


def _tool(call_id: str, content: str) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "name": "read_file", "content": content}


def test_seal_cancelled_completes_open_chain_without_dropping_turn() -> None:
    h = _Hist(
        [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "do it"},
            _asst("working", "c1"),
        ]
    )
    text = h._seal_cancelled_turn("partial")
    assert text == "partial"
    assert "用户已停止" not in text
    # The assistant round stays; only its unanswered call is closed.
    assert h.messages[1]["role"] == "user"
    assert h.messages[2]["role"] == "assistant"
    assert h.messages[2].get("tool_calls")
    assert h.messages[3]["role"] == "tool"
    assert h.messages[3]["tool_call_id"] == "c1"
    assert "cancelled" in h.messages[3]["content"]
    assert h.messages[-2]["role"] == "assistant"
    assert h.messages[-2]["content"] == "partial"
    assert h.messages[-1]["role"] == "system"
    assert h.messages[-1].get("sidekick_internal") is True
    assert "用户已停止" in h.messages[-1]["content"]


def test_seal_cancelled_keeps_completed_tool_evidence() -> None:
    """Everything gathered before the stop is context for the next turn."""
    h = _Hist(
        [
            {"role": "user", "content": "review the docs"},
            _asst("reading", "c1"),
            _tool("c1", "DOC BODY"),
            _asst("checking more", "c2"),
            _tool("c2", "SEARCH HITS"),
        ]
    )
    assert h._seal_cancelled_turn("") == ""
    assert [m["content"] for m in h.messages if m.get("role") == "tool"] == [
        "DOC BODY",
        "SEARCH HITS",
    ]
    assert h.messages[0]["content"] == "review the docs"
    assert h.messages[-1].get("sidekick_internal") is True


def test_seal_cancelled_answers_chain_before_late_text() -> None:
    """A partial text round after an interrupted call must not hide the gap."""
    h = _Hist(
        [
            {"role": "user", "content": "go"},
            _asst("", "c1", "c2"),
            _tool("c1", "FIRST"),
            {"role": "assistant", "content": "late text"},
        ]
    )
    h._seal_cancelled_turn("")
    contents = [m.get("content") for m in h.messages]
    assert contents == ["go", "", "FIRST", "ERROR: cancelled before the result was recorded", "late text", h.messages[-1]["content"]]
    assert h.messages[3]["tool_call_id"] == "c2"


def test_strip_cancel_control_removes_injected_notice() -> None:
    body = (
        "真实官网的北大人物正常显示了。\n\n"
        "（用户已停止本轮生成。请等待下一条用户指令；"
        "不要继续或恢复刚才未完成的任务。）"
    )
    cleaned = strip_cancel_control(body)
    assert "北大人物" in cleaned
    assert "用户已停止" not in cleaned
    assert is_cancel_control_text(
        "（用户已停止本轮生成。请等待下一条用户指令；不要继续或恢复刚才未完成的任务。）"
    )


def test_scrub_history_removes_poisoned_assistant() -> None:
    h = _Hist(
        [
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "content": (
                    "继续修复\n\n（用户已停止本轮生成。请等待下一条用户指令；"
                    "不要继续或恢复刚才未完成的任务。）"
                ),
            },
        ]
    )
    h._scrub_cancel_notices_in_history()
    assert h.messages[-1]["content"] == "继续修复"


def test_repair_dangling_tool_calls() -> None:
    h = _Hist(
        [
            {"role": "user", "content": "go"},
            {"role": "assistant", "content": "about to act", "tool_calls": [{"id": "c1"}]},
        ]
    )
    h._repair_dangling_tool_calls()
    assert h.messages[0]["role"] == "user"
    assert h.messages[1]["role"] == "assistant"
    assert h.messages[1]["content"] == "about to act"
    assert h.messages[-1].get("sidekick_internal") is True
    assert "已中断" in h.messages[-1]["content"]
