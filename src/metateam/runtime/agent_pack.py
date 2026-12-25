"""Portable session-agent pack.

The model writes the charter, memory, playbook, materials, and journal.
This module checks shape, drops duplicates, and stores the documents.
It does not scan the transcript for cue words.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PACK_KIND = "sidekick-agent-pack"
PACK_SCHEMA = 2

_ROLE_RE = re.compile(
    r"^(用户|助手|user|assistant|智能体)\s*[:：]\s*(.*)$",
    re.IGNORECASE,
)
_KINDS = {"preference", "decision", "fact"}


def _clip(text: str, limit: int) -> str:
    raw = " ".join((text or "").split())
    if len(raw) <= limit:
        return raw
    return raw[: limit - 1].rstrip() + "…"


def _clip_doc(text: str, limit: int) -> str:
    raw = (text or "").replace("\r\n", "\n").strip()
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    if len(raw) <= limit:
        return raw
    return raw[: limit - 1].rstrip() + "…"


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def _load_items(value: Any, label: str) -> list[dict[str, Any]]:
    if value is None or value == "":
        return []
    data = value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{label} 必须是 JSON 数组") from exc
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError(f"{label} 必须是 JSON 数组")
    return [item for item in data if isinstance(item, dict)]


def _covered(needle: str, existing: list[str]) -> bool:
    core = _norm(needle)
    if len(core) < 4:
        return False
    for item in existing:
        norm = _norm(item)
        if core in norm or (len(norm) >= 4 and norm in core):
            return True
        if _share_phrase(core, norm, 4):
            return True
    return False


def _share_phrase(left: str, right: str, size: int) -> bool:
    if len(left) < size or len(right) < size:
        return False
    return any(left[index : index + size] in right for index in range(len(left) - size + 1))


def _charter_usable(text: str) -> bool:
    raw = (text or "").strip()
    if len(raw) < 8 or len(raw) > 900:
        return False
    if raw.count("用户:") + raw.count("用户：") >= 2:
        return False
    if "助手:" in raw or "助手：" in raw:
        return False
    return True


def _turns(transcript: str) -> list[tuple[str, str]]:
    """Parse a labeled transcript. JSON ``[{role, content}]`` is accepted too."""
    raw = (transcript or "").strip()
    if not raw:
        return []
    if raw[0] in "[{":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            out: list[tuple[str, str]] = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                role = str(item.get("role") or "").lower()
                content = str(item.get("content") or item.get("text") or "").strip()
                if not content:
                    continue
                who = "assistant" if role in {"assistant", "agent", "助手", "智能体"} else "user"
                out.append((who, content))
            if out:
                return out
    turns: list[tuple[str, str]] = []
    current_role = ""
    buf: list[str] = []

    def flush() -> None:
        nonlocal buf
        text = "\n".join(buf).strip()
        buf = []
        if current_role and text:
            turns.append((current_role, text))

    for line in raw.splitlines():
        if line.strip() in {"---", "———"}:
            flush()
            current_role = ""
            continue
        match = _ROLE_RE.match(line.strip())
        if match:
            flush()
            label = match.group(1).lower()
            current_role = "assistant" if label in {"助手", "assistant", "智能体"} else "user"
            buf = [match.group(2)]
            continue
        if current_role:
            buf.append(line)
    flush()
    return turns


def build_agent_pack(
    transcript: str = "",
    *,
    name: str = "",
    title: str = "",
    duty: str = "",
    charter: str = "",
    memory: Any = None,
    playbook: Any = None,
    materials: Any = None,
    journal: Any = None,
) -> dict[str, Any]:
    """Build a pack from documents the model already wrote."""
    drafted_memory = _load_items(memory, "memory")
    drafted_playbook = _load_items(playbook, "playbook")
    drafted_materials = _load_items(materials, "materials")
    drafted_journal = _load_items(journal, "journal")
    turns = _turns(transcript)
    assistants = [text for role, text in turns if role == "assistant"]
    chosen = _clip(name, 40) or "新智能体"
    role_title = _clip(title, 40) or "会话助手"
    job = _clip(duty, 160) or "根据已整理的经验继续协助用户"
    memories = _draft_memories(drafted_memory)
    books = _draft_playbooks(drafted_playbook)
    notes = _draft_materials(drafted_materials)
    episodes = _draft_journal(drafted_journal)
    persona = _persona(chosen, role_title, job, charter)
    files = _pack_files(memories, books, episodes, notes)
    return {
        "schema": PACK_SCHEMA,
        "kind": PACK_KIND,
        "card": {
            "name": chosen,
            "title": role_title,
            "blurb": _clip(job, 48),
            "duty": job,
            "persona": persona,
            "skills": ["研究", "写作", "总结"],
            "tools": ["搜索", "文件", "终端", "浏览器"],
        },
        "memory": memories,
        "playbook": books,
        "journal": episodes,
        "files": files,
        "stats": {
            "drafted_memory": len(drafted_memory),
            "memory": len(memories),
            "playbook": len(books),
            "materials": len(notes),
            "journal": len(episodes),
            "turns": len(turns),
            "assistant_turns": len(assistants),
        },
    }


def _persona(name: str, title: str, duty: str, charter: str) -> str:
    if _charter_usable(charter):
        body = _clip_doc(charter, 800)
        if name not in body:
            body = f"你是「{name}」，{title}。\n{body}"
        return body
    return (
        f"你是「{name}」，{title}。\n"
        f"职责：{duty}\n"
        "沿用已确认的偏好、决定和做法。不要把旧对话原文复述给用户。"
    )


def _draft_memories(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: list[str] = []
    for item in items:
        title = _clip(str(item.get("title") or item.get("name") or ""), 40)
        text = _clip_doc(str(item.get("text") or item.get("content") or ""), 2000)
        if not text:
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in _KINDS:
            kind = "fact"
        body = text if not title or title in text[:48] else f"# {title}\n\n{text}"
        if _covered(body, seen):
            continue
        seen.append(body)
        out.append({"text": body, "kind": kind, "pinned": True, "title": title})
        if len(out) >= 24:
            break
    return out


def _draft_playbooks(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: list[str] = []
    for item in items:
        name = _clip(str(item.get("name") or item.get("title") or "做法"), 40) or "做法"
        when = _clip(str(item.get("when") or "用户再次提出同类请求时"), 80)
        steps = _clip_doc(str(item.get("steps") or item.get("text") or item.get("content") or ""), 4000)
        if len(steps) < 4:
            continue
        if _covered(steps, seen):
            continue
        seen.append(steps)
        out.append({"name": name, "when": when, "steps": steps})
        if len(out) >= 8:
            break
    return out


def _draft_materials(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: list[str] = []
    for item in items:
        name = _clip(str(item.get("name") or item.get("title") or "材料"), 40) or "材料"
        content = _clip_doc(str(item.get("content") or item.get("text") or ""), 6000)
        if len(content) < 8:
            continue
        if _covered(content, seen):
            continue
        seen.append(content)
        out.append({"name": name, "content": content})
        if len(out) >= 16:
            break
    return out


def _draft_journal(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        title = _clip(str(item.get("title") or item.get("name") or ""), 40)
        text = _clip_doc(str(item.get("text") or item.get("content") or ""), 1500)
        if len(text) < 8:
            continue
        body = f"# {title}\n\n{text}" if title and title not in text[:48] else text
        out.append({"text": body, "kind": "episode", "pinned": False, "title": title})
        if len(out) >= 8:
            break
    return out


def _file_stem(text: str, fallback: str) -> str:
    stem = re.sub(r"[\\/:*?\"<>|\s]+", "-", (text or "").strip()).strip("-")
    return (stem or fallback)[:32]


def _pack_files(
    memory: list[dict[str, Any]],
    playbook: list[dict[str, str]],
    journal: list[dict[str, Any]],
    materials: list[dict[str, str]],
) -> list[dict[str, str]]:
    memory_names: list[str] = []
    play_names: list[str] = []
    material_names: list[str] = []
    journal_names: list[str] = []
    files: list[dict[str, str]] = []
    for index, item in enumerate(memory, 1):
        title = str(item.get("title") or "").strip() or _file_stem(str(item.get("text") or ""), "记忆")
        path = f"memory/{index:02d}-{_file_stem(title, '记忆')}.md"
        memory_names.append(path)
        files.append({"path": path, "content": str(item.get("text") or "")})
    for index, item in enumerate(playbook, 1):
        name = str(item.get("name") or "做法")
        path = f"playbook/{index:02d}-{_file_stem(name, '做法')}.md"
        play_names.append(path)
        when = str(item.get("when") or "")
        steps = str(item.get("steps") or "")
        files.append({"path": path, "content": f"# {name}\n\n何时：{when}\n\n{steps}\n"})
    for index, item in enumerate(journal, 1):
        title = str(item.get("title") or "").strip() or f"{index:02d}"
        path = f"journal/{index:02d}-{_file_stem(title, '纪要')}.md"
        journal_names.append(path)
        files.append({"path": path, "content": str(item.get("text") or "")})
    for index, item in enumerate(materials, 1):
        name = str(item.get("name") or "材料")
        path = f"files/{index:02d}-{_file_stem(name, '材料')}.md"
        material_names.append(path)
        files.append({"path": path, "content": f"# {name}\n\n{item.get('content') or ''}\n"})
    files.insert(
        0,
        {
            "path": "files/说明.md",
            "content": _index(memory_names, play_names, journal_names, material_names),
        },
    )
    return files


def _index(memory: list[str], playbook: list[str], journal: list[str], materials: list[str]) -> str:
    def block(title: str, rows: list[str]) -> str:
        if not rows:
            return f"## {title}\n\n（空）\n"
        return "## " + title + "\n\n" + "\n".join(f"- {row}" for row in rows) + "\n"

    return (
        "# 资料目录\n\n"
        "这是该智能体自己的目录。章程在 charter.md。需要全文时打开对应文件。\n\n"
        + block("记忆", memory)
        + "\n"
        + block("做法", playbook)
        + "\n"
        + block("纪要", journal)
        + "\n"
        + block("材料", [row for row in materials if not row.endswith("说明.md")])
    )


def write_agent_dossier(folder: Path, pack: dict[str, Any]) -> None:
    """Write the pack as a directory of documents plus pack.json."""
    folder.mkdir(parents=True, exist_ok=True)
    card = pack.get("card") or {}
    (folder / "charter.md").write_text(str(card.get("persona") or ""), encoding="utf-8")
    for item in pack.get("files") or []:
        rel = str(item.get("path") or "").replace("\\", "/").lstrip("/")
        if not rel or ".." in rel.split("/"):
            continue
        dest = folder / rel
        if folder.resolve() not in dest.resolve().parents and dest.resolve() != folder.resolve():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(str(item.get("content") or ""), encoding="utf-8")
    (folder / "pack.json").write_text(
        json.dumps(pack, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def pack_filename(name: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (name or "agent").strip()).strip("-")
    return (slug or "agent")[:40] + ".agent-pack.json"
