"""Whether a person's window is open.

The scheduler must not run work after the last window closes. A heartbeat
while the page is visible marks that user present. Closing or hiding the
window clears it, and overdue tasks stay due until the next heartbeat.
"""

from __future__ import annotations

import threading
import time

PRESENCE_TTL_SEC = 20.0

_lock = threading.Lock()
_seen: dict[str, float] = {}


def note_presence(user_id: str, now: float | None = None) -> None:
    uid = (user_id or "").strip()
    if not uid:
        return
    with _lock:
        _seen[uid] = time.time() if now is None else now


def clear_presence(user_id: str) -> None:
    uid = (user_id or "").strip()
    if not uid:
        return
    with _lock:
        _seen.pop(uid, None)


def client_present(user_id: str, now: float | None = None) -> bool:
    uid = (user_id or "").strip()
    if not uid:
        return False
    moment = time.time() if now is None else now
    with _lock:
        seen = _seen.get(uid, 0.0)
    return moment - seen <= PRESENCE_TTL_SEC
