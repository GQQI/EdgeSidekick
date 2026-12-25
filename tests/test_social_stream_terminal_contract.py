"""Contract tests for social empty-content / browser_open regressions.

These assert the source invariants that caused:
  - UI showing socialEmptyReply after a real reply / error
  - homepage jump when browser_open re-fired without a fresh URL
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_stream_chat_does_not_empty_final_after_error():
    src = _read("ui/src/api/chat.ts")
    assert "let sawError = false" in src
    assert "if (!sawFinal && !aborted && !sawError)" in src
    # final must be delivered before reader.cancel
    assert "handlers.onFinal(String(ev.data?.text" in src
    cancel_idx = src.find("await reader.cancel()")
    on_final_idx = src.find("handlers.onFinal(String(ev.data?.text")
    assert 0 < on_final_idx < cancel_idx


def test_social_execution_waits_for_goal_before_closing_tasks():
    social = _read("ui/src/social/shellRunOne.ts")
    assert "shouldAutoCompleteExecution" not in social
    assert 'anyEv?.type === "goal_settled"' in social
    assert "doneTasksForExecution" in social
    agent_dir = ROOT / "src/metateam/runtime/agent"
    agent = "\n".join(p.read_text(encoding="utf-8") for p in sorted(agent_dir.glob("*.py")))
    assert "hold_for_goal" in agent
    assert "turn_requires_completion" not in agent


def test_social_on_final_keeps_streamed_text():
    src = _read("ui/src/social/shellRunOne.ts")
    assert "lastGoodBuf" in src
    assert "paintedKeep" in src
    assert 'slot.stage === "error"' in src
    # Browser preview state moved to the slot/sidebar bridge.
    assert "setBrowserCard" in src
    assert "openSocialBrowserSidebar" in src


def test_browser_open_reveal_only_does_not_renavigate():
    agent = _read("src/metateam/runtime/agent/agent_execute.py")
    assert '"reveal_only": not bool(nav_url)' in agent
    social = _read("ui/src/social/shellRunOne.ts")
    assert "revealOnly" in social
    assert "stale" in social.lower() or "homepage" in social.lower()
    browser = _read("ui/src/hooks/useBrowserSandbox.ts") + _read(
        "ui/src/components/BrowserPanel.tsx"
    )
    assert "skipRewind" in browser or "tgtIsHome" in browser


def test_observe_defaults_are_viewport_first():
    obs = _read("src/metateam/browser/observe/core.py") + _read(
        "src/metateam/browser/observe/ops.py"
    )
    assert "limit: int = 40" in obs
    assert "expand: int = 0" in obs
    assert "in_viewport" in obs
    ops = _read("src/metateam/browser/observe/ops.py")
    assert "def observe_page" in ops
