"""Plugin marketplace, installed plugins, credentials and OAuth."""

from __future__ import annotations

import html
import json
from typing import Any, Optional

import io
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ...plugins import marketplace, oauth
from ...plugins.manifest import CHROME_PANEL, icon_data_uri, readme_text
from ...plugins.ui_host import UI_CSP, UI_MEDIA, UiAssetError, inject_bridge, resolve_ui_asset
from ...plugins.validation import validate_package
from ...plugins.store import (
    DEFAULT_CATEGORY,
    InstalledPlugin,
    PluginError,
    add_plugin_category,
    credential_status,
    current_user,
    delete_plugin_category,
    download_package,
    effective_category,
    get_installed,
    install_from_zip,
    invoke_tool,
    list_categories,
    list_installed,
    list_version_records,
    load_state,
    rename_plugin_category,
    set_active_version,
    set_credentials,
    set_enabled,
    set_plugin_category,
    state_dir_for,
    uninstall,
    uninstall_version,
    verify_credentials,
)

TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "plugins" / "templates" / "hello-plugin"
DOCS_DIR = Path(__file__).resolve().parents[4] / "docs"

router = APIRouter(prefix="/api/plugins", tags=["plugins"])

OAUTH_CALLBACK_PATH = "/api/plugins/oauth/callback"


class InstallBody(BaseModel):
    id: str = ""
    url: str = ""


class GeneratePluginBody(BaseModel):
    task: str = ""


class EnabledBody(BaseModel):
    enabled: Optional[bool] = None
    category: Optional[str] = None


class CategoryAddBody(BaseModel):
    name: str = ""


class CategoryRenameBody(BaseModel):
    old_name: str = ""
    new_name: str = ""


class CredentialsBody(BaseModel):
    values: dict[str, Optional[str]] = Field(default_factory=dict)
    clear: list[str] = Field(default_factory=list)
    verify: bool = True


class SourcesBody(BaseModel):
    sources: list[str] = Field(default_factory=list)


class InvokeBody(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class PluginChatTurn(BaseModel):
    role: str = ""
    content: str = ""


class PluginChatBody(BaseModel):
    message: str = ""
    history: list[PluginChatTurn] = Field(default_factory=list)


class ActiveVersionBody(BaseModel):
    version: str = ""


def _fail(exc: PluginError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _public(plugin: InstalledPlugin, *, detail: bool = False) -> dict[str, Any]:
    offline = marketplace.is_offline_manifest(plugin.manifest)
    versions = list_version_records(plugin.id)
    state = load_state()
    category = effective_category(plugin.state.get("category") or plugin.manifest.category, state)
    out = {
        **plugin.manifest.public(),
        "category": category,
        "manifest_category": plugin.manifest.category,
        "enabled": plugin.enabled,
        # Install channel (upload / url / marketplace) — not package provenance.
        "install_source": plugin.state.get("source", ""),
        "source": plugin.state.get("source", ""),
        "origin": plugin.state.get("origin", ""),
        # Package-declared provenance (来源) mirrored for clients that expect it
        # beside install_source; also present as manifest.public()["source"].
        "package_source": plugin.manifest.source,
        "author": plugin.manifest.author,
        "active_version": plugin.active_version,
        "versions": versions,
        "version_count": len(versions),
        "installed_at": plugin.state.get("installed_at"),
        "updated_at": plugin.state.get("updated_at"),
        "icon": icon_data_uri(plugin.path, plugin.manifest),
        "credential_status": credential_status(plugin),
        "agent_tools": [plugin.manifest.tool_name(t.name) for t in plugin.manifest.tools],
        "offline": offline,
        "tool_count": len(plugin.manifest.tools),
    }
    if detail:
        out["readme"] = readme_text(plugin.path)
        out["validation"] = validate_package(plugin.path).public()
    return out


@router.get("")
def api_plugins() -> list[dict[str, Any]]:
    return [_public(p) for p in list_installed()]


@router.get("/marketplace")
def api_marketplace(refresh: bool = False) -> dict[str, Any]:
    return marketplace.catalog(refresh=refresh)


def _all_categories() -> list[str]:
    cat = marketplace.catalog()
    base: list[str] = list(cat.get("categories") or [])
    for plugin in list_installed():
        base.append(plugin.manifest.category)
        if plugin.state.get("category"):
            base.append(str(plugin.state.get("category")))
    return list_categories(base)


def _category_payload() -> dict[str, Any]:
    return {"categories": _all_categories(), "default_category": DEFAULT_CATEGORY}


@router.get("/categories")
def api_plugin_categories() -> dict[str, Any]:
    return _category_payload()


@router.post("/categories")
def api_plugin_category_add(body: CategoryAddBody) -> dict[str, Any]:
    try:
        name = body.name.strip()
        if not name:
            raise PluginError("分类名称不能为空")
        existing = _all_categories()
        if name in existing:
            raise PluginError("分类已存在")
        add_plugin_category(name)
    except PluginError as exc:
        raise _fail(exc) from exc
    return _category_payload()


@router.put("/categories")
def api_plugin_category_rename(body: CategoryRenameBody) -> dict[str, Any]:
    try:
        old = body.old_name.strip()
        new = body.new_name.strip()
        if not old or not new:
            raise PluginError("分类名称不能为空")
        if old != new and new in _all_categories():
            raise PluginError("分类已存在")
        rename_plugin_category(old, new)
    except PluginError as exc:
        raise _fail(exc) from exc
    return _category_payload()


@router.delete("/categories")
def api_plugin_category_delete(name: str = "") -> dict[str, Any]:
    try:
        if not name.strip():
            raise PluginError("分类名称不能为空")
        delete_plugin_category(name)
    except PluginError as exc:
        raise _fail(exc) from exc
    return _category_payload()


@router.put("/marketplace/sources")
def api_marketplace_sources(body: SourcesBody) -> dict[str, Any]:
    try:
        marketplace.set_sources(body.sources)
    except PluginError as exc:
        raise _fail(exc) from exc
    return marketplace.catalog(refresh=True)


@router.post("/install")
def api_install(body: InstallBody) -> dict[str, Any]:
    try:
        if body.id.strip():
            plugin = marketplace.install_from_marketplace(body.id.strip())
        elif body.url.strip():
            raw = download_package(body.url.strip())
            plugin = install_from_zip(raw, source="url", origin=body.url.strip())
        else:
            raise PluginError("需要提供市场里的插件 id 或插件包下载地址")
    except PluginError as exc:
        raise _fail(exc) from exc
    return _public(plugin, detail=True)


@router.post("/generate")
def api_generate_plugin(body: GeneratePluginBody) -> dict[str, Any]:
    """Kept so an old page gets a clear error instead of a canned package."""
    raise HTTPException(
        400,
        "请使用 /skill plugin-author "
        + (body.task.strip() or "<任务>")
        + "。生成和修改插件都走这个技能。",
    )


@router.post("/upload")
async def api_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    try:
        plugin = install_from_zip(raw, source="upload", origin=file.filename or "")
    except PluginError as exc:
        raise _fail(exc) from exc
    return _public(plugin, detail=True)



def _zip_template() -> bytes:
    root = TEMPLATE_DIR
    if not root.is_dir() or not (root / "manifest.json").is_file():
        raise PluginError("开发模板不可用", 404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.name.startswith(".") or "__pycache__" in path.parts:
                continue
            arc = Path("hello-plugin") / path.relative_to(root)
            zf.write(path, arc.as_posix())
    return buf.getvalue()


@router.get("/template.zip")
def api_plugin_template_zip():
    """Download the hello-plugin sample package as a zip attachment."""
    try:
        raw = _zip_template()
    except PluginError as exc:
        raise _fail(exc) from exc
    return StreamingResponse(
        io.BytesIO(raw),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="hello-plugin.zip"'},
    )




def _zip_installed_package(plugin: InstalledPlugin) -> bytes:
    """Zip the active version as a re-installable package (no user state)."""
    root = plugin.path.resolve()
    if not (root / "manifest.json").is_file():
        raise PluginError("插件包不完整，无法导出", 404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            if any(part in {"__pycache__", ".git", "state", "versions"} for part in rel.parts):
                continue
            if path.name.startswith(".") or path.suffix.lower() in {".pyc", ".pyo"}:
                continue
            arc = Path(plugin.id) / rel
            zf.write(path, arc.as_posix())
    return buf.getvalue()


@router.get("/{plugin_id}/export")
def api_plugin_export(plugin_id: str):
    """Download the active plugin package as a zip attachment.

    Only package files travel: manifest, entry, UI, icon and README. Local
    memory/state stays in the tenant state directory and is never exported.
    """
    try:
        plugin = get_installed(plugin_id)
        raw = _zip_installed_package(plugin)
    except PluginError as exc:
        raise _fail(exc) from exc
    filename = f"{plugin.id}-{plugin.manifest.version}.zip"
    return StreamingResponse(
        io.BytesIO(raw),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/guide")
def api_plugin_guide():
    """Short developer guide (markdown) for custom plugin uploaders."""
    for name in ("plugin-dev-guide.md", "plugin-upload.md", "plugins.md"):
        path = DOCS_DIR / name
        if path.is_file():
            return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")
    raise HTTPException(404, "开发说明不可用")


@router.get("/oauth/callback", response_class=HTMLResponse)
def api_oauth_callback(
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
) -> HTMLResponse:
    ok = False
    try:
        if error:
            raise PluginError(oauth.explain_provider_error(error, error_description))
        result = oauth.complete(state, code)
        ok = True
        message = f"「{result['name']}」授权成功，可以关闭这个窗口回到 Sidekick。点「验证」确认即可。"
    except PluginError as exc:
        message = str(exc)
    color = "#16a34a" if ok else "#dc2626"
    body = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>插件授权</title>
<meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="font-family:system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;background:#f8fafc;color:#0f172a">
<div style="max-width:420px;padding:28px 32px;border-radius:16px;background:#fff;box-shadow:0 10px 30px rgba(15,23,42,.08);text-align:center">
<div style="font-size:40px;color:{color}">{'✓' if ok else '!'}</div>
<p style="font-size:15px;line-height:1.6">{html.escape(message)}</p></div>
<script>try{{window.opener&&window.opener.postMessage({{type:"sidekick-plugin-oauth",ok:{str(ok).lower()}}},"*")}}catch(e){{}}{'setTimeout(function(){window.close()},1500)' if ok else ''}</script>
</body></html>"""
    return HTMLResponse(body, status_code=200 if ok else 400)


def _remembered(plugin: InstalledPlugin) -> str:
    path = state_dir_for(plugin) / "memory.json"
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    facts = data.get("facts") if isinstance(data, dict) else None
    if not isinstance(facts, list):
        return ""
    lines = []
    for item in facts[:24]:
        text = item.get("text") if isinstance(item, dict) else ""
        text = str(text or "").strip()
        if text:
            lines.append(f"- {text[:80]}")
    return "\n".join(lines)


def _companion_reply(plugin_id: str, message: str, history: list[PluginChatTurn]) -> dict[str, Any]:
    """Reply as the plugin's persona. The page never sees the model key."""
    from ...core.config import get_settings
    from ...runtime.llm.client import LLM

    plugin = get_installed(plugin_id)
    if plugin.manifest.ui is None:
        raise PluginError("插件没有界面", 404)
    text = (message or "").strip()
    if not text:
        raise PluginError("请输入一句话")
    persona_path = plugin.path / "persona.txt"
    persona = persona_path.read_text(encoding="utf-8") if persona_path.is_file() else plugin.manifest.description
    persona = (persona or f"你是{plugin.manifest.name}，用中文短句回复。").strip()[:2000]
    remembered = _remembered(plugin)
    if remembered:
        persona = f"{persona}\n\n你记得这些事，不知道的不要编：\n{remembered}"
    lines: list[str] = []
    for turn in history[-12:]:
        content = (turn.content or "").strip()[:500]
        if not content:
            continue
        who = "用户" if turn.role == "user" else plugin.manifest.name
        lines.append(f"{who}：{content}")
    lines.append(f"用户：{text[:2000]}")
    lines.append(f"{plugin.manifest.name}：")
    settings = get_settings()
    if getattr(settings, "demo_mode", False) and not (settings.api_key or "").strip():
        return {"ok": True, "reply": f"我是{plugin.manifest.name}。现在还没连上模型，你刚才说：{text[:80]}"}
    try:
        reply = LLM(settings, max_tokens=700).complete_text(
            persona + "\n用中文回复，只说这一句，不要调用工具。",
            "\n".join(lines),
            temperature=0.7,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"回复失败：{exc}"}
    reply = (reply or "").strip()
    if not reply:
        return {"ok": False, "error": "模型没有返回内容"}
    return {"ok": True, "reply": reply[:4000]}


@router.post("/{plugin_id}/ui/chat")
def api_plugin_ui_chat(plugin_id: str, body: PluginChatBody) -> dict[str, Any]:
    try:
        return _companion_reply(plugin_id, body.message, body.history)
    except PluginError as exc:
        raise _fail(exc) from exc


@router.get("/{plugin_id}/ui/{asset_path:path}")
def api_plugin_ui(plugin_id: str, asset_path: str) -> Response:
    """Static browser face. HTML is rewritten with the sidekick bridge."""
    try:
        plugin = get_installed(plugin_id)
    except PluginError as exc:
        raise _fail(exc) from exc
    if plugin.manifest.ui is None:
        raise HTTPException(404, "插件没有界面")
    rel = asset_path.strip() or plugin.manifest.ui.entry
    try:
        path = resolve_ui_asset(plugin.path, rel)
    except UiAssetError as exc:
        raise HTTPException(404, str(exc)) from exc
    media = UI_MEDIA[path.suffix.lower()]
    headers = {
        "Content-Security-Policy": UI_CSP,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    if path.suffix.lower() in {".html", ".htm"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        chrome = plugin.manifest.ui.chrome if plugin.manifest.ui else CHROME_PANEL
        return HTMLResponse(inject_bridge(text, plugin.id, chrome=chrome), headers=headers)
    return Response(path.read_bytes(), media_type=media, headers=headers)


@router.get("/{plugin_id}")
def api_plugin(plugin_id: str) -> dict[str, Any]:
    try:
        return _public(get_installed(plugin_id), detail=True)
    except PluginError as exc:
        raise _fail(exc) from exc


@router.patch("/{plugin_id}")
def api_plugin_patch(plugin_id: str, body: EnabledBody) -> dict[str, Any]:
    try:
        plugin: InstalledPlugin | None = None
        if body.enabled is not None:
            plugin = set_enabled(plugin_id, body.enabled)
        if body.category is not None:
            plugin = set_plugin_category(plugin_id, body.category)
        if plugin is None:
            plugin = get_installed(plugin_id)
        return _public(plugin)
    except PluginError as exc:
        raise _fail(exc) from exc


@router.delete("/{plugin_id}")
def api_plugin_delete(plugin_id: str) -> dict[str, Any]:
    try:
        uninstall(plugin_id)
    except PluginError as exc:
        raise _fail(exc) from exc
    return {"status": "ok"}


@router.get("/{plugin_id}/versions")
def api_plugin_versions(plugin_id: str) -> dict[str, Any]:
    try:
        plugin = get_installed(plugin_id)
    except PluginError as exc:
        raise _fail(exc) from exc
    return {
        "id": plugin.id,
        "active_version": plugin.active_version,
        "versions": list_version_records(plugin_id),
    }


@router.put("/{plugin_id}/version")
def api_plugin_set_version(plugin_id: str, body: ActiveVersionBody) -> dict[str, Any]:
    try:
        plugin = set_active_version(plugin_id, body.version.strip())
    except PluginError as exc:
        raise _fail(exc) from exc
    return _public(plugin, detail=True)


@router.delete("/{plugin_id}/versions/{version}")
def api_plugin_delete_version(plugin_id: str, version: str) -> dict[str, Any]:
    try:
        result = uninstall_version(plugin_id, version)
    except PluginError as exc:
        raise _fail(exc) from exc
    if result.get("removed_plugin"):
        return result
    try:
        plugin = get_installed(plugin_id)
        return {**result, "plugin": _public(plugin, detail=True)}
    except PluginError:
        return result


@router.put("/{plugin_id}/credentials")
def api_plugin_credentials(plugin_id: str, body: CredentialsBody) -> dict[str, Any]:
    try:
        plugin = set_credentials(plugin_id, dict(body.values), clear=list(body.clear))
    except PluginError as exc:
        raise _fail(exc) from exc
    out = _public(plugin)
    if body.verify and out["credential_status"]["configured"]:
        out["verify"] = verify_credentials(plugin_id)
    return out


@router.post("/{plugin_id}/verify")
def api_plugin_verify(plugin_id: str) -> dict[str, Any]:
    try:
        return verify_credentials(plugin_id)
    except PluginError as exc:
        raise _fail(exc) from exc


@router.post("/{plugin_id}/oauth/start")
def api_plugin_oauth_start(plugin_id: str, request: Request) -> dict[str, str]:
    redirect_uri = str(request.base_url).rstrip("/") + OAUTH_CALLBACK_PATH
    try:
        return oauth.start(plugin_id, redirect_uri, current_user())
    except PluginError as exc:
        raise _fail(exc) from exc


@router.post("/{plugin_id}/tools/{tool}/invoke")
def api_plugin_invoke(plugin_id: str, tool: str, body: InvokeBody) -> dict[str, Any]:
    """Run one tool from the settings page, outside any chat."""
    try:
        return invoke_tool(plugin_id, tool, body.params)
    except PluginError as exc:
        raise _fail(exc) from exc
