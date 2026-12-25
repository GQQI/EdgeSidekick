"""Serve a plugin's browser face from inside its package directory.

The page runs in a sandboxed iframe. It cannot read the workbench origin.
``window.sidekick.invoke`` posts a message to the host, which calls only the
tools this plugin declared.
"""

from __future__ import annotations

import json
from pathlib import Path

from .manifest import CHROME_BARE, CHROME_PANEL

_BARE_DRAG_SKIP = "button,a,input,textarea,select,label"

UI_MEDIA = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}

# Self-contained 3D plugin UIs embed a compressed GLB and a WebGL runtime, so
# the entry document legitimately exceeds the old 2 MB ceiling.
MAX_UI_BYTES = 6_000_000

UI_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline' http://127.0.0.1:* http://localhost:*; "
    "style-src 'unsafe-inline' http://127.0.0.1:* http://localhost:*; "
    "img-src data: blob: http://127.0.0.1:* http://localhost:*; "
    "font-src data: http://127.0.0.1:* http://localhost:*; "
    "connect-src 'none'; "
    "frame-ancestors 'self'"
)


class UiAssetError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)


def resolve_ui_asset(package_dir: Path, asset_path: str) -> Path:
    """Return a file inside the package, or raise UiAssetError."""
    rel = (asset_path or "").replace("\\", "/").strip()
    if rel.startswith("/"):
        rel = rel[1:]
    if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
        raise UiAssetError("文件不存在")
    root = package_dir.resolve()
    path = (root / rel).resolve()
    if root not in path.parents or not path.is_file():
        raise UiAssetError("文件不存在")
    if path.suffix.lower() not in UI_MEDIA:
        raise UiAssetError("不提供该类型")
    if path.stat().st_size > MAX_UI_BYTES:
        raise UiAssetError("界面文件过大")
    return path


def _bare_drag_script() -> str:
    skip = json.dumps(_BARE_DRAG_SKIP)
    template = r"""
  var dragId = null;
  var dragFrame = 0;
  var lastMove = null;
  var skip = __SKIP__;
  function dragPoint(ev) {
    return { x: ev.screenX, y: ev.screenY };
  }
  function sendDrag(phase, point) {
    parent.postMessage({ source: "sidekick-plugin", pluginId: pluginId, type: "drag", phase: phase, x: point.x, y: point.y }, "*");
  }
  function flushMove() {
    dragFrame = 0;
    if (!lastMove) return;
    var point = lastMove;
    lastMove = null;
    sendDrag("move", point);
  }
  document.addEventListener("pointerdown", function(ev) {
    if (ev.button !== 0) return;
    var el = ev.target;
    if (el && el.closest && el.closest(skip)) return;
    // 3D canvases rotate on normal drag; Alt+drag hands the gesture to the
    // host so the plugin window can still be moved.
    var altDrag = el && el.closest && el.closest("[data-sidekick-drag='alt']");
    if (altDrag && !ev.altKey) return;
    dragId = ev.pointerId;
    lastMove = null;
    if (dragFrame) { cancelAnimationFrame(dragFrame); dragFrame = 0; }
    document.documentElement.classList.add("sidekick-dragging");
    sendDrag("start", dragPoint(ev));
  }, true);
  document.addEventListener("pointermove", function(ev) {
    if (dragId !== ev.pointerId) return;
    lastMove = dragPoint(ev);
    if (!dragFrame) dragFrame = requestAnimationFrame(flushMove);
  }, true);
  function endDrag(ev) {
    if (dragId !== ev.pointerId) return;
    dragId = null;
    if (dragFrame) { cancelAnimationFrame(dragFrame); dragFrame = 0; }
    var point = dragPoint(ev);
    // Push the last frame before the end marker so a slow postMessage bridge
    // never drops the final few pixels.
    if (lastMove) { sendDrag("move", lastMove); lastMove = null; }
    document.documentElement.classList.remove("sidekick-dragging");
    sendDrag("end", point);
  }
  document.addEventListener("pointerup", endDrag, true);
  document.addEventListener("pointercancel", endDrag, true);"""
    return template.replace("__SKIP__", skip)


def bridge_script(plugin_id: str, *, bare: bool = False) -> str:
    """Inline bootstrap. The plugin id is fixed by the host, not by the page."""
    pid = json.dumps(plugin_id)
    drag = _bare_drag_script() if bare else ""
    return f"""<script>
(function(){{
  var pluginId = {pid};
  var pending = {{}};
  var info = null;
  var readyFn = null;
  var agentState = null;
  var agentFns = [];
  var requestFns = [];
  var streamFns = [];
  var seenStream = {{}};
  var requestQueue = [];
  var seenRequests = {{}};
  function notifyAgent() {{
    for (var i = 0; i < agentFns.length; i++) {{
      try {{ agentFns[i](agentState); }} catch (e) {{}}
    }}
    try {{ window.dispatchEvent(new CustomEvent("sidekick-agent", {{ detail: agentState }})); }} catch (e) {{}}
  }}
  function notifyRequest(req) {{
    if (!req) return;
    if (req.request_id) {{
      if (seenRequests[req.request_id]) return;
      seenRequests[req.request_id] = true;
    }}
    if (!requestFns.length) requestQueue.push(req);
    for (var i = 0; i < requestFns.length; i++) {{
      try {{ requestFns[i](req); }} catch (e) {{}}
    }}
    try {{ window.dispatchEvent(new CustomEvent("sidekick-request", {{ detail: req }})); }} catch (e) {{}}
  }}
  function notifyStream(ev) {{
    if (!ev) return;
    if (ev.id) {{
      if (seenStream[ev.id]) return;
      seenStream[ev.id] = true;
    }}
    for (var i = 0; i < streamFns.length; i++) {{
      try {{ streamFns[i](ev); }} catch (e) {{}}
    }}
    try {{ window.dispatchEvent(new CustomEvent("sidekick-stream", {{ detail: ev }})); }} catch (e) {{}}
  }}
  window.sidekick = {{
    pluginId: pluginId,
    get info() {{ return info; }},
    get agent() {{ return agentState; }},
    onAgent: function(fn) {{
      if (typeof fn !== "function") return function(){{}};
      agentFns.push(fn);
      if (agentState) {{ try {{ fn(agentState); }} catch (e) {{}} }}
      return function() {{
        var i = agentFns.indexOf(fn);
        if (i >= 0) agentFns.splice(i, 1);
      }};
    }},
    // The agent called one of this plugin's interaction tools; the page must
    // render the prompt and answer through sidekick.respond(request_id, value).
    onRequest: function(fn) {{
      if (typeof fn !== "function") return function(){{}};
      requestFns.push(fn);
      if (requestQueue.length) {{
        var queued = requestQueue;
        requestQueue = [];
        for (var q = 0; q < queued.length; q++) {{
          try {{ fn(queued[q]); }} catch (e) {{}}
        }}
      }}
      return function() {{
        var i = requestFns.indexOf(fn);
        if (i >= 0) requestFns.splice(i, 1);
      }};
    }},
    // Long-lived session events (tool progress, agent notices, requests).
    onStream: function(fn) {{
      if (typeof fn !== "function") return function(){{}};
      streamFns.push(fn);
      return function() {{
        var i = streamFns.indexOf(fn);
        if (i >= 0) streamFns.splice(i, 1);
      }};
    }},
    // Publish into the session stream. toAgent=true lets the assistant react
    // at its next step; durable=true also keeps it for the next turn.
    publish: function(type, summary, data, opts) {{
      var o = opts || {{}};
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "publish",
          streamType: String(type || "event"),
          summary: String(summary || ""),
          data: data === undefined ? null : data,
          toAgent: o.toAgent !== false,
          durable: !!o.durable,
          requestId: requestId
        }}, "*");
      }});
    }},
    // Send one message into a running streaming tool's stdin (host → tool).
    sendTool: function(type, data, summary) {{
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "tool-message",
          toolType: String(type || "message"),
          streamSummary: String(summary || ""),
          data: data === undefined ? null : data,
          requestId: requestId
        }}, "*");
      }});
    }},
    respond: function(interactionId, value) {{
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "respond",
          interactionId: String(interactionId || ""),
          value: value === undefined ? null : value,
          requestId: requestId
        }}, "*");
      }});
    }},
    set ready(fn) {{
      readyFn = fn;
      if (info && typeof fn === "function") fn(info);
    }},
    get ready() {{ return readyFn; }},
    invoke: function(tool, params) {{
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "invoke",
          tool: String(tool || ""),
          params: params || {{}},
          requestId: requestId
        }}, "*");
      }});
    }},
    chat: function(message, history) {{
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "chat",
          message: String(message || ""),
          history: history || [],
          requestId: requestId
        }}, "*");
      }});
    }},
    // Report what the user just did in the plugin UI. The host appends it to
    // the current chat and the next agent turn gets a bounded digest.
    emit: function(topic, summary, data) {{
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "emit",
          topic: String(topic || ""),
          summary: String(summary || ""),
          data: data === undefined ? null : data,
          requestId: requestId
        }}, "*");
      }});
    }},
    // Ask the user to confirm inside the plugin flow. Resolves true/false.
    confirm: function(options) {{
      var opts = options || {{}};
      return new Promise(function(resolve, reject) {{
        var requestId = Math.random().toString(36).slice(2);
        pending[requestId] = {{ resolve: resolve, reject: reject }};
        parent.postMessage({{
          source: "sidekick-plugin",
          pluginId: pluginId,
          type: "confirm",
          message: String(opts.message || opts.title || "确认"),
          body: String(opts.body || ""),
          confirmLabel: String(opts.confirmLabel || "确认"),
          cancelLabel: String(opts.cancelLabel || "取消"),
          requestId: requestId
        }}, "*");
      }});
    }},
    open: function() {{
      parent.postMessage({{ source: "sidekick-plugin", pluginId: pluginId, type: "open" }}, "*");
    }},
    close: function() {{
      parent.postMessage({{ source: "sidekick-plugin", pluginId: pluginId, type: "close" }}, "*");
    }}
  }};
  window.addEventListener("message", function(event) {{
    var data = event.data;
    if (!data || data.source !== "sidekick-host" || data.pluginId !== pluginId) return;
    if (data.type === "drag-end") {{
      try {{
        if (typeof dragId !== "undefined") dragId = null;
        if (typeof dragFrame !== "undefined" && dragFrame) {{
          cancelAnimationFrame(dragFrame);
          dragFrame = 0;
        }}
        if (typeof lastMove !== "undefined") lastMove = null;
        document.documentElement.classList.remove("sidekick-dragging");
      }} catch (e) {{}}
      return;
    }}
    if (data.type === "agent") {{
      agentState = data.state || null;
      notifyAgent();
      return;
    }}
    if (data.type === "request") {{
      notifyRequest(data.request || null);
      return;
    }}
    if (data.type === "stream") {{
      var streamEvent = data.event || null;
      if (streamEvent) {{
        if (streamEvent.type === "request" && streamEvent.data) {{
          notifyRequest(streamEvent.data);
        }} else if (streamEvent.type === "resolved" && streamEvent.data) {{
          try {{ window.dispatchEvent(new CustomEvent("sidekick-request-done", {{ detail: streamEvent.data }})); }} catch (e) {{}}
        }}
        notifyStream(streamEvent);
      }}
      return;
    }}
    if (data.type === "info") {{
      info = data.info || null;
      if (info && info.agent) {{
        agentState = info.agent;
        notifyAgent();
      }}
      if (typeof readyFn === "function") readyFn(info);
      return;
    }}
    var item = pending[data.requestId];
    if (!item) return;
    delete pending[data.requestId];
    if (data.ok) item.resolve(data.result);
    else item.reject(new Error(data.error || "invoke failed"));
  }});
  document.addEventListener("keydown", function(ev) {{
    if (ev.repeat || !ev.ctrlKey || ev.metaKey || (ev.shiftKey && ev.altKey)) return;
    if (ev.key < "1" || ev.key > "9") return;
    var el = ev.target;
    var tag = el && el.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (el && el.isContentEditable)) return;
    ev.preventDefault();
    parent.postMessage({{ source: "sidekick-plugin", pluginId: pluginId, type: "hotkey", key: ev.key, shift: !!ev.shiftKey, alt: !!ev.altKey }}, "*");
  }});
  var timer = setInterval(function() {{
    if (info) {{ clearInterval(timer); return; }}
    parent.postMessage({{ source: "sidekick-plugin", pluginId: pluginId, type: "hello" }}, "*");
  }}, 200);
  parent.postMessage({{ source: "sidekick-plugin", pluginId: pluginId, type: "hello" }}, "*");
  // The workbench owns the window chrome: unless the page already built its own
  // menu, hand the right-click to the host so display mode can be changed there.
  // Only the floating/docked window does this — other slots keep the browser menu.
  document.addEventListener("contextmenu", function(ev) {{
    if (ev.defaultPrevented || !info || info.slot !== "overlay") return;
    ev.preventDefault();
    parent.postMessage({{
      source: "sidekick-plugin",
      pluginId: pluginId,
      type: "contextmenu",
      x: ev.clientX,
      y: ev.clientY
    }}, "*");
  }});
{drag}
}})();
</script>"""


def inject_bridge(html: str, plugin_id: str, *, chrome: str = CHROME_PANEL) -> str:
    """Inject the host bridge and a CSP meta tag.

    The workbench renders the page with ``srcdoc``. A response CSP header does
    not apply there, so the same policy is also written into the document.
    """
    bare = chrome == CHROME_BARE
    script = bridge_script(plugin_id, bare=bare)
    meta = f'<meta http-equiv="Content-Security-Policy" content="{UI_CSP}">'
    transparent = "background:transparent!important;overflow:hidden;" if bare else ""
    fit = (
        "<style id=\"sidekick-fit\">"
        "html,body{width:100%!important;max-width:100%!important;min-width:0!important;"
        "height:100%;margin:0;box-sizing:border-box;"
        + transparent
        + "}"
        "*,*::before,*::after{box-sizing:border-box;}"
        "img,canvas,svg,video,table,pre,iframe{max-width:100%;}"
        "</style>"
    )
    block = meta + fit + script
    lower = html.lower()
    head = lower.find("<head>")
    if head >= 0:
        at = head + len("<head>")
        return html[:at] + block + html[at:]
    return block + html
