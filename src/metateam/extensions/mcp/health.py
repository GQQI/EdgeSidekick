"""MCP server health debounce.

One failing server must not be contacted again on every tool listing.
The dicts are process-local and intentionally mutable so tests can reset them.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

_log = logging.getLogger("metateam.mcp")

_UNHEALTHY_TTL_S = 300.0
_unhealthy_until: dict[str, float] = {}
_unhealthy_reason: dict[str, str] = {}
_unhealthy_announced: set[str] = set()


def _mark_unhealthy(server_id: str, reason: str) -> None:
    sid = (server_id or "").strip() or "unknown"
    _unhealthy_until[sid] = time.monotonic() + _UNHEALTHY_TTL_S
    _unhealthy_reason[sid] = (reason or "unknown error")[:500]
    if sid not in _unhealthy_announced:
        _log.warning(
            "MCP %s marked unhealthy for %.0fs: %s",
            sid,
            _UNHEALTHY_TTL_S,
            _unhealthy_reason[sid],
        )
        _unhealthy_announced.add(sid)


def _clear_unhealthy(server_id: str) -> None:
    sid = (server_id or "").strip() or "unknown"
    _unhealthy_until.pop(sid, None)
    _unhealthy_reason.pop(sid, None)
    _unhealthy_announced.discard(sid)


def _is_unhealthy(server_id: str) -> Optional[str]:
    sid = (server_id or "").strip() or "unknown"
    until = _unhealthy_until.get(sid)
    if until is None:
        return None
    if time.monotonic() >= until:
        _clear_unhealthy(sid)
        return None
    return _unhealthy_reason.get(sid) or "previously failed"


def get_server_health(server_id: str = "") -> dict[str, Any]:
    """Public health snapshot for Settings / prompt honesty."""
    sid = (server_id or "").strip()
    if sid:
        reason = _is_unhealthy(sid)
        return {"id": sid, "ok": reason is None, "error": reason}
    out: dict[str, Any] = {}
    for key in list(_unhealthy_reason.keys()):
        reason = _is_unhealthy(key)
        if reason:
            out[key] = {"ok": False, "error": reason}
    return out
