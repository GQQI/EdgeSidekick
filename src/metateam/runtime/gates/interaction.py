"""Block a plugin tool until the plugin's own page answers.

The plugin tool runs in a short-lived subprocess, so it cannot wait for its
UI itself. The host emits ``plugin_request``, opens the plugin page, and
blocks the agent worker on this gate. The page answers through
``POST /api/sessions/{id}/plugin-interactions/{request_id}`` (bridge:
``window.sidekick.respond``); the value is handed to the tool as
``params["_interaction"]``.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PluginInteractionRequest:
    id: str
    plugin_id: str
    plugin_name: str
    tool: str
    kind: str
    prompt: str
    params: dict[str, Any]
    slot: str = ""
    created_at: float = field(default_factory=time.time)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "plugin_id": self.plugin_id,
            "plugin_name": self.plugin_name,
            "tool": self.tool,
            "kind": self.kind,
            "prompt": self.prompt,
            "params": self.params,
            "slot": self.slot,
            "created_at": self.created_at,
        }


class PluginInteractionGate:
    """One in-flight plugin dialog at a time; parallel workers share the gate."""

    def __init__(self, timeout_sec: float = 300.0) -> None:
        self.timeout_sec = timeout_sec
        self._lock = threading.Lock()
        self._ui_lock = threading.Lock()
        self._events: dict[str, threading.Event] = {}
        self._values: dict[str, Any] = {}
        self._cancelled: dict[str, bool] = {}
        self._pending: dict[str, PluginInteractionRequest] = {}

    def serialize_ui(self) -> threading.Lock:
        return self._ui_lock

    def request(
        self,
        request_id: str,
        *,
        plugin_id: str,
        plugin_name: str,
        tool: str,
        kind: str,
        prompt: str,
        params: dict[str, Any],
        slot: str = "",
    ) -> Any | None:
        """Return the page's answer, or None on timeout/cancel."""
        ev = threading.Event()
        req = PluginInteractionRequest(
            id=request_id,
            plugin_id=plugin_id,
            plugin_name=plugin_name,
            tool=tool,
            kind=kind,
            prompt=prompt,
            params=dict(params or {}),
            slot=slot,
        )
        with self._lock:
            self._events[request_id] = ev
            self._pending[request_id] = req
            self._values.pop(request_id, None)
            self._cancelled.pop(request_id, None)
        ok = ev.wait(timeout=self.timeout_sec)
        with self._lock:
            value = self._values.pop(request_id, None) if ok else None
            cancelled = bool(self._cancelled.pop(request_id, False))
            self._events.pop(request_id, None)
            self._pending.pop(request_id, None)
        if not ok or cancelled:
            return None
        return value

    def respond(self, request_id: str, value: Any) -> bool:
        """Resolve a pending request. False when it already timed out."""
        with self._lock:
            ev = self._events.get(request_id)
            if ev is None:
                return False
            self._values[request_id] = value
            ev.set()
            return True

    def cancel_all(self) -> None:
        with self._lock:
            ids = list(self._events.keys())
        for request_id in ids:
            with self._lock:
                ev = self._events.get(request_id)
                if ev is None:
                    continue
                self._cancelled[request_id] = True
                ev.set()

    def pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [req.public() for req in self._pending.values()]
