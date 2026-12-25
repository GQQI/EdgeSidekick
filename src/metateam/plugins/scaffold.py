"""Build a small in-app companion plugin (page + persona, no third-party API)."""

from __future__ import annotations

import hashlib
import html
import json
import re
import tempfile
from pathlib import Path

from .manifest import ID_RE

_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def plugin_id_for(name: str, explicit: str = "") -> str:
    raw = re.sub(r"[^a-z0-9-]", "", (explicit or "").strip().lower())
    raw = re.sub(r"-{2,}", "-", raw).strip("-")
    if ID_RE.match(raw):
        return raw
    digest = hashlib.sha1((name or "pal").encode("utf-8")).hexdigest()[:6]
    return f"pal-{digest}"


def _color(raw: str) -> str:
    text = (raw or "").strip()
    return text if _COLOR_RE.match(text) else "#ff8fab"


def _page(name: str, color: str) -> str:
    title = json.dumps(name or "小助手", ensure_ascii=False)
    paint = json.dumps(_color(color))
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(name)}</title>
<style>
  html, body {{ margin: 0; height: 100%; }}
  body {{
    box-sizing: border-box;
    font: 14px/1.45 "Microsoft YaHei", sans-serif;
    color: #3b2a33;
    background: #fff7fb;
  }}
  body[data-slot="overlay"] {{
    background: transparent;
    display: grid;
    place-items: center;
  }}
  .chat {{ display: flex; flex-direction: column; height: 100%; }}
  .log {{ flex: 1; overflow: auto; padding: 12px; display: flex; flex-direction: column; gap: 8px; }}
  .row {{ max-width: 86%; padding: 8px 10px; border-radius: 12px; white-space: pre-wrap; word-break: break-word; }}
  .row.user {{ align-self: flex-end; background: #ffe0ec; }}
  .row.assistant {{ align-self: flex-start; background: #fff; border: 1px solid #ffd0e0; }}
  form {{ display: flex; gap: 8px; padding: 10px; }}
  input {{ flex: 1; border: 1px solid #ffd0e0; border-radius: 999px; padding: 8px 12px; }}
  button {{ border: 0; border-radius: 999px; background: { _color(color) }; color: #fff; padding: 8px 12px; cursor: pointer; }}
  #face {{ display: none; }}
</style>
</head>
<body>
<button id="face" type="button" title="打开对话"></button>
<div class="chat">
  <div class="log" id="log"></div>
  <form id="box">
    <input id="text" placeholder="和我说话…" autocomplete="off">
    <button type="submit">发送</button>
  </form>
</div>
<script>
(function () {{
  var title = {title};
  var paint = {paint};
  var face = document.getElementById("face");
  face.innerHTML = '<svg viewBox="0 0 64 64" width="42" height="42"><circle cx="32" cy="32" r="30" fill="' + paint + '"/><circle cx="22" cy="28" r="4" fill="#3b2a33"/><circle cx="42" cy="28" r="4" fill="#3b2a33"/><path d="M22 40 Q32 50 42 40" fill="none" stroke="#3b2a33" stroke-width="3" stroke-linecap="round"/></svg>';
  var logEl = document.getElementById("log");
  var history = [];
  function add(role, text) {{
    var row = document.createElement("div");
    row.className = "row " + role;
    row.textContent = text;
    logEl.appendChild(row);
    logEl.scrollTop = logEl.scrollHeight;
    history.push({{ role: role, content: text }});
  }}
  add("assistant", "我是" + title + "，直接在这里和我聊。");
  window.sidekick.ready = function (info) {{
    document.body.dataset.slot = (info && info.slot) || "";
  }};
  document.getElementById("box").onsubmit = function (event) {{
    event.preventDefault();
    var input = document.getElementById("text");
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    add("user", text);
    window.sidekick.chat(text, history.slice(0, -1)).then(function (reply) {{
      add("assistant", String(reply || "……"));
    }}).catch(function (error) {{
      add("assistant", error && error.message ? error.message : "没能回复");
    }});
  }};
}})();
</script>
</body>
</html>
"""


def write_companion(
    dest: Path,
    *,
    name: str,
    persona: str,
    color: str = "",
    plugin_id: str = "",
) -> Path:
    """Write one companion package into ``dest`` and return that directory."""
    title = (name or "小助手").strip()[:40] or "小助手"
    pid = plugin_id_for(title, plugin_id)
    voice = (persona or f"你是{title}，一个挂在Sidekick里的可爱小助手。用中文短句回复，语气亲切。").strip()[:2000]
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "persona.txt").write_text(voice, encoding="utf-8")
    (dest / "ui").mkdir(exist_ok=True)
    (dest / "ui" / "index.html").write_text(_page(title, color), encoding="utf-8")
    manifest = {
        "id": pid,
        "name": title,
        "version": "1.0.0",
        "description": voice[:280],
        "author": "EdgeSidekick",
        "source": "对话生成",
        "category": "本地工具",
        "tags": ["companion"],
        "ui": {
            "entry": "ui/index.html",
            "slots": ["overlay", "settings"],
            "label": title[:12],
            "edge": "right",
            "size": 56,
        },
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


def scaffold_dir(**kwargs: str) -> Path:
    root = Path(tempfile.mkdtemp(prefix="sidekick-plugin-"))
    return write_companion(root, **kwargs)


def title_from_task(task: str) -> str:
    """Short activity-bar name taken from the slash-command task."""
    text = " ".join((task or "").split())
    quoted = re.search(r"[「『\"“]([^」』\"”]{1,16})[」』\"”]", text)
    if quoted and quoted.group(1).strip():
        return quoted.group(1).strip()[:12]
    head = re.split(r"[，,。；;！!\n]", text, maxsplit=1)[0].strip()
    head = re.sub(r"^(请)?(帮我)?(生成|创建|做)(一个|个)?", "", head).strip()
    head = re.sub(r"^(是)?(一个|个)?", "", head).strip()
    return (head or "小助手")[:12]


def install_companion(task: str):
    """Install a chat companion whose persona is the user's task text."""
    import shutil

    from .store import install_from_dir

    title = title_from_task(task)
    folder = scaffold_dir(name=title, persona=task.strip())
    try:
        return install_from_dir(folder, source="slash", origin="generate_plugin")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
