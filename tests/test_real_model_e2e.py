"""Real-model regression smoke tests (opt-in).

Run with a reachable OpenAI-compatible endpoint:

    SIDEKICK_RUN_REAL_E2E=1 \
    SIDEKICK_E2E_BASE_URL=http://172.18.129.32:19990/v1 \
    SIDEKICK_E2E_MODEL=qwen3.8-27B \
    SIDEKICK_E2E_API_KEY=sk-test \
    python -m pytest tests/test_real_model_e2e.py -q

Skipped by default so normal CI stays fast and offline.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def _enabled() -> bool:
    return os.environ.get("SIDEKICK_RUN_REAL_E2E", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


pytestmark = pytest.mark.skipif(
    not _enabled(), reason="set SIDEKICK_RUN_REAL_E2E=1 to run real-model E2E"
)


def _llm(tmp_path: Path):
    from metateam.core.config import Settings
    from metateam.runtime.llm import LLM

    base_url = os.environ.get("SIDEKICK_E2E_BASE_URL", "").strip()
    model = os.environ.get("SIDEKICK_E2E_MODEL", "").strip()
    api_key = os.environ.get("SIDEKICK_E2E_API_KEY", "sk-test").strip()
    if not base_url or not model:
        pytest.skip("set SIDEKICK_E2E_BASE_URL and SIDEKICK_E2E_MODEL")
    settings = Settings(
        workspace=tmp_path,
        demo_mode=False,
        api_key=api_key,
        base_url=base_url,
        model=model,
        thinking_enabled=False,
        reasoning_effort="",
    )
    return LLM(settings, model=model, max_tokens=512), model


def test_preflight_separates_greeting_from_tool_task(tmp_path: Path) -> None:
    from metateam.runtime.loop_support.turn_classifier import preflight_turn

    llm, _ = _llm(tmp_path)
    greeting = preflight_turn(llm, "你好")
    assert greeting["needs_tools"] is False

    task = preflight_turn(llm, "帮我写一个 HTML 登录页面并保存到 login.html")
    assert task["needs_tools"] is True


def test_goal_judge_marks_announced_next_action_as_continue(tmp_path: Path) -> None:
    from metateam.runtime.loop_support.goal.verdict import assess_goal_verdict

    llm, _ = _llm(tmp_path)
    verdict = assess_goal_verdict(
        llm,
        goal="在浏览器打开登录页并完成表单校验测试",
        evidence=(
            "Actions this turn:\n"
            "browser_navigate x1 (last ok): ok\n"
            "browser_click x1 (last ok): ok"
        ),
        candidate="空表单校验已通过。接着测试短密码校验。",
        tool_names=["browser_navigate", "browser_click", "browser_input", "read_file"],
    )
    assert verdict["state"] == "continue"
    assert verdict["next_action"] is True


def test_model_emits_native_tool_call_for_workspace_listing(tmp_path: Path) -> None:
    (tmp_path / "hello.txt").write_text("hi\n", encoding="utf-8")
    llm, _ = _llm(tmp_path)
    tools = [
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "List files in a workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "default": "."}},
                    "required": [],
                },
            },
        }
    ]
    msg = llm.chat(
        [
            {"role": "system", "content": "Use tools when the user asks about files."},
            {"role": "user", "content": "列出当前工作区有哪些文件"},
        ],
        tools=tools,
        tool_choice="auto",
        temperature=0.0,
    )
    calls = msg.get("tool_calls") or []
    assert calls, "model did not emit a native tool_call"
    assert calls[0]["function"]["name"] == "list_dir"
