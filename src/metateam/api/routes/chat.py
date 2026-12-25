"""Chat SSE + reconnect."""

from __future__ import annotations

import contextvars
import queue
import threading
import time

from fastapi import APIRouter, HTTPException
from sse_starlette.sse import EventSourceResponse

from ...core.events import Event
from ...core.logutil import get_logger, log_exception
from ...runtime.context import context_budget_tokens, messages_tokens
from ...session.store.lifecycle import WorkspaceBusyError
from ...services.store import (
    STORE,
    _summarize_title,
    generate_session_title,
    is_untitled_session,
)
from ..http import require_session
from ..schemas import ChatRequest
from ..sse import event_payload, gate_replay_events, queue_sse, subscribe_bus

router = APIRouter(tags=["chat"])
_log = get_logger("metateam.api.chat")


@router.post("/api/chat")
async def chat_sse(req: ChatRequest) -> EventSourceResponse:
    # Session create builds the agent (skills, tools, grounding). That work
    # must not run on the event loop: a large workspace used to stall every
    # request, including this response, so the browser never saw a reply.
    sess = STORE.get(req.session_id) if req.session_id else None
    if sess is not None and req.workspace:
        try:
            # Binding the folder the session already has is a no-op, so a quick
            # follow-up after a stop is not rejected as a workspace switch.
            STORE.bind_workspace(sess, req.workspace)
        except WorkspaceBusyError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    q: queue.Queue[dict | None] = queue.Queue()
    unsub_box: dict[str, object] = {}

    def worker() -> None:
        nonlocal sess
        if sess is None:
            try:
                sess = STORE.create(workspace=req.workspace or None, social=bool(req.hidden))
                # Social one-shot calls (会话版 group/DM member streams) arrive with a
                # synthetic session id that cannot resolve; the fresh session they
                # force must never surface in the workbench history list.
                if req.hidden:
                    sess.hidden = True
            except Exception as exc:
                log_exception(_log, "session create failed", exc)
                q.put(event_payload("error", {"message": str(exc)}))
                q.put(None)
                return
        # A stop only asks the running turn to unwind; the worker keeps
        # running until the agent loop returns. Serialize turns per session
        # and subscribe only after the previous one is done, so the new
        # stream never replays the old turn's cancelled/final events.
        sess.run_lock.acquire()
        try:
            unsub_box["fn"] = subscribe_bus(sess, q)

            display = (req.display or "").strip()
            title_src = display or req.message
            title_candidate = _summarize_title(title_src)
            # Hidden (social one-shot) sessions are never listed — don't spend an LLM
            # call titling them.
            needs_llm_title = not sess.hidden and (
                is_untitled_session(sess.title) or len(sess.title) < 4
            )
            if title_candidate and needs_llm_title:
                sess.title = title_candidate

            # 会话版 turns (hidden) browse headless with turn-end auto close;
            # set inside the worker thread because tools execute here.
            social_token = None
            if req.hidden:
                try:
                    sess.agent.approval.set_allow_all(True)
                except Exception:
                    pass
                try:
                    from ...services.browser_sandbox import SOCIAL_BROWSING

                    social_token = SOCIAL_BROWSING.set(True)
                except Exception:
                    social_token = None
            try:
                q.put(
                    event_payload(
                        "session",
                        {"session_id": sess.id, "demo": sess.agent.settings.demo_mode},
                        agent_id=sess.agent.agent_id,
                    )
                )
                if needs_llm_title:
                    # Title generation is cosmetic: run it off the critical path
                    # so the first model token is not delayed by an extra LLM call.
                    def _bg_title(
                        _sess=sess,
                        _msg=req.message,
                        _display=display,
                    ) -> None:
                        try:
                            from ...runtime.llm import LLM
                            from ...session.store.titles import (
                                generate_session_title as _gen_title,
                            )

                            settings = _sess.agent.settings.clone()
                            title_model = (
                                getattr(settings, "compress_model", "")
                                or getattr(settings, "model", "")
                            )
                            title_llm = LLM(settings, model=title_model, max_tokens=64)
                            llm_title = _gen_title(title_llm, _msg, display=_display)
                            if not llm_title:
                                return
                            _sess.title = llm_title
                            try:
                                STORE.persist(_sess.id)
                            except Exception:
                                pass
                            try:
                                from ...core.events import Event

                                _sess.bus.emit(
                                    Event(
                                        type="session_title",
                                        data={
                                            "session_id": _sess.id,
                                            "title": llm_title,
                                        },
                                        agent_id=_sess.agent.agent_id,
                                    )
                                )
                            except Exception:
                                pass
                        except Exception as exc:
                            log_exception(
                                _log,
                                f"session title LLM failed for {_sess.id}",
                                exc,
                            )

                    threading.Thread(
                        target=_bg_title, daemon=True, name="session-title"
                    ).start()
                sess.updated_at = time.time()
                sess.stop_requested = False
                sess.busy = True
                try:
                    from ...services.model_config import apply_auto_for_task

                    if apply_auto_for_task(sess.agent.settings, req.message):
                        sess.agent.rebuild_llms()
                except Exception as exc:
                    log_exception(_log, f"auto model selection failed for {sess.id}", exc)
                # The UI explicitly disables tools only for the group decision
                # pass. Execution calls use the same short-lived social session
                # naming convention, so session ids must never decide capability.
                classify = bool(getattr(req, "classify", False))
                disable_tools = bool(getattr(req, "disable_tools", False)) or classify
                # Session binding for MCP / plugins (binding = optional filter).
                # Empty binding = all enabled (auto); non-empty = subset.
                try:
                    from ...runtime.tools.build import (
                        apply_extension_budget_safely,
                        register_mcp_safely,
                        register_plugins_safely,
                    )
                    from ...runtime.tools.extension_budget import normalize_id_list

                    raw_mcp = getattr(req, "mcp_server_ids", None)
                    raw_plugins = getattr(req, "plugin_ids", None)
                    if raw_mcp is not None:
                        mcp_bound = normalize_id_list(raw_mcp)
                        sess.mcp_server_ids = mcp_bound
                    else:
                        mcp_bound = normalize_id_list(getattr(sess, "mcp_server_ids", None))
                    if raw_plugins is not None:
                        plugin_bound = normalize_id_list(raw_plugins)
                        sess.plugin_ids = plugin_bound
                    else:
                        plugin_bound = normalize_id_list(getattr(sess, "plugin_ids", None))

                    setattr(sess.agent.settings, "mcp_bound_ids", mcp_bound)
                    setattr(sess.agent.settings, "plugin_bound_ids", plugin_bound)
                    recent = list(getattr(sess, "recent_tool_successes", None) or [])
                    setattr(sess.agent.settings, "recent_tool_successes", recent)

                    ext_sig = (tuple(mcp_bound), tuple(plugin_bound))
                    ext_ts = float(getattr(sess.agent, "_ext_reg_ts", 0) or 0)
                    need_ext_reg = (
                        getattr(sess.agent, "_ext_binding_sig", None) != ext_sig
                        or (time.time() - ext_ts) > 120.0
                    )
                    if need_ext_reg:
                        register_mcp_safely(
                            sess.agent.registry,
                            settings=sess.agent.settings,
                            server_ids=mcp_bound,
                        )
                        register_plugins_safely(
                            sess.agent.registry,
                            settings=sess.agent.settings,
                            plugin_ids=plugin_bound,
                            interact_fn=sess.agent._plugin_interact,
                            open_ui_fn=sess.agent._open_plugin,
                            stream_fn=sess.agent._plugin_stream_publish,
                            notify_fn=sess.agent._plugin_notify,
                            bind_tool_fn=sess.agent._plugin_tool_bind,
                        )
                        sess.agent._ext_binding_sig = ext_sig
                        sess.agent._ext_reg_ts = time.time()
                    # Budget/hot-set: recent successes prioritize when schemas > threshold.
                    # Also pin tools for plugins/MCP sources named in this user message
                    # (generic mention→plugin matching — avoids dropping the right plugin).
                    setattr(sess.agent.settings, "budget_mention_text", str(req.message or ""))
                    apply_extension_budget_safely(
                        sess.agent.registry,
                        settings=sess.agent.settings,
                        recent=recent,
                        mention_text=str(req.message or ""),
                    )
                except Exception as exc:
                    log_exception(_log, f"MCP/plugin bind failed for {sess.id}", exc)

                # Plugin pages report activity out of band. Hand the agent a
                # bounded digest of what happened since the previous turn;
                # advance the marker only after the turn actually consumed it.
                plugin_turn_started = time.time()
                try:
                    from ...plugins.tools import plugin_activity_digest

                    setattr(
                        sess.agent.settings,
                        "plugin_activity_digest",
                        plugin_activity_digest(
                            list(getattr(sess, "plugin_events", None) or []),
                            float(getattr(sess, "plugin_events_seen_at", 0) or 0),
                            until=plugin_turn_started,
                        ),
                    )
                except Exception as exc:
                    log_exception(_log, f"plugin activity digest failed for {sess.id}", exc)
                try:
                    # Omit and [] both mean the full skill library. A non-empty
                    # list is the only case that hides the other skill_* tools.
                    sess.agent.set_skill_allowlist(req.skill_names)
                except Exception as exc:
                    log_exception(_log, f"skill allowlist failed for {sess.id}", exc)
                result = sess.agent.run(
                    req.message,
                    mode=req.mode or "agent",
                    display=display,
                    disable_tools=disable_tools,
                    skip_plan=bool(req.hidden),
                    block_delegate=bool(getattr(req, "block_delegate", False)),
                    classify=classify,
                )
                try:
                    sess.plugin_events_seen_at = plugin_turn_started
                except Exception:
                    pass
                sess.updated_at = time.time()
                try:
                    path = STORE.persist(sess.id)
                    if not path:
                        _log.error("persist returned None for session %s", sess.id)
                except Exception as exc:
                    log_exception(_log, f"persist failed for {sess.id}", exc)
                try:
                    _schemas = sess.agent.registry.schemas()
                    context_tokens = context_budget_tokens(sess.agent.messages, _schemas)
                except Exception:
                    context_tokens = messages_tokens(result.messages)
                last_reasoning = ""
                for m in reversed(result.messages or []):
                    if m.get("role") == "assistant" and m.get("reasoning"):
                        last_reasoning = str(m.get("reasoning") or "")
                        break
                final_data = {
                    "text": result.text,
                    "reasoning": last_reasoning,
                    "iterations": result.iterations,
                    "tokens": messages_tokens(result.messages),
                    "context_tokens": context_tokens,
                    "context_limit": int(getattr(sess.agent.settings, "context_limit", 0) or 0),
                    "review": result.review,
                    "session_id": sess.id,
                    "cancelled": result.cancelled,
                    "title": sess.title,
                }
                q.put(event_payload("final", final_data, agent_id=sess.agent.agent_id))
                try:
                    sess.agent.bus.emit(
                        Event(type="final", data=final_data, agent_id=sess.agent.agent_id)
                    )
                except Exception as exc:
                    log_exception(_log, f"emit final failed for {sess.id}", exc)
            except Exception as exc:
                log_exception(_log, f"turn failed for {sess.id}", exc)
                try:
                    STORE.persist(sess.id)
                except Exception as persist_exc:
                    log_exception(_log, f"persist after error failed for {sess.id}", persist_exc)
                q.put(event_payload("error", {"message": str(exc)}))
            finally:
                sess.busy = False
                if social_token is not None:
                    try:
                        from ...services.browser_sandbox import SANDBOX

                        SANDBOX.close_agent_owned(lane="social")
                    except Exception:
                        pass
                    try:
                        from ...services.browser_sandbox import SOCIAL_BROWSING

                        SOCIAL_BROWSING.reset(social_token)
                    except Exception:
                        pass
                try:
                    from ...services.shell_job_notify import flush_pending_job_notices

                    flush_pending_job_notices(sess.id)
                except Exception as flush_exc:
                    log_exception(_log, f"flush job notices failed for {sess.id}", flush_exc)
                fn = unsub_box.get("fn")
                if callable(fn):
                    fn()
        finally:
            # Also reached when setup before the inner try failed; the client
            # must still see the stream end instead of hanging forever. The
            # lock is released only after this turn's final event was queued.
            q.put(None)
            sess.run_lock.release()

    def _on_disconnect() -> None:
        fn = unsub_box.get("fn")
        if callable(fn):
            fn()

    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(worker,), daemon=True).start()
    return queue_sse(q, on_disconnect=_on_disconnect)


@router.get("/api/sessions/{session_id}/events")
async def session_events(session_id: str) -> EventSourceResponse:
    """Re-attach to a live turn after refresh. Does not start a new agent run."""
    sess = require_session(session_id)
    q: queue.Queue[dict | None] = queue.Queue()
    unsub = subscribe_bus(sess, q)
    for item in gate_replay_events(sess):
        q.put(item)
    if not sess.busy or sess.stop_requested:
        q.put(
            event_payload(
                "final",
                {
                    "text": "",
                    "session_id": sess.id,
                    "replay": True,
                    "cancelled": False,
                },
                agent_id=sess.agent.agent_id,
            )
        )
        q.put(None)
    return queue_sse(q, on_disconnect=unsub, on_close=unsub)
