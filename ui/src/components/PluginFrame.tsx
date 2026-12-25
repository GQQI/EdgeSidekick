import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  answerPluginInteraction,
  appendPluginEvent,
  fetchPluginDocument,
  invokePluginChat,
  invokePluginTool,
  publishPluginStream,
  subscribePluginStream,
  type InstalledPlugin,
  type PluginCallResult,
} from "../api";
import { AGENT_ACTIVITY_EVENT, currentAgentActivity, type AgentActivity } from "../agentActivity";
import { PLUGIN_ACTIVITY_EVENT } from "../pluginActivity";
import type { PluginStreamEvent } from "../pluginStream";
import {
  PLUGIN_INTERACTION_EVENT,
  forgetPluginInteraction,
  pluginInteractionSession,
  rememberPluginInteraction,
  takePluginInteractions,
  type PluginInteractionRequest,
} from "../pluginInteractions";

export type PluginSlot = "overlay" | "activity" | "settings";

type HostMessage = {
  source?: string;
  pluginId?: string;
  type?: string;
  tool?: string;
  params?: Record<string, unknown>;
  message?: string;
  body?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  data?: unknown;
  topic?: string;
  summary?: string;
  interactionId?: string;
  value?: unknown;
  streamType?: string;
  streamSummary?: string;
  toolType?: string;
  toAgent?: boolean;
  durable?: boolean;
  event?: PluginStreamEvent;
  history?: Array<{ role?: string; content?: string }>;
  requestId?: string;
  key?: string;
  shift?: boolean;
  alt?: boolean;
  phase?: string;
  x?: number;
  y?: number;
};

type ConfirmRequest = {
  requestId: string;
  message: string;
  body: string;
  confirmLabel: string;
  cancelLabel: string;
};

function reply(target: Window, pluginId: string, body: Record<string, unknown>) {
  target.postMessage({ source: "sidekick-host", pluginId, ...body }, "*");
}

/** Sandboxed plugin page. Scripts run; the page origin cannot read the workbench. */
export function PluginFrame({
  plugin,
  slot,
  className,
  sessionId,
}: {
  plugin: InstalledPlugin;
  slot: PluginSlot;
  className?: string;
  sessionId?: string | null;
}) {
  const frameRef = useRef<HTMLIFrameElement>(null);
  const [html, setHtml] = useState("");
  const [loadError, setLoadError] = useState("");
  const [confirmReq, setConfirmReq] = useState<ConfirmRequest | null>(null);
  const confirmRef = useRef<ConfirmRequest | null>(null);
  const entry = plugin.ui?.entry || "ui/index.html";
  const path = `/api/plugins/${encodeURIComponent(plugin.id)}/ui/${entry.split("/").map(encodeURIComponent).join("/")}`;

  const decideConfirm = (ok: boolean) => {
    const req = confirmRef.current;
    if (!req) return;
    confirmRef.current = null;
    setConfirmReq(null);
    const frame = frameRef.current?.contentWindow;
    if (frame) {
      reply(frame, plugin.id, { type: "result", requestId: req.requestId, ok: true, result: ok });
    }
  };

  const sendInteraction = (request: PluginInteractionRequest) => {
    const frame = frameRef.current?.contentWindow;
    if (!frame) return;
    reply(frame, plugin.id, { type: "request", request });
  };

  useEffect(() => {
    const onRequest = (event: Event) => {
      const request = (event as CustomEvent<PluginInteractionRequest>).detail;
      if (!request || request.plugin_id !== plugin.id) return;
      if (request.slot && request.slot !== slot) return;
      sendInteraction(request);
    };
    window.addEventListener(PLUGIN_INTERACTION_EVENT, onRequest);
    return () => window.removeEventListener(PLUGIN_INTERACTION_EVENT, onRequest);
  }, [plugin.id, slot]);

  // Long-lived session stream: agent/tool events and plugin-page requests.
  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    let stopped = false;
    let retry: number | null = null;
    let attempt = 0;
    const run = async () => {
      try {
        await subscribePluginStream(
          sessionId,
          (event) => {
            if (!event || event.plugin_id !== plugin.id) return;
            attempt = 0;
            if (event.type === "request" && event.data) {
              const request = event.data as PluginInteractionRequest;
              if (request?.request_id) {
                rememberPluginInteraction({
                  ...request,
                  plugin_id: event.plugin_id,
                  plugin_name: event.plugin_name,
                });
              }
            } else if (event.type === "resolved" && event.data) {
              const requestId = String((event.data as { request_id?: string }).request_id || "");
              if (requestId) forgetPluginInteraction(requestId);
            }
            const frame = frameRef.current?.contentWindow;
            if (frame) reply(frame, plugin.id, { type: "stream", event });
          },
          controller.signal,
        );
      } catch {
        /* reconnect below */
      }
      if (!stopped && !controller.signal.aborted) {
        const delay = Math.min(15000, 1500 * 2 ** Math.min(attempt, 3));
        attempt += 1;
        retry = window.setTimeout(() => void run(), delay);
      }
    };
    void run();
    return () => {
      stopped = true;
      controller.abort();
      if (retry != null) window.clearTimeout(retry);
    };
  }, [sessionId, plugin.id, slot]);

  useEffect(() => {
    let live = true;
    setHtml("");
    setLoadError("");
    void fetchPluginDocument(path)
      .then((text) => {
        if (live) setHtml(text);
      })
      .catch((error: unknown) => {
        if (live) setLoadError(error instanceof Error ? error.message : "加载插件页面失败");
      });
    return () => {
      live = false;
    };
  }, [path]);

  useEffect(() => {
    const onMessage = (event: MessageEvent<HostMessage>) => {
      const frame = frameRef.current?.contentWindow;
      if (!frame || event.source !== frame) return;
      const data = event.data;
      if (!data || data.source !== "sidekick-plugin" || data.pluginId !== plugin.id) return;
      if (data.type === "open") {
        window.dispatchEvent(
          new CustomEvent("sidekick-open-plugin", { detail: { id: plugin.id, slot } }),
        );
        return;
      }
      if (data.type === "close") {
        window.dispatchEvent(
          new CustomEvent("sidekick-close-plugin", { detail: { id: plugin.id, slot } }),
        );
        return;
      }
      if (data.type === "hotkey" && data.key) {
        window.dispatchEvent(
          new CustomEvent("sidekick-plugin-hotkey", {
            detail: { key: data.key, shift: Boolean(data.shift), alt: Boolean(data.alt) },
          }),
        );
        return;
      }
      if (data.type === "drag" && slot === "overlay") {
        window.dispatchEvent(
          new CustomEvent("sidekick-plugin-drag", {
            detail: { id: plugin.id, phase: data.phase, x: data.x, y: data.y },
          }),
        );
        return;
      }
      if (data.type === "contextmenu" && slot === "overlay") {
        // iframe-local coordinates → workbench viewport coordinates.
        const rect = frameRef.current?.getBoundingClientRect();
        if (!rect) return;
        window.dispatchEvent(
          new CustomEvent("sidekick-plugin-contextmenu", {
            detail: { id: plugin.id, x: rect.left + (data.x ?? 0), y: rect.top + (data.y ?? 0) },
          }),
        );
        return;
      }
      if (data.type === "chat" && data.requestId) {
        const requestId = data.requestId;
        void invokePluginChat(plugin.id, data.message || "", data.history || [])
          .then((result) => {
            reply(frame, plugin.id, {
              type: "result",
              requestId,
              ok: result.ok,
              result: result.reply,
              error: result.error,
            });
          })
          .catch((error: unknown) => {
            reply(frame, plugin.id, {
              type: "result",
              requestId,
              ok: false,
              error: error instanceof Error ? error.message : "chat failed",
            });
          });
        return;
      }
      if (data.type === "emit" && data.requestId) {
        const requestId = data.requestId;
        const summary = String(data.summary || "").trim();
        if (!sessionId || !summary) {
          reply(frame, plugin.id, {
            type: "result",
            requestId,
            ok: false,
            error: sessionId ? "缺少摘要" : "先打开一个对话",
          });
          return;
        }
        let payload: unknown = null;
        try {
          const text = JSON.stringify(data.data ?? null);
          if (text && text.length <= 8192) payload = JSON.parse(text);
        } catch {
          payload = null;
        }
        void appendPluginEvent(sessionId, {
          plugin_id: plugin.id,
          topic: String(data.topic || ""),
          summary,
          data: payload,
        })
          .then((event) => {
            window.dispatchEvent(new CustomEvent(PLUGIN_ACTIVITY_EVENT, { detail: event }));
            reply(frame, plugin.id, { type: "result", requestId, ok: true, result: event });
          })
          .catch((error: unknown) => {
            reply(frame, plugin.id, {
              type: "result",
              requestId,
              ok: false,
              error: error instanceof Error ? error.message : "emit failed",
            });
          });
        return;
      }
      if (data.type === "confirm" && data.requestId) {
        if (confirmRef.current) {
          reply(frame, plugin.id, {
            type: "result",
            requestId: data.requestId,
            ok: false,
            error: "已有待确认的请求",
          });
          return;
        }
        const req: ConfirmRequest = {
          requestId: data.requestId,
          message: String(data.message || "确认"),
          body: String(data.body || ""),
          confirmLabel: String(data.confirmLabel || "确认"),
          cancelLabel: String(data.cancelLabel || "取消"),
        };
        confirmRef.current = req;
        setConfirmReq(req);
        return;
      }
      if (data.type === "publish" && data.requestId) {
        const ackId = data.requestId;
        if (!sessionId) {
          reply(frame, plugin.id, { type: "result", requestId: ackId, ok: false, error: "先打开一个对话" });
          return;
        }
        let payload: unknown = null;
        try {
          const text = JSON.stringify(data.data ?? null);
          if (text && text.length <= 8192) payload = JSON.parse(text);
        } catch {
          payload = null;
        }
        void publishPluginStream(sessionId, {
          plugin_id: plugin.id,
          type: String(data.streamType || "event"),
          summary: String(data.streamSummary || ""),
          data: payload,
          to_agent: data.toAgent !== false,
          durable: Boolean(data.durable),
        })
          .then((event) => {
            reply(frame, plugin.id, { type: "result", requestId: ackId, ok: true, result: event });
          })
          .catch((error: unknown) => {
            reply(frame, plugin.id, {
              type: "result",
              requestId: ackId,
              ok: false,
              error: error instanceof Error ? error.message : "publish failed",
            });
          });
        return;
      }
      if (data.type === "tool-message" && data.requestId) {
        const ackId = data.requestId;
        if (!sessionId) {
          reply(frame, plugin.id, { type: "result", requestId: ackId, ok: false, error: "先打开一个对话" });
          return;
        }
        let payload: unknown = null;
        try {
          const text = JSON.stringify(data.data ?? null);
          if (text && text.length <= 8192) payload = JSON.parse(text);
        } catch {
          payload = null;
        }
        void publishPluginStream(sessionId, {
          plugin_id: plugin.id,
          type: String(data.toolType || "message"),
          summary: String(data.streamSummary || data.message || ""),
          data: payload,
          to_tool: true,
        })
          .then((result) => {
            reply(frame, plugin.id, { type: "result", requestId: ackId, ok: true, result });
          })
          .catch((error: unknown) => {
            reply(frame, plugin.id, {
              type: "result",
              requestId: ackId,
              ok: false,
              error: error instanceof Error ? error.message : "tool message failed",
            });
          });
        return;
      }
      if (data.type === "respond" && data.interactionId) {
        const ackId = data.requestId || "";
        const interactionId = data.interactionId;
        const targetSession = pluginInteractionSession(interactionId) || sessionId || "";
        if (!targetSession) {
          reply(frame, plugin.id, { type: "result", requestId: ackId, ok: false, error: "先打开一个对话" });
          return;
        }
        void answerPluginInteraction(targetSession, interactionId, data.value ?? null)
          .then(() => {
            forgetPluginInteraction(interactionId);
            reply(frame, plugin.id, { type: "result", requestId: ackId, ok: true, result: true });
          })
          .catch((error: unknown) => {
            reply(frame, plugin.id, {
              type: "result",
              requestId: ackId,
              ok: false,
              error: error instanceof Error ? error.message : "respond failed",
            });
          });
        return;
      }
      if (data.type === "hello") {
        reply(frame, plugin.id, {
          type: "info",
          info: {
            id: plugin.id,
            name: plugin.name,
            slot,
            sessionId: sessionId || "",
            tools: plugin.tools,
            surfaces: plugin.capabilities?.surfaces || [],
            agent: currentAgentActivity(),
          },
        });
        // Requests that arrived before this page mounted are delivered now.
        for (const request of takePluginInteractions(plugin.id)) {
          if (request.slot && request.slot !== slot) continue;
          reply(frame, plugin.id, { type: "request", request });
        }
        return;
      }
      if (data.type !== "invoke" || !data.requestId) return;
      const requestId = data.requestId;
      const tool = data.tool || "";
      void invokePluginTool(plugin.id, tool, data.params || {})
        .then((result: PluginCallResult) => {
          reply(frame, plugin.id, {
            type: "result",
            requestId,
            ok: result.ok,
            result: result.result,
            error: result.error,
          });
        })
        .catch((error: unknown) => {
          reply(frame, plugin.id, {
            type: "result",
            requestId,
            ok: false,
            error: error instanceof Error ? error.message : "invoke failed",
          });
        });
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [plugin, slot, sessionId]);

  useEffect(() => {
    const onDragEnd = (event: Event) => {
      const id = (event as CustomEvent<{ id?: string }>).detail?.id;
      if (id && id !== plugin.id) return;
      const frame = frameRef.current?.contentWindow;
      if (frame) reply(frame, plugin.id, { type: "drag-end" });
    };
    window.addEventListener("sidekick-plugin-drag-end", onDragEnd);
    return () => window.removeEventListener("sidekick-plugin-drag-end", onDragEnd);
  }, [plugin.id]);

  useEffect(() => {
    const onAgent = (event: Event) => {
      const frame = frameRef.current?.contentWindow;
      if (!frame) return;
      const state = (event as CustomEvent<AgentActivity>).detail;
      if (!state) return;
      reply(frame, plugin.id, { type: "agent", state });
    };
    window.addEventListener(AGENT_ACTIVITY_EVENT, onAgent);
    return () => window.removeEventListener(AGENT_ACTIVITY_EVENT, onAgent);
  }, [plugin.id]);

  if (loadError) return <p className="hint plugin-page-missing">{loadError}</p>;
  if (!html) return null;
  return (
    <>
      <iframe
        ref={frameRef}
        className={className ? `plugin-frame ${className}` : "plugin-frame"}
        title={plugin.ui?.label || plugin.name}
        sandbox="allow-scripts"
        srcDoc={html}
      />
      {confirmReq
        ? createPortal(
            <div className="plugin-confirm-mask" onClick={() => decideConfirm(false)}>
              <div
                className="plugin-confirm"
                role="dialog"
                aria-modal="true"
                onClick={(event) => event.stopPropagation()}
              >
                <strong>{confirmReq.message}</strong>
                {confirmReq.body ? <p>{confirmReq.body}</p> : null}
                <div className="plugin-confirm-actions">
                  <button type="button" className="ghost" onClick={() => decideConfirm(false)}>
                    {confirmReq.cancelLabel}
                  </button>
                  <button type="button" className="primary" onClick={() => decideConfirm(true)}>
                    {confirmReq.confirmLabel}
                  </button>
                </div>
              </div>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
