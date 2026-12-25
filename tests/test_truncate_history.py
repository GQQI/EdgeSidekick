"""Edit → resend cuts history on real user turns, including internal prompts."""
from metateam.session.store.persist import SessionPersistMixin


class _Agent:
    def __init__(self, messages):
        self.messages = list(messages)
        self._archived_messages = []
        self.agent_tree_cleared = False

    def clear_canvas_forest(self):
        self.agent_tree_cleared = True


class _Sess:
    def __init__(self, messages):
        self.agent = _Agent(messages)
        self.agent_tree = [{"n": 1}]
        self.updated_at = 0


class _Store(SessionPersistMixin):
    def __init__(self, sess):
        self._sess = sess

    def get(self, session_id):
        return self._sess

    def persist(self, session_id):
        return "ok"


def test_truncate_counts_real_user_turns_not_internal_prompts():
    sess = _Sess([
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "a"},
        {"role": "user", "content": "[Plan step 1] hidden", "sidekick_internal": True},
        {"role": "user", "content": "second"},
        {"role": "assistant", "content": "b"},
    ])
    assert _Store(sess).truncate_before_user_turn("s", 1) is True
    assert [m["content"] for m in sess.agent.messages] == [
        "first",
        "a",
        "[Plan step 1] hidden",
    ]
    assert sess.agent._archived_messages == []
    assert sess.agent_tree == []
    assert sess.agent.agent_tree_cleared is True
