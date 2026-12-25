"""Write a session-agent pack from conversation text."""

from __future__ import annotations

import json
from pathlib import Path

from ..agent_pack import build_agent_pack, pack_filename, write_agent_dossier
from ..dossier_name import dossier_doc_name
from ..tool_registry import Tool, ToolRegistry
from .context import ToolContext

_FOLDERS = ("memory", "playbook", "journal", "files")


def _dossier_dir(agents_root, dossier: str):
    """Resolve a dossier under the USER agents dir (never a workspace path).

    Accepts the newer bare folder name ("审稿-ab12") and the legacy
    workspace-relative form (".sidekick/agents/审稿-ab12") so older chats keep
    writing to the right place.
    """
    from pathlib import Path

    rel = str(dossier or "").replace("\\", "/").strip().strip("/")
    if rel.startswith(".sidekick/agents/"):
        rel = rel[len(".sidekick/agents/"):]
    elif rel.startswith("agents/"):
        rel = rel[len("agents/"):]
    parts = [part for part in rel.split("/") if part and part != "."]
    if not parts or any(part == ".." for part in parts):
        return None
    root = Path(agents_root).resolve()
    target = root.joinpath(*parts).resolve()
    if target == root or root not in target.parents:
        return None
    return target


def _legacy_note_name(title: str) -> str:
    """Old agent_note names: spaces and punctuation became hyphens, capped at 40."""
    stem = "".join(
        ch if ch.isalnum() or ch in "-_" or "\u4e00" <= ch <= "\u9fff" else "-"
        for ch in title
    ).strip("-") or "note"
    return f"{stem[:40]}.md"


def _dossier_doc(root, folder: str, name: str):
    from pathlib import Path

    kind = str(folder or "").strip().lower()
    raw = str(name or "").strip().replace("\\", " ").replace("/", " ")
    if kind not in _FOLDERS or not raw.strip():
        return None
    base = Path(root).resolve()
    filename = dossier_doc_name(raw, kind)
    target = (base / kind / filename).resolve()
    if base not in target.parents:
        return None
    if target.is_file():
        return target
    legacy = (base / kind / _legacy_note_name(Path(filename).stem)).resolve()
    if base in legacy.parents and legacy.is_file():
        return legacy
    return target



def register_agent_pack_tools(reg: ToolRegistry, ctx: ToolContext) -> None:
    def agent_pack_export(
        transcript: str = "",
        name: str = "",
        title: str = "",
        duty: str = "",
        charter: str = "",
        memory: str = "",
        playbook: str = "",
        materials: str = "",
        journal: str = "",
    ) -> str:
        """Write a drafted session-agent dossier. Transcript is not mined."""
        try:
            pack = build_agent_pack(
                transcript,
                name=name,
                title=title,
                duty=duty,
                charter=charter,
                memory=memory,
                playbook=playbook,
                materials=materials,
                journal=journal,
            )
        except ValueError as exc:
            return str(exc)
        root = Path(ctx.settings.agents_dir)
        root.mkdir(parents=True, exist_ok=True)
        slug = pack_filename(str(pack["card"]["name"])).removesuffix(".agent-pack.json")
        dossier = root / slug
        write_agent_dossier(dossier, pack)
        path = root / pack_filename(str(pack["card"]["name"]))
        path.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
        stats = pack.get("stats") or {}
        memory_titles = [
            item.get("title") or str(item.get("text") or "").splitlines()[0][:24]
            for item in pack["memory"][:8]
        ]
        play_names = [item.get("name") or "做法" for item in pack["playbook"][:8]]
        return (
            f"已写入目录 {dossier}\n"
            f"导入文件：{path}\n"
            f"智能体：{pack['card']['name']}（{pack['card']['title']}）\n"
            f"记忆 {stats.get('memory', 0)} 篇：{'；'.join(memory_titles) or '无'}\n"
            f"做法 {stats.get('playbook', 0)} 篇：{'；'.join(play_names) or '无'}\n"
            f"材料 {stats.get('materials', 0)} 篇，纪要 {stats.get('journal', 0)} 篇。\n"
            "目录里有 charter.md、memory/、playbook/、journal/、files/。\n"
            "在会话版首页「新建 → 导入智能体」选择上面的 .agent-pack.json。"
            "章程没有写入原始对话。"
        )

    def agent_note(folder: str = "", name: str = "", text: str = "", dossier: str = "") -> str:
        """Store one note the agent wrote. The text is not inferred from a transcript."""
        kind = str(folder or "").strip().lower()
        title = str(name or "").strip().replace("\\", " ").replace("/", " ")
        body = str(text or "").replace("\r\n", "\n").strip()
        if kind not in {"memory", "playbook", "journal", "files"} or not title or not body:
            return "ERROR: 需要 folder、name、text。folder 只能是 memory、playbook、journal、files。"
        target = _dossier_dir(ctx.settings.agents_dir, dossier)
        if target is None:
            return "ERROR: dossier 路径无效。请填用户消息【你的资料库】里给出的目录名。"
        filename = dossier_doc_name(title, kind)
        dest = target / kind / filename
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")
        except OSError as exc:
            return f"ERROR: 笔记没有写入磁盘：{exc}"
        return f"已记下 {kind}/{filename}\n{dest}"

    def agent_dossier(action: str = "list", folder: str = "", name: str = "", dossier: str = "") -> str:
        """List the dossier index, or read one document body on demand."""
        target = _dossier_dir(ctx.settings.agents_dir, dossier)
        if target is None:
            return "ERROR: 缺少 dossier 路径。请用用户消息里【你的资料库】给出的目录。"
        if not target.is_dir():
            return f"资料库还没有文档（目录：{target}）。"
        act = str(action or "list").strip().lower()
        if act in {"read", "open", "get"}:
            doc_path = _dossier_doc(target, folder, name)
            if doc_path is None:
                return "ERROR: 需要 folder 和 name。folder 只能是 memory、playbook、journal、files。"
            if not doc_path.is_file():
                return f"ERROR: 没有这篇文档：{doc_path.name}"
            return doc_path.read_text(encoding="utf-8", errors="replace")
        lines: list[str] = [f"资料库目录：{target}", "用 agent_dossier(action=read, folder=…, name=…) 读取正文。"]
        total = 0
        for kind in ("memory", "playbook", "journal", "files"):
            folder_dir = target / kind
            if not folder_dir.is_dir():
                continue
            files = sorted(folder_dir.glob("*.md"))
            if not files:
                continue
            lines.append(f"{kind}/")
            for fp in files:
                total += 1
                lines.append(f"- {fp.name}")
        if not total:
            return f"资料库还没有文档（目录：{target}）。"
        return "\n".join(lines)

    reg.register(
        Tool(
            "agent_note",
            "Save one note you wrote yourself for a later turn. "
            "You choose the folder, the title, and the wording. "
            "folder is memory, playbook, journal, or files. "
            "Pass the dossier path from the user message when it is shown. "
            "Do not paste the raw conversation. Skip this tool when nothing new should be kept.",
            {
                "type": "object",
                "properties": {
                    "folder": {
                        "type": "string",
                        "enum": ["memory", "playbook", "journal", "files"],
                        "description": "Which of your folders this note belongs in.",
                    },
                    "name": {"type": "string", "description": "Short title you chose for this note."},
                    "text": {"type": "string", "description": "The note, in your own words."},
                    "dossier": {
                        "type": "string",
                        "description": "This agent's dossier path from the prompt, when one is shown.",
                    },
                },
                "required": ["folder", "name", "text"],
            },
            agent_note,
            parallel_safe=False,
        )
    )
    reg.register(
        Tool(
            "agent_dossier",
            "Open your own 资料库 (dossier). action=list shows every document you have; "
            "action=read returns one document body. The prompt only carries an index, so call "
            "this before quoting a long memory/playbook document. "
            "This is your session-agent dossier, NOT the workbench memory_* library.",
            {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "read"], "description": "list or read"},
                    "folder": {
                        "type": "string",
                        "enum": ["memory", "playbook", "journal", "files"],
                        "description": "Folder of the document to read.",
                    },
                    "name": {"type": "string", "description": "Document file name, e.g. 回复顺序.md"},
                    "dossier": {
                        "type": "string",
                        "description": "This agent's dossier from the prompt.",
                    },
                },
                "required": ["action"],
            },
            agent_dossier,
            parallel_safe=True,
        )
    )
    reg.register(
        Tool(
            "agent_pack_export",
            "Write a session-agent dossier from documents you already distilled. "
            "Pass a short charter plus JSON arrays for memory, playbook, materials, "
            "and journal. Each memory is a durable rule rewritten as an instruction, "
            "not a quote of the chat. Each playbook is one reusable procedure with "
            "when and steps. Materials are standards or examples the agent must reuse. "
            "Journal entries summarize an episode. The tool does not scan the "
            "transcript for rules, so anything worth keeping must be in those arrays. "
            "The charter must not contain the raw dialogue.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Agent display name."},
                    "title": {"type": "string", "description": "Short role title."},
                    "duty": {"type": "string", "description": "One-sentence duty."},
                    "charter": {
                        "type": "string",
                        "description": "Short persona: who they are, how they work, what they refuse. No transcript.",
                    },
                    "memory": {
                        "type": "string",
                        "description": "JSON array of {title, kind, text}. kind is preference, decision, or fact. text is the rule itself.",
                    },
                    "playbook": {
                        "type": "string",
                        "description": "JSON array of {name, when, steps}. steps are numbered lines for one reusable procedure.",
                    },
                    "materials": {
                        "type": "string",
                        "description": "JSON array of {name, content}. Reference notes worth opening again. No secrets or file dumps.",
                    },
                    "journal": {
                        "type": "string",
                        "description": "JSON array of {title, text}. Each text summarizes one episode: what was asked, what was decided, what is still open.",
                    },
                    "transcript": {
                        "type": "string",
                        "description": "Optional dialogue for your own reference. The tool does not read it to invent documents.",
                    },
                },
                "required": ["name", "charter", "memory"],
            },
            agent_pack_export,
            parallel_safe=False,
        )
    )
