"""Session CRUD, gates, and transcript rewind."""

from __future__ import annotations

import asyncio
import json
import queue
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from ...core.events import new_id
from ...runtime.context import context_budget_tokens, messages_tokens, schemas_tokens
from ...session.store.lifecycle import WorkspaceBusyError
from ...services.store import STORE
from ..http import require_session
from ..sse import SSE_HEADERS
from ..schemas import (
    ApprovalDecision,
    AskAnswer,
    PlanConfirm,
    ReplayBody,
    SessionCreate,
    TruncateBody,
    WorkspaceSet,
)

router = APIRouter(tags=["sessions"])


class PluginEventBody(BaseModel):
    plugin_id: str = ""
    topic: str = ""
    summary: str = ""
    data: Any = None


class PluginStreamBody(BaseModel):
    plugin_id: str = ""
    type: str = "event"
    summary: str = ""
    data: Any = None
    to_agent: bool = True
    durable: bool = False
    # Route into a running streaming tool's stdin instead of the chat stream.
    to_tool: bool = False


def _installed_plugin(plugin_id: str):
    """Validate a plugin id from a sandboxed page (installed + enabled)."""
    try:
        from ...plugins.store import get_installed

        plugin = get_installed(plugin_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(404, "插件不存在或不可用") from exc
    if not plugin.enabled:
        raise HTTPException(409, "插件未启用")
    return plugin


def _bounded_data(data: Any, limit: int = 4096) -> Any:
    try:
        if len(json.dumps(data, ensure_ascii=False)) > limit:
            return None
    except Exception:  # noqa: BLE001
        return None
    return data


class PluginInteractionAnswer(BaseModel):
    value: Any = None


@router.get("/api/sessions")
def list_sessions(
    page: int = 1,
    page_size: int = 20,
    workspace: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    return STORE.list(page=page, page_size=page_size, workspace=workspace, workspace_id=workspace_id)


def _workspace_ref(ws: str) -> dict[str, Any] | None:
    if not ws:
        return None
    from ...services.tenant_context import workspace_settings_key

    return {
        "path": ws,
        "name": ws.rsplit("/", 1)[-1].rsplit("\\", 1)[-1],
        "id": workspace_settings_key(ws),
    }


@router.post("/api/sessions")
def create_session(body: SessionCreate = SessionCreate()) -> dict[str, Any]:
    try:
        sess = STORE.create(workspace=body.workspace or None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    ws = str(getattr(sess.agent.settings, "workspace", "") or "")
    return {
        "id": sess.id,
        "demo": sess.agent.settings.demo_mode,
        "workspace": _workspace_ref(ws),
    }


@router.post("/api/sessions/{session_id}/workspace")
def bind_session_workspace(session_id: str, body: WorkspaceSet) -> dict[str, Any]:
    """Pin one chat to a folder. Other chats keep the folder they already have."""
    sess = require_session(session_id)
    target = (body.path or body.name or "").strip()
    if not target:
        raise HTTPException(400, "缺少项目路径")
    try:
        STORE.bind_workspace(sess, target)
    except WorkspaceBusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    STORE.persist(sess.id)
    ws = str(getattr(sess.agent.settings, "workspace", "") or "")
    return {"id": sess.id, "workspace": _workspace_ref(ws)}


@router.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    sess = require_session(session_id)
    schemas = sess.agent.registry.schemas()
    budget = context_budget_tokens(sess.agent.messages, schemas)
    snap = STORE.runtime_snapshot(sess)
    # The in-memory agent knows about workers already spawned in this turn.
    # Prefer it over the prior persisted tree while a stopped worker unwinds.
    live_tree = sess.agent.canvas_tree()
    ws = str(getattr(sess.agent.settings, "workspace", "") or "")
    return {
        "id": sess.id,
        "title": sess.title,
        "workspace": _workspace_ref(ws),
        "messages": STORE.ui_messages(sess),
        "tokens": budget,
        "messages_tokens": messages_tokens(sess.agent.messages),
        "schemas_tokens": schemas_tokens(schemas),
        "limit": sess.agent.settings.context_limit,
        "tools": sess.agent.registry.names(),
        "demo": sess.agent.settings.demo_mode,
        "agent_tree": live_tree or getattr(sess, "agent_tree", None) or [],
        "plugin_events": list(getattr(sess, "plugin_events", None) or [])[-100:],
        **snap,
    }


@router.post("/api/sessions/{session_id}/plugin-events")
def append_plugin_event(session_id: str, body: PluginEventBody) -> dict[str, Any]:
    """Record one activity event emitted by a plugin's sandboxed page.

    The next agent turn gets a bounded digest of events newer than
    ``plugin_events_seen_at``; the chat timeline gets the same event.
    """
    sess = require_session(session_id)
    plugin_id = (body.plugin_id or "").strip()
    summary = (body.summary or "").strip()[:240]
    if not plugin_id or not summary:
        raise HTTPException(400, "缺少插件或摘要")
    plugin = _installed_plugin(plugin_id)
    data = _bounded_data(body.data)
    event = {
        "id": new_id("pev"),
        "session_id": sess.id,
        "plugin_id": plugin_id,
        "plugin_name": plugin.manifest.name,
        "topic": (body.topic or "").strip()[:48],
        "summary": summary,
        "data": data,
        "at": time.time(),
    }
    STORE.append_plugin_event(session_id, event)
    return event


@router.get("/api/sessions/{session_id}/plugin-stream")
async def plugin_stream_events(session_id: str) -> EventSourceResponse:
    """Long-lived stream of plugin/session events for plugin pages."""
    sess = require_session(session_id)
    from ...plugins.stream import plugin_stream_for

    hub = plugin_stream_for(sess.agent.settings, sess.id)
    q, unsubscribe = hub.subscribe()
    loop = asyncio.get_event_loop()

    async def gen():
        try:
            while True:
                try:
                    item = await loop.run_in_executor(None, q.get, True, 15.0)
                except queue.Empty:
                    yield {"event": "ping", "data": "{}"}
                    continue
                if item is None:
                    break
                yield {
                    "event": str(item.get("type") or "message"),
                    "data": json.dumps(item, ensure_ascii=False),
                }
        finally:
            unsubscribe()

    return EventSourceResponse(gen(), headers=SSE_HEADERS)


@router.post("/api/sessions/{session_id}/plugin-stream")
def publish_plugin_stream(session_id: str, body: PluginStreamBody) -> dict[str, Any]:
    """Plugin page → session → agent. Also fanned out to plugin subscribers."""
    sess = require_session(session_id)
    plugin_id = (body.plugin_id or "").strip()
    if not plugin_id:
        raise HTTPException(400, "缺少插件")
    plugin = _installed_plugin(plugin_id)
    from ...plugins.stream import plugin_stream_for

    event = {
        "id": new_id("pstream"),
        "session_id": sess.id,
        "plugin_id": plugin_id,
        "plugin_name": plugin.manifest.name,
        "type": (body.type or "event").strip()[:40],
        "summary": (body.summary or "").strip()[:240],
        "data": _bounded_data(body.data),
        "at": time.time(),
    }
    hub = plugin_stream_for(sess.agent.settings, sess.id)
    if body.to_tool:
        delivered = hub.send_to_tool(
            plugin_id,
            {
                "type": event["type"],
                "summary": event["summary"],
                "data": event["data"],
                "at": event["at"],
            },
        )
        return {**event, "to_tool": True, "delivered": delivered}
    if body.durable and event["summary"]:
        STORE.append_plugin_event(
            session_id,
            {
                "id": new_id("pev"),
                "session_id": sess.id,
                "plugin_id": plugin_id,
                "plugin_name": plugin.manifest.name,
                "topic": event["type"],
                "summary": event["summary"],
                "data": event["data"],
                "at": event["at"],
            },
        )
    return hub.publish(event, to_agent=bool(body.to_agent))


@router.delete("/api/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, Any]:
    if not STORE.delete(session_id):
        raise HTTPException(404, "session not found")
    from ...services.scheduler import SCHEDULES
    from ...services.tenant_context import get_user_id

    SCHEDULES.pause_for_session(get_user_id(), session_id)
    return {"status": "ok", "session_id": session_id}


def _session_workspace_path(session_id: str):
    """Folder this chat is pinned to — undo stacks are per-workspace."""
    from pathlib import Path

    sess = STORE.get(session_id)
    if not sess:
        return None
    raw = getattr(getattr(sess.agent, "settings", None), "workspace", None)
    if not raw:
        return None
    try:
        return Path(raw).expanduser().resolve()
    except Exception:
        return None


@router.post("/api/sessions/{session_id}/truncate")
def truncate_session(session_id: str, body: TruncateBody) -> dict[str, Any]:
    require_session(session_id)
    file_undo: dict[str, Any] | None = None
    if body.restore_files:
        from ...services import fs_undo

        try:
            file_undo = fs_undo.undo_to_turn(
                session_id,
                body.keep_user_turns,
                workspace=_session_workspace_path(session_id),
            )
        except Exception as exc:
            raise HTTPException(500, f"file restore failed: {exc}") from exc
    try:
        ok = STORE.truncate_before_user_turn(session_id, body.keep_user_turns)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not ok:
        raise HTTPException(404, "session not found")
    sess = STORE.get(session_id)
    out: dict[str, Any] = {
        "status": "ok",
        "session_id": session_id,
        "keep_user_turns": body.keep_user_turns,
        "messages": len(sess.agent.messages) if sess else 0,
        "restore_files": body.restore_files,
    }
    if file_undo is not None:
        out["file_undo"] = file_undo
    return out


@router.post("/api/sessions/{session_id}/replay")
def replay_session(session_id: str, body: ReplayBody) -> dict[str, Any]:
    """Restore files to a turn's confirmation point and drop that turn's work.

    The client re-sends ``user_text`` so the agent re-executes the plan.
    """
    require_session(session_id)
    from ...services import fs_undo

    ws = _session_workspace_path(session_id)
    user_text = fs_undo.turn_user_text(session_id, body.user_turn, workspace=ws)
    file_undo: dict[str, Any] | None = None
    if body.restore_files:
        try:
            file_undo = fs_undo.undo_to_turn(session_id, body.user_turn, workspace=ws)
        except Exception as exc:
            raise HTTPException(500, f"file restore failed: {exc}") from exc
    try:
        ok = STORE.truncate_before_user_turn(session_id, body.user_turn)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not ok:
        raise HTTPException(404, "session not found")
    sess = STORE.get(session_id)
    out: dict[str, Any] = {
        "status": "ok",
        "session_id": session_id,
        "user_turn": body.user_turn,
        "keep_user_turns": body.user_turn,
        "user_text": user_text,
        "messages": len(sess.agent.messages) if sess else 0,
        "restore_files": body.restore_files,
    }
    if file_undo is not None:
        out["file_undo"] = file_undo
    return out


@router.post("/api/sessions/{session_id}/plugin-interactions/{request_id}")
def answer_plugin_interaction(
    session_id: str, request_id: str, body: PluginInteractionAnswer
) -> dict[str, Any]:
    """Resolve a plugin_request emitted while a plugin tool was blocked."""
    require_session(session_id)
    ok = STORE.answer_plugin_interaction(session_id, request_id, body.value)
    if not ok:
        raise HTTPException(409, "这个插件确认已超时或已处理")
    return {"status": "ok", "request_id": request_id}


@router.post("/api/sessions/{session_id}/stop")
def stop_session(session_id: str) -> dict[str, Any]:
    if not STORE.stop(session_id):
        raise HTTPException(404, "session not found")
    return {"status": "ok", "session_id": session_id}


@router.post("/api/sessions/{session_id}/approvals/{approval_id}")
def decide_approval(session_id: str, approval_id: str, body: ApprovalDecision) -> dict[str, Any]:
    require_session(session_id)
    STORE.decide_approval(
        session_id,
        approval_id,
        body.approved,
        remember=bool(body.remember),
        patch_args=body.patch_args,
    )
    return {
        "status": "ok",
        "approval_id": approval_id,
        "approved": body.approved,
        "remember": bool(body.remember) and bool(body.approved),
    }


@router.post("/api/sessions/{session_id}/asks/{ask_id}")
def answer_ask(session_id: str, ask_id: str, body: AskAnswer) -> dict[str, Any]:
    require_session(session_id)
    choice = (body.choice or "").strip()
    if not choice and not (body.text or "").strip():
        raise HTTPException(400, "choice or text required")
    STORE.answer_ask(
        session_id,
        ask_id,
        choice=choice or "custom",
        text=body.text or "",
        option_label=body.option_label or "",
    )
    return {
        "status": "ok",
        "ask_id": ask_id,
        "choice": choice or "custom",
    }


@router.post("/api/sessions/{session_id}/plans/{plan_id}")
def confirm_plan(session_id: str, plan_id: str, body: PlanConfirm) -> dict[str, Any]:
    require_session(session_id)
    STORE.decide_plan(
        session_id,
        plan_id,
        bool(body.approved),
        summary=body.summary,
        tasks=body.tasks,
    )
    return {
        "status": "ok",
        "plan_id": plan_id,
        "approved": bool(body.approved),
    }


@router.post("/api/sessions/{session_id}/save")
def api_save(session_id: str) -> dict[str, str]:
    path = STORE.persist(session_id)
    if not path:
        raise HTTPException(404, "session not found")
    return {"path": path}
