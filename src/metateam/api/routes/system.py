"""Health, bootstrap, model, and memory."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from ...core.hostinfo import network_available

from ...core.config import get_settings
from ...services.memory import (
    library_from_payload,
    load_library,
    read_memory,
    save_library,
    write_memory,
)
from ...services.model_config import load_model_config, select_model_role, update_model_config
from ...services.app_prefs import auto_approve_tools, code_verify_mode, code_verify_scope, load_app_prefs, save_app_prefs, mcp_in_chat, plugins_in_chat
from ...services.local_auth import get_token
from ...services.store import STORE
from ...services.user_auth import auth_status, needs_setup
from ...services.workspace_store import get_active_workspace
from ..http import require_loopback
from ..schemas import (
    MemoryLibraryUpdate,
    MemoryUpdate,
    ModelSelect,
    ModelUpdate,
    PrefsUpdate,
)

router = APIRouter(tags=["system"])


class SpeakJudgeBody(BaseModel):
    name: str = ""
    duty: str = ""
    user_text: str = ""
    prior: list[dict[str, str]] = Field(default_factory=list)
    history: list[dict[str, str]] = Field(default_factory=list)
    addressed: bool = False
    greeting: bool = False
    capability: bool = False
    context: str = ""
    workspace: str = ""


@router.post("/api/social/speak-judge")
def api_speak_judge(body: SpeakJudgeBody) -> dict[str, Any]:
    from ...services.systemone import judge_speak

    return judge_speak(
        name=body.name,
        duty=body.duty,
        user_text=body.user_text,
        prior=body.prior,
        history=body.history,
        addressed=body.addressed,
        greeting=body.greeting,
        capability=body.capability,
        context=body.context,
        workspace=body.workspace,
    )


@router.post("/api/presence")
def api_presence() -> dict[str, bool]:
    """The open window is still here. Due schedules may run for this user."""
    from ...services.tenant_context import get_user_id
    from ...extensions.schedule.presence import note_presence

    note_presence(get_user_id())
    return {"ok": True}


@router.post("/api/presence/leave")
def api_presence_leave() -> dict[str, bool]:
    """The window was closed or hidden. Do not start more scheduled work."""
    from ...services.tenant_context import get_user_id
    from ...extensions.schedule.presence import clear_presence

    clear_presence(get_user_id())
    return {"ok": True}


@router.get("/api/health")
def health() -> dict[str, Any]:
    s = get_settings()
    active = get_active_workspace()
    configured = bool(active.get("configured"))
    demo = bool(s.demo_mode)
    try:
        cfg = load_model_config()
        demo = not cfg.any_key_set()
    except Exception:
        pass
    return {
        "ok": True,
        "online": network_available(),
        "demo": demo,
        "model": s.model,
        "base_url": s.base_url,
        "provider": getattr(s, "provider", ""),
        "workspace": str(active.get("path") or ""),
        "workspace_configured": configured,
        "thinking_enabled": getattr(s, "thinking_enabled", False),
        "reasoning_effort": getattr(s, "reasoning_effort", ""),
        "context_limit": s.context_limit,
        "compress_trigger_ratio": s.compress_trigger_ratio,
        "allow_shell": bool(getattr(s, "allow_shell", False)),
        "shell_sandbox": bool(getattr(s, "shell_sandbox", True)),
        "mcp_enabled": bool(getattr(s, "mcp_enabled", True)),
        "mcp_in_chat": mcp_in_chat(),
        "plugins_in_chat": plugins_in_chat(),
        "auto_approve_tools": auto_approve_tools(),
        "code_verify_mode": code_verify_mode(),
        "code_verify_scope": code_verify_scope(),
        "auth_register": True,
    }


@router.get("/api/prefs")
def get_prefs() -> dict[str, Any]:
    return load_app_prefs()


@router.put("/api/prefs")
def put_prefs(body: PrefsUpdate) -> dict[str, Any]:
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    cfg = save_app_prefs(patch)
    if "auto_approve_tools" in patch:
        STORE.apply_auto_approve_tools(bool(cfg.get("auto_approve_tools")))
    return {
        "status": "ok",
        **cfg,
        # Effective values: a workspace override wins over the account default.
        "code_verify_mode": code_verify_mode(),
        "code_verify_scope": code_verify_scope(),
    }


@router.get("/api/bootstrap")
def bootstrap(request: Request) -> dict[str, Any]:
    require_loopback(request)
    status = auth_status()
    if status["needs_setup"]:
        return {
            **status,
            "token": get_token(),
            "token_header": "X-Sidekick-Token",
            "auth_required": False,
        }
    return {
        **status,
        "token": None,
        "token_header": "X-Sidekick-Token",
        "auth_required": True,
    }


@router.get("/api/model")
def get_model() -> dict[str, Any]:
    return load_model_config().masked()


@router.put("/api/model")
def put_model(body: ModelUpdate) -> dict[str, Any]:
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    cfg = update_model_config(patch)
    STORE.refresh_settings(rebind_llm=True, rebind_workspace=False)
    mode = "demo" if cfg.demo_mode else "api"
    _, model_name, _, _ = cfg.resolve(cfg.main)
    return {
        "status": "ok",
        "config": cfg.masked(),
        "note": (
            "已保存（Demo 模式）。"
            if cfg.demo_mode
            else f"已保存并生效（{mode} · {model_name or 'model'}）。"
        ),
    }


@router.patch("/api/model/select")
def patch_model_select(body: ModelSelect) -> dict[str, Any]:
    try:
        cfg = select_model_role(body.role, body.provider_id, body.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    STORE.refresh_settings(rebind_llm=True, rebind_workspace=False)
    _, model_name, _, _ = cfg.resolve(
        cfg.main if body.role == "main" else cfg.subagent if body.role == "subagent" else cfg.compress
    )
    return {
        "status": "ok",
        "config": cfg.masked(),
        "note": f"已切换 {body.role} → {model_name}",
    }


@router.get("/api/memory")
def api_memory() -> dict[str, str]:
    s = get_settings()
    return {"content": read_memory(s.memory_file, max_chars=100_000)}


@router.put("/api/memory")
def api_memory_put(body: MemoryUpdate) -> dict[str, str]:
    s = get_settings()
    write_memory(s.memory_file, body.content)
    return {"status": "ok"}


@router.get("/api/memory/library")
def api_memory_library() -> dict[str, Any]:
    s = get_settings()
    return load_library(s.memory_file).to_dict()


@router.put("/api/memory/library")
def api_memory_library_put(body: MemoryLibraryUpdate) -> dict[str, Any]:
    s = get_settings()
    lib = library_from_payload({"version": body.version, "categories": body.categories})
    saved = save_library(s.memory_file, lib)
    return {"status": "ok", "library": saved.to_dict()}
