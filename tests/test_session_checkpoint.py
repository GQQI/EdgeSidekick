import json
from pathlib import Path

from metateam.core.config import Settings
from metateam.session.store.core import SessionStore
from metateam.session.store.model import ChatSession


def test_checkpoint_and_full_restore(tmp_path: Path) -> None:
    settings = Settings(root=tmp_path, workspace=tmp_path, demo_mode=True, api_key="")

    class FakeAgent:
        is_subagent = False

        def __init__(self) -> None:
            self.messages = [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "read the long doc"},
            ]
            self._archived_messages = []
            self.settings = settings

        def full_transcript(self):
            return list(self.messages)

        def canvas_tree(self):
            return []

    store = SessionStore(settings)
    sess = ChatSession(id="sess_ckpt", agent=FakeAgent())
    store._sessions[sess.id] = sess
    path = store.checkpoint(sess.id)
    assert path and Path(path).exists()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    assert data["messages"][-1]["content"] == "read the long doc"
    assert store.checkpoint(sess.id) is None

    sess.agent.messages.append(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "function": {"name": "read_file", "arguments": "{}"}}
            ],
        }
    )
    sess.agent.messages.append(
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "1|hello"}
    )
    assert store.checkpoint(sess.id)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    assert data["messages"][-1]["role"] == "tool"

    restored = SessionStore(settings).get("sess_ckpt")
    assert restored is not None
    assert len(restored.agent.messages) == len(data["messages"])
    assert restored.agent.messages[-1]["role"] == "tool"
