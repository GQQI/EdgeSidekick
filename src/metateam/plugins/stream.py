"""Long-lived, per-session plugin stream.

A plugin page (through the host bridge) and the agent share one hub:

* ``publish`` pushes an event to every SSE subscriber (plugin pages).
* ``to_agent=True`` also drops the event into an inbox that the agent loop
  drains at the next LLM round, so the assistant reacts mid-turn instead of
  waiting for the next user message.
* Tool progress from the plugin subprocess is published here too.

The ring is in-memory and bounded; durable activity still goes through
``session.plugin_events`` (Phase 1 ``sidekick.emit``).
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable, Optional

from ..core.events import new_id

RING_CAP = 300
SUB_QUEUE_CAP = 200
INBOX_CAP = 80


class PluginStreamHub:
    def __init__(self, session_id: str = "") -> None:
        self.session_id = session_id
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._subs: dict[int, queue.Queue[dict[str, Any] | None]] = {}
        self._next_sub = 0
        self._inbox: list[dict[str, Any]] = []
        self._inbox_lock = threading.Lock()
        # plugin_id -> active streaming tool writers (host -> subprocess stdin)
        self._tools: dict[str, list[dict[str, Any]]] = {}

    def publish(self, event: dict[str, Any], *, to_agent: bool = False) -> dict[str, Any]:
        payload = {
            "id": str(event.get("id") or new_id("pstream")),
            "session_id": str(event.get("session_id") or self.session_id or ""),
            "plugin_id": str(event.get("plugin_id") or ""),
            "plugin_name": str(event.get("plugin_name") or "")[:80],
            "type": str(event.get("type") or "event")[:40],
            "summary": str(event.get("summary") or "")[:240],
            "data": event.get("data"),
            "at": float(event.get("at") or time.time()),
        }
        with self._lock:
            self._events = [*self._events, payload][-RING_CAP:]
            subs = list(self._subs.values())
        for sub in subs:
            try:
                sub.put_nowait(payload)
            except queue.Full:
                try:
                    sub.get_nowait()
                except queue.Empty:
                    pass
                try:
                    sub.put_nowait(payload)
                except queue.Full:
                    pass
        if to_agent and payload["plugin_id"]:
            with self._inbox_lock:
                self._inbox = [*self._inbox, payload][-INBOX_CAP:]
        return payload

    def subscribe(
        self, backlog: int = 60
    ) -> tuple[queue.Queue[dict[str, Any] | None], Callable[[], None]]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=SUB_QUEUE_CAP)
        with self._lock:
            sub_id = self._next_sub
            self._next_sub += 1
            self._subs[sub_id] = q
            replay = list(self._events[-max(0, backlog) :]) if backlog else []
        for item in replay:
            try:
                q.put_nowait(item)
            except queue.Full:
                break

        def unsubscribe() -> None:
            with self._lock:
                self._subs.pop(sub_id, None)
            try:
                q.put_nowait(None)
            except queue.Full:
                pass

        return q, unsubscribe

    def drain_agent(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._inbox_lock:
            if not self._inbox:
                return []
            rows = self._inbox[-max(1, int(limit)) :]
            self._inbox = []
        return rows

    def bind_tool(self, plugin_id: str, writer: Any) -> dict[str, Any]:
        """Register a running streaming tool's stdin writer."""
        rec = {"plugin_id": plugin_id, "writer": writer}
        with self._lock:
            self._tools.setdefault(plugin_id, []).append(rec)
        return rec

    def unbind_tool(self, plugin_id: str, rec: dict[str, Any]) -> None:
        with self._lock:
            rows = self._tools.get(plugin_id) or []
            self._tools[plugin_id] = [r for r in rows if r is not rec]
            if not self._tools[plugin_id]:
                self._tools.pop(plugin_id, None)

    def send_to_tool(self, plugin_id: str, payload: dict[str, Any]) -> int:
        """Write one message into every running streaming tool of this plugin."""
        with self._lock:
            rows = list(self._tools.get(plugin_id) or [])
        sent = 0
        for rec in rows:
            try:
                rec["writer"](payload)
                sent += 1
            except Exception:  # noqa: BLE001
                continue
        return sent


_HUBS: dict[str, PluginStreamHub] = {}
_HUBS_LOCK = threading.Lock()


def hub_for_session(session_id: str) -> PluginStreamHub:
    """One hub per session id, shared by every settings clone/subagent."""
    sid = str(session_id or "").strip()
    if not sid:
        return PluginStreamHub("")
    with _HUBS_LOCK:
        hub = _HUBS.get(sid)
        if hub is None:
            hub = PluginStreamHub(sid)
            _HUBS[sid] = hub
        return hub


def plugin_stream_for(settings: Any, session_id: str = "") -> PluginStreamHub:
    """Attach the session hub to a settings object (clone-safe reference)."""
    sid = str(session_id or "").strip()
    hub = hub_for_session(sid) if sid else getattr(settings, "plugin_stream", None)
    if not isinstance(hub, PluginStreamHub):
        hub = PluginStreamHub(sid)
    try:
        setattr(settings, "plugin_stream", hub)
    except Exception:  # noqa: BLE001
        pass
    if sid and not hub.session_id:
        hub.session_id = sid
    return hub
