"""Let the agent author a plugin without touching the user's workspace.

The authoring loop is intentionally narrow:

    author_begin   -> app-managed draft directory (outside every workspace)
    author_write   -> files inside that draft
    author_validate-> static checks, no plugin code executed
    author_install -> copy the validated draft into the app, then delete it

``author_read`` still inspects installed packages. Relative repository paths
such as ``src/metateam/plugins/templates/...`` are not part of the user's
workspace and must not be used as authoring references.
"""

from __future__ import annotations

from pathlib import Path

from ...core.pathutil import resolve_existing_tool_path
from ...plugins import staging
from ...plugins.store import (
    PluginError,
    _find_package_root,
    get_installed,
    install_from_dir,
    is_managed_package_path,
    list_installed,
)
from ...plugins.validation import SURFACE_LABELS, validate_package
from ..tool_registry import Tool, ToolRegistry
from .context import ToolContext

_TEXT_SUFFIX = {
    ".py", ".json", ".html", ".htm", ".md", ".txt", ".css", ".js", ".mjs", ".svg", ".csv",
}
_MAX_FILE = 60_000
_MAX_LIST = 80


def _resolve_package(raw: str, workspace) -> Path:
    """Resolve a workspace path to the directory that holds manifest.json."""
    target = resolve_existing_tool_path(raw, workspace)
    if target.is_file() and target.name == "manifest.json":
        target = target.parent
    if not target.is_dir():
        raise OSError(f"from_path is not a directory: {target}")
    return _find_package_root(target)


def _file_text(path: Path, root: Path) -> str:
    rel = path.relative_to(root).as_posix()
    if path.suffix.lower() not in _TEXT_SUFFIX:
        return f"(binary {rel}, not shown)"
    data = path.read_bytes()[:_MAX_FILE]
    return data.decode("utf-8", errors="replace")


def _package_listing(root: Path, title: str) -> str:
    lines = [title, "files:"]
    count = 0
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        parts = item.relative_to(root).parts
        if any(part in ("__pycache__", ".git") or part.startswith(".") for part in parts):
            continue
        lines.append(item.relative_to(root).as_posix())
        count += 1
        if count >= _MAX_LIST:
            lines.append("…")
            break
    manifest = root / "manifest.json"
    if manifest.is_file():
        lines.append("")
        lines.append("--- manifest.json ---")
        lines.append(_file_text(manifest, root))
    return "\n".join(lines)


def register_plugin_author_tools(reg: ToolRegistry, ctx: ToolContext) -> None:
    def author_read(plugin_id: str = "", path: str = "", draft_id: str = "") -> str:
        """Return an installed plugin's files or a draft's files."""
        draft = (draft_id or "").strip()
        pid = (plugin_id or "").strip()
        rel = (path or "").replace("\\", "/").strip().lstrip("/")
        if draft:
            try:
                root = staging.draft_dir(draft)
                if rel:
                    return staging.read_draft_file(draft, rel)
                return _package_listing(root, f"draft {draft}")
            except staging.StagingError as exc:
                return f"ERROR: {exc}"
        if not pid:
            installed = ", ".join(
                f"{p.id}（{p.manifest.name}）" for p in list_installed()
            ) or "（还没有已安装插件）"
            drafts = ", ".join(staging.active_drafts()) or "（没有草稿）"
            return f"installed: {installed}\ndrafts: {drafts}"
        try:
            plugin = get_installed(pid)
        except PluginError as exc:
            return f"ERROR: {exc}"
        root = plugin.path.resolve()
        if rel:
            if any(part in ("", ".", "..") for part in rel.split("/")):
                return "ERROR: path must stay inside the plugin package"
            target = (root / rel).resolve()
            if root not in target.parents or not target.is_file():
                return f"ERROR: {rel} is not a file in plugin {pid}"
            return _file_text(target, root)
        return _package_listing(root, f"plugin {pid}")

    def author_begin(name: str = "", plugin_id: str = "") -> str:
        """Create an app-managed draft directory for one plugin package."""
        try:
            draft, path = staging.begin(name=name, plugin_id=plugin_id)
        except staging.StagingError as exc:
            return f"ERROR: {exc}"
        return (
            f"draft_id={draft}\n"
            f"staging={path}\n"
            "Write the package with author_write(draft_id, path, content), for example "
            "manifest.json, main.py, icon.svg, README.md and ui/index.html. "
            "Do not use write_file with this path, do not create files in the user's workspace, "
            "and do not run project tests."
        )

    def author_write(draft_id: str = "", path: str = "", content: str = "") -> str:
        """Write one text file inside an app-managed draft."""
        draft = (draft_id or "").strip()
        if not draft:
            return "ERROR: author_write needs draft_id from author_begin."
        if not (path or "").strip():
            return "ERROR: author_write needs path, e.g. manifest.json or ui/index.html."
        try:
            staging.write_file(draft, path, content)
        except staging.StagingError as exc:
            return f"ERROR: {exc}"
        return f"wrote {path} in draft {draft} ({len(content or '')} chars)"

    def author_discard(draft_id: str = "") -> str:
        """Delete an unused draft and its files."""
        try:
            staging.discard(draft_id)
        except staging.StagingError as exc:
            return f"ERROR: {exc}"
        return f"discarded draft {draft_id}"

    def author_validate(from_path: str = "", plugin_id: str = "", draft_id: str = "") -> str:
        """Validate a draft, a workspace package, or an installed plugin."""
        draft = (draft_id or "").strip()
        pid = (plugin_id or "").strip()
        raw = (from_path or "").strip()
        if not draft and not pid and not raw:
            return "ERROR: author_validate needs draft_id, from_path, or plugin_id."
        try:
            if draft:
                path = staging.draft_dir(draft)
            elif raw:
                path = _resolve_package(raw, ctx.live_ws())
            else:
                path = get_installed(pid).path
        except (OSError, PluginError, staging.StagingError) as exc:
            return f"ERROR: {exc}"
        return validate_package(path).text()

    def author_install(from_path: str = "", draft_id: str = "") -> str:
        """Install a validated draft (preferred) or a workspace package."""
        draft = (draft_id or "").strip()
        raw = (from_path or "").strip()
        if not draft and not raw:
            return "ERROR: author_install needs draft_id from author_begin (or from_path)."
        try:
            if draft:
                package = _find_package_root(staging.draft_dir(draft))
            else:
                package = _resolve_package(raw, ctx.live_ws())
        except (OSError, PluginError, staging.StagingError) as exc:
            return f"ERROR: {exc}"
        if raw and not draft and is_managed_package_path(package):
            return (
                "ERROR: from_path is already inside installed plugin storage. "
                "Use author_read to inspect it, copy the files to a draft with author_begin/"
                "author_write, then author_install the draft."
            )
        report = validate_package(package)
        if not report.ok:
            return report.text() + "\n修正这些问题后再调用 author_install。"
        try:
            plugin = install_from_dir(package, source="agent", origin="author_install")
        except PluginError as exc:
            return f"ERROR: {exc}"

        if draft:
            staging.discard(draft)

        manifest = plugin.manifest
        caps = manifest.capabilities()
        surfaces = "、".join(SURFACE_LABELS.get(s, s) for s in caps["surfaces"]) or "无界面、无工具"
        hints: list[str] = []
        if not plugin.enabled:
            hints.append("插件当前是停用状态；到「设置 → 插件」启用后入口和工具才会生效")
        if "overlay" in caps["surfaces"]:
            hints.append(
                "在左侧「插件」里点名称，或按该项标出的快捷键打开（第 1–9 个 Ctrl+1 至 Ctrl+9，第 10–18 个 Ctrl+Shift+1 至 Ctrl+Shift+9，第 19–27 个 Ctrl+Alt+1 至 Ctrl+Alt+9）；再按一次同一快捷键关闭"
                if plugin.enabled
                else "启用后可在左侧「插件」里打开，快捷键同上；再按一次关闭"
            )
        elif "app" in caps["surfaces"]:
            hints.append(
                "在左侧「插件」列表里点名称，或按该项标出的快捷键打开整页（第 1–9 个 Ctrl+数字，第 10–18 个 Ctrl+Shift+数字，第 19–27 个 Ctrl+Alt+数字）；再按一次关闭。不会单独占活动栏一栏"
                if plugin.enabled
                else "启用后可在左侧「插件」列表里打开整页，快捷键同上；再按一次关闭"
            )
        elif manifest.ui:
            hints.append("打开「设置 → 插件 → 该插件 → 打开页面」")
        if "tools" in caps["surfaces"]:
            hints.append("工具已注册给助手：" + "、".join(caps["tool_names"]))
        lines = [
            f"已安装插件「{manifest.name}」（id={plugin.id}，version={manifest.version}）。",
            f"形态：{surfaces}。",
            *[f"- {h}" for h in hints],
            "这是插件，不是技能。同一 id + version 再调用 author_install 会替换该版本。",
        ]
        if report.warnings:
            lines.append("提示：" + "；".join(report.warnings))
        return "\n".join(lines)

    reg.register(
        Tool(
            "author_read",
            "Read an installed Sidekick plugin or an agent draft. "
            "With no arguments, list installed plugins and active drafts. "
            "Pass plugin_id or draft_id to list that package; pass path to read one file "
            "(manifest.json, ui/index.html, main.py). Do NOT read repository paths such as "
            "src/metateam/plugins/templates/... — they are not in the user's workspace.",
            {
                "type": "object",
                "properties": {
                    "plugin_id": {"type": "string", "description": "Installed plugin id"},
                    "draft_id": {"type": "string", "description": "Draft id from author_begin"},
                    "path": {"type": "string", "description": "Optional file inside the package"},
                },
            },
            author_read,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "author_begin",
            "Start a plugin package draft in app-managed storage, outside the user's workspace. "
            "Use this instead of creating plugins-out/ in the project. Returns draft_id. "
            "Then write manifest.json, main.py, icon.svg, README.md and optional ui/index.html "
            "with author_write. Never write plugin files with write_file.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Display name, used only for the draft id"},
                    "plugin_id": {"type": "string", "description": "Optional intended manifest id"},
                },
            },
            author_begin,
            parallel_safe=False,
        )
    )
    reg.register(
        Tool(
            "author_write",
            "Write one text file inside a draft created by author_begin. "
            "path is relative to the draft, e.g. manifest.json, main.py, icon.svg, "
            "README.md, ui/index.html. This writes only to app-managed draft storage, "
            "never to the user's workspace or installed plugin storage.",
            {
                "type": "object",
                "properties": {
                    "draft_id": {"type": "string", "description": "Draft id from author_begin"},
                    "path": {"type": "string", "description": "Relative path inside the draft"},
                    "content": {"type": "string", "description": "Full file content"},
                },
                "required": ["draft_id", "path", "content"],
            },
            author_write,
            parallel_safe=False,
        )
    )
    reg.register(
        Tool(
            "author_discard",
            "Delete an unused plugin draft. Use when the user abandons a draft or after a "
            "failed attempt you do not want to fix.",
            {
                "type": "object",
                "properties": {
                    "draft_id": {"type": "string", "description": "Draft id from author_begin"},
                },
                "required": ["draft_id"],
            },
            author_discard,
            parallel_safe=False,
        )
    )
    reg.register(
        Tool(
            "author_validate",
            "Check a plugin draft before installing it. Validates manifest.json, the entry "
            "module, and that every declared tool has a synchronous (params, ctx) function. "
            "Returns the plugin's surfaces: app page (ui slot activity), floating widget "
            "(overlay), settings panel, and chat tools. Does not install or run plugin code. "
            "This is the only required check; do not run pytest or project tests.",
            {
                "type": "object",
                "properties": {
                    "draft_id": {"type": "string", "description": "Draft id from author_begin"},
                    "from_path": {
                        "type": "string",
                        "description": "Workspace folder containing manifest.json (or that file)",
                    },
                    "plugin_id": {
                        "type": "string",
                        "description": "Installed plugin id, when checking an installed package",
                    },
                },
            },
            author_validate,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "author_install",
            "Install or replace a Sidekick plugin. Pass draft_id from author_begin (preferred); "
            "from_path remains for a workspace folder that already contains a package. "
            "This is the plugin equivalent of skill_save; never call skill_save for a 插件, "
            "never write plugins.json or data/tenants plugin storage by hand, and never run "
            "project tests to verify a plugin. The draft is deleted after a successful install. "
            "Manifest fields: id (^[a-z][a-z0-9-]{1,31}$), name, version (e.g. 1.0.0), description. "
            "A plugin must expose at least one surface: tools and/or ui. "
            "ui = {entry: 'ui/index.html', slots, label, edge: 'right'|'left', size: 28-72, "
            "chrome: 'panel'|'bare'}. "
            "slots is one surface, not all of them. 'overlay' plus 'settings' is a floating "
            "panel beside the chat: the page itself is usable there, and it does not take a "
            "left-rail icon. Open it from the left plugin list. "
            "Ctrl+1–9 toggles the first nine, Ctrl+Shift+1–9 the next nine, "
            "Ctrl+Alt+1–9 the nine after that; the same chord closes it. "
            "'activity' plus 'settings' is a full page opened from that same plugin list; "
            "it must not add its own activity-rail icon. Use it only when the user asked for a "
            "full page that replaces the chat. 'settings' alone embeds "
            "the page in the plugin detail. Do not list activity and overlay together. "
            "chrome 'panel' is the rectangular card. chrome 'bare' has no card: use it when the "
            "user wants a character, animal, mascot, or any non-rectangular figure. The page "
            "background must be transparent and one SVG should fill the view. Do not draw a "
            "card, title bar, or white rectangle around a bare figure. "
            "size is the collapsed button, not the panel. A plugin can also declare tools. "
            "Tool-only plugins have no ui and are called as plugin_<id>_<tool>. "
            "The host injects window.sidekick into the page; it must not fetch /api. "
            "Use sidekick.invoke(toolName, params) for a declared tool, "
            "sidekick.chat(message, history) for a persona reply, sidekick.open() asks the "
            "host to expand the floating panel, sidekick.emit(topic, summary, data) records "
            "what the user just did so the next agent turn sees it, sidekick.confirm({message, "
            "body}) asks the user in a host dialog, sidekick.onRequest(fn) + "
            "sidekick.respond(request_id, value) answer tools declared with "
            "\"interaction\": \"confirm\"|\"input\" (the agent waits while the page answers), "
            "sidekick.onStream(fn) receives live progress/notify events and "
            "sidekick.publish(type, summary, data, {toAgent, durable}) pushes live events, "
            "and sidekick.ready receives "
            "{id, name, slot, sessionId, tools, surfaces}. In main.py, return "
            "sidekick_plugin.needs_input(prompt, token=...) to pause mid-tool; the "
            "answer arrives in params['_resume'] on the next call. Tools with "
            "\"stream\": true can call ctx.emit(type, data, summary=...) while running, "
            "and the page can write into the running tool with "
            "sidekick.sendTool(type, data); the tool reads it with ctx.next_message(). "
            "Every tools[] entry needs name (snake_case), description, parameters (JSON Schema), "
            "and a matching synchronous function in main.py: def tool_name(params, ctx). "
            "Third-party API calls go through ctx.http with ctx.require(...) credentials.",
            {
                "type": "object",
                "properties": {
                    "draft_id": {"type": "string", "description": "Draft id from author_begin"},
                    "from_path": {
                        "type": "string",
                        "description": "Workspace folder containing manifest.json (legacy path)",
                    },
                },
            },
            author_install,
            parallel_safe=False,
            requires_approval=True,
        )
    )
