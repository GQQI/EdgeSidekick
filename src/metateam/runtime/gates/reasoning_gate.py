"""Show each round's thinking in full unless the whole round is a restatement.

Reasoning models often reopen every tool round with the same status sentence
("Let me continue downloading the remaining images…"). Each round is a
separate completion, so the model keeps producing it; the loop cannot prevent
that, but it can avoid painting an identical thought twice.

The gate holds a round's reasoning until it says something the previous round
did not. A pure restatement (or a shorter prefix of it) is dropped. Once the
round diverges, the WHOLE round is released — never just the tail after the
shared prefix. Cutting the opening made real thinking look truncated in the
UI and silently dropped it from history.

Equality ignores layout (whitespace, punctuation, emoji), so a re-wrapped or
re-punctuated copy still matches, and no language-specific character list is
involved.
"""

from __future__ import annotations

from ...core.repetition import normalize_content_text


class ReasoningRoundGate:
    """Forward a round's reasoning, or drop it when it is a full restatement."""

    def __init__(self, previous: str = "") -> None:
        self._previous = normalize_content_text(previous)
        self._pending = ""
        self._pending_norm = ""
        self._released = not self._previous

    @property
    def suppressed(self) -> bool:
        """True when the round never said anything beyond the previous one."""
        return not self._released

    def observe(self, piece: str) -> str:
        """Return text to show now (``""`` while the round adds nothing)."""
        if not piece:
            return ""
        if self._released:
            return piece
        self._pending += piece
        self._pending_norm += normalize_content_text(piece)
        if self._previous.startswith(self._pending_norm):
            # Still a prefix of the previous thought: it adds nothing yet.
            return ""
        self._released = True
        released, self._pending = self._pending, ""
        self._pending_norm = ""
        return released

    def flush(self) -> str:
        """Finish the round. A full restatement yields nothing."""
        self._pending = ""
        self._pending_norm = ""
        return ""


def dedupe_reasoning_round(previous: str, current: str) -> str:
    """Whole-block variant for non-streaming responses and stored messages.

    Returns the complete current round when it contributes anything new; only
    a round fully covered by the previous one is suppressed.
    """
    gate = ReasoningRoundGate(previous)
    released = gate.observe(str(current or "").strip())
    if not released:
        return ""
    return released + gate.flush()
