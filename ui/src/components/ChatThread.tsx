import { memo, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { AgentCanvas } from "./AgentCanvas";
import {
  expandAssistantMessages,
} from "../utils/assistantDisplay";
import { sameVisibleSentence } from "../utils/streamRepeats";
import { AskDialog } from "./AskDialog";
import { ChatBubble, ToolChip } from "./ChatBubble";
import { ChatProcessGroup, type ProcessEntry } from "./ChatProcessGroup";
import { IconRobotCube } from "./IconRobotCube";
import type { AskPrompt, ChatMsg, DetailView, SubNode } from "../types/chat";
import { ASK_CUSTOM_KEY } from "../types/chat";
import {
  buildSuggestions,
  greetingKey,
  groupCanvasRootsByStage,
} from "../utils/chatHelpers";
import type { MsgKey } from "../i18n";
import { notifyPluginsChanged } from "./PluginSurfaces";

/** Drop a later bubble that only repeats the previous answer or its thought. */
function collapseRepeatedBubbles(messages: ChatMsg[]): ChatMsg[] {
  const out: ChatMsg[] = [];
  for (const m of messages) {
    const prev = out[out.length - 1];
    const repeatsPrev =
      m.role === "assistant" &&
      !m.tool &&
      prev?.role === "assistant" &&
      !prev.tool &&
      Boolean((prev.content || "").trim()) &&
      Boolean((m.content || "").trim()) &&
      sameVisibleSentence(prev.content, m.content);
    if (repeatsPrev) continue;
    if (
      prev?.role === "assistant" &&
      !prev.tool &&
      !(prev.content || "").trim() &&
      m.role === "assistant" &&
      !m.tool &&
      sameVisibleSentence(prev.reasoning, m.content)
    ) {
      out.pop();
    }
    out.push(m);
  }
  return out;
}

type ThreadRenderItem =
  | { kind: "msg"; msg: ChatMsg }
  | { kind: "process"; key: string; entries: ProcessEntry[] };

/** True when this assistant row is the final answer of the current turn. */
function isFinalAssistantMessage(messages: ChatMsg[], index: number): boolean {
  for (let j = index + 1; j < messages.length; j += 1) {
    const next = messages[j];
    if (next.role === "user") return true;
    if (next.role === "tool" || next.role === "subagent") return false;
    if (next.role === "system" || next.role === "plugin") return false;
    if (next.role === "assistant") {
      if (
        (next.content || "").trim() ||
        next.streaming ||
        next.reasoning ||
        next.reasoningStreaming
      ) {
        return false;
      }
    }
  }
  return true;
}

/** Fold thinking + tool calls between user turns into compact process groups. */
function buildRenderItems(messages: ChatMsg[]): ThreadRenderItem[] {
  const out: ThreadRenderItem[] = [];
  let entries: ProcessEntry[] = [];
  let turnSeed = "initial";
  let groupIndex = 0;

  const flushProcess = () => {
    if (!entries.length) return;
    const key = `${turnSeed}-p${groupIndex}`;
    groupIndex += 1;
    out.push({ kind: "process", key, entries });
    entries = [];
  };

  for (let i = 0; i < messages.length; i += 1) {
    const m = messages[i];
    if (m.role === "user") {
      flushProcess();
      out.push({ kind: "msg", msg: m });
      turnSeed = m.id;
      groupIndex = 0;
      continue;
    }
    if (m.role === "tool" && m.tool) {
      entries.push({ kind: "tool", msg: m });
      continue;
    }
    if (m.role === "assistant") {
      const content = (m.content || "").trim();
      const final = isFinalAssistantMessage(messages, i);
      if (!final || !content) {
        entries.push({ kind: "assistant", msg: m });
        continue;
      }
      const reasoning = (m.reasoning || "").trim();
      const showReasoning =
        Boolean(reasoning) &&
        (Boolean(m.reasoningStreaming) ||
          !sameVisibleSentence(reasoning, content));
      if (showReasoning) {
        entries.push({
          kind: "assistant",
          msg: {
            ...m,
            content: "",
            streaming: false,
            reasoningStreaming: Boolean(m.reasoningStreaming),
          },
        });
      }
      flushProcess();
      out.push({
        kind: "msg",
        msg: showReasoning
          ? { ...m, reasoning: undefined, reasoningStreaming: undefined }
          : m,
      });
      continue;
    }
    if (m.role === "subagent") {
      flushProcess();
      out.push({ kind: "msg", msg: m });
      continue;
    }
    flushProcess();
    out.push({ kind: "msg", msg: m });
  }
  flushProcess();
  return out;
}

export type ChatThreadProps = {
  t: (key: MsgKey, ...args: string[]) => string;
  messages: ChatMsg[];
  busy: boolean;
  stopping: boolean;
  queuedCount: number;
  compressState: {
    active: boolean;
    message: string;
    attempt: number;
    maxAttempts: number;
    before: number;
    after?: number;
  } | null;
  detail: DetailView;
  editingId: string | null;
  editDraft: string;
  copiedId: string | null;
  threadRef: RefObject<HTMLDivElement | null>;
  bottomRef: RefObject<HTMLDivElement | null>;
  onSetDetail: (d: DetailView) => void;
  onSend: (text?: string) => void;
  onStopChat: () => void;
  onCopyBubble: (id: string, text: string) => void;
  onStartEditUser: (id: string, content: string) => void;
  onEditDraftChange: (text: string) => void;
  onCancelEdit: () => void;
  onRequestSubmitEdit: (msgId: string) => void;
  onToast: (msg: string) => void;
  onCtrlClickUrl?: (url: string, clientX: number, clientY: number) => void;
  askPrompt?: AskPrompt | null;
  askChoice?: string;
  askOtherText?: string;
  askSubmitting?: boolean;
  onResolveAsk?: (choice: string, otherText?: string) => void;
  onAskChoice?: (key: string) => void;
  onAskOtherText?: (text: string) => void;
  runningJobs?: { job_id: string; command: string; elapsed_sec?: number }[];
  onOpenJobs?: (jobId?: string) => void;
  /** Optional names for speaker-label inference only (not shown as a roster). */
  knownSpeakers?: string[];
};

function useCanvasByStage(messages: ChatMsg[]) {
  const cacheRef = useRef<{ nodes: SubNode[]; map: Map<number, SubNode[]> } | null>(null);
  const nodes: SubNode[] = [];
  for (const m of messages) {
    if (m.role === "subagent" && m.subagent) nodes.push(m.subagent);
  }
  const prev = cacheRef.current;
  if (prev && prev.nodes.length === nodes.length && prev.nodes.every((n, i) => n === nodes[i])) {
    return prev.map;
  }
  const map = groupCanvasRootsByStage(messages);
  cacheRef.current = { nodes, map };
  return map;
}

export const ChatThread = memo(function ChatThread({
  t,
  messages,
  busy,
  stopping,
  queuedCount,
  compressState,
  detail,
  editingId,
  editDraft,
  copiedId,
  threadRef,
  bottomRef,
  onSetDetail,
  onSend,
  onStopChat,
  onCopyBubble,
  onStartEditUser,
  onEditDraftChange,
  onCancelEdit,
  onRequestSubmitEdit,
  onToast,
  onCtrlClickUrl,
  askPrompt,
  askChoice = "",
  askOtherText = "",
  askSubmitting = false,
  onResolveAsk,
  onAskChoice,
  onAskOtherText,
  runningJobs = [],
  onOpenJobs,
  knownSpeakers = [],
}: ChatThreadProps) {
  // Cache expand so typing in the composer does not rebuild every bubble identity.
  const pluginNoted = useRef(new Set<string>());
  useEffect(() => {
    for (const item of messages) {
      const tool = item.role === "tool" ? item.tool : undefined;
      if (!tool || (tool.name !== "author_install" && tool.name !== "plugin_create") || tool.status !== "done") continue;
      if (pluginNoted.current.has(item.id)) continue;
      pluginNoted.current.add(item.id);
      notifyPluginsChanged();
    }
  }, [messages]);
  const displayMessages = useMemo(
    () =>
      collapseRepeatedBubbles(
        messages.flatMap((m) => expandAssistantMessages(m, knownSpeakers)),
      ),
    [messages, knownSpeakers],
  );
  const renderItems = useMemo(() => buildRenderItems(displayMessages), [displayMessages]);
  const canvasByStage = useCanvasByStage(messages);
  const canvasShown = new Set<number>();
  let hasStreaming = false;
  const runningKey = runningJobs.map((job) => job.job_id).join("\n");
  const announcedJobs = useRef(new Set<string>());
  const [jobsBannerOn, setJobsBannerOn] = useState(false);
  useEffect(() => {
    const ids = runningKey.split("\n").filter(Boolean);
    const fresh = ids.filter((id) => !announcedJobs.current.has(id));
    if (!fresh.length) return;
    for (const id of fresh) announcedJobs.current.add(id);
    setJobsBannerOn(true);
    const timer = window.setTimeout(() => setJobsBannerOn(false), 3000);
    return () => window.clearTimeout(timer);
  }, [runningKey]);

  return (
    <>
      {jobsBannerOn && runningJobs.length > 0 && (
        <button
          type="button"
          className="jobs-banner"
          onClick={() => onOpenJobs?.(runningJobs[0]?.job_id)}
        >
          <span className="jobs-banner-dot" />
          <strong>{t("jobsBanner")}</strong>
          <span>
            {runningJobs[0]?.command || ""}
            {runningJobs.length > 1 ? ` · +${runningJobs.length - 1}` : ""}
          </span>
          <em>{t("jobsOpen")}</em>
        </button>
      )}
      {compressState?.active && (
        <div className="compress-banner">
          <div className="compress-banner-text">
            <strong>
              {compressState.after != null ? t("compressReset") : t("compressResetting")}
            </strong>
            <span>{compressState.message}</span>
          </div>
          <div className="compress-track">
            <div
              className="compress-fill"
              style={{
                width:
                  compressState.after != null
                    ? "100%"
                    : `${Math.min(
                        95,
                        Math.round(
                          (Math.max(1, compressState.attempt) /
                            Math.max(1, compressState.maxAttempts)) *
                            100,
                        ),
                      )}%`,
              }}
            />
          </div>
          <div className="compress-meta">
            {compressState.after != null
              ? `${compressState.before} → ${compressState.after}`
              : `第 ${compressState.attempt || 1}/${compressState.maxAttempts} 轮`}
          </div>
        </div>
      )}
            <div className="thread" ref={threadRef}>
        <div className="thread-inner">
{messages.length === 0 && !busy && (
            <div className="empty">
              <div className="empty-hero">
                <span className="empty-hero-icon">
                  <IconRobotCube size={40} />
                </span>
                <h3>{t(greetingKey())}</h3>
                <p>{t("tagline")}</p>
              </div>
              <div className="suggestions">
                {buildSuggestions(t).map((s) => (
                  <button key={s.text} type="button" onClick={() => void onSend(s.text)}>
                    {s.label}
                  </button>
                ))}
              </div>
            </div>
          )}
          {renderItems.map((item) => {
            if (item.kind === "process") {
              const live = item.entries.some(
                (entry) =>
                  entry.msg.streaming ||
                  entry.msg.reasoningStreaming ||
                  (entry.kind === "tool" &&
                    entry.msg.tool &&
                    (entry.msg.tool.status === "streaming" ||
                      entry.msg.tool.status === "running" ||
                      entry.msg.tool.status === "pending")),
              );
              if (live) hasStreaming = true;
              return (
                <ChatProcessGroup
                  key={item.key}
                  t={t}
                  entries={item.entries}
                  detail={detail}
                  onSetDetail={onSetDetail}
                />
              );
            }
            const m = item.msg;
            if (m.streaming) hasStreaming = true;
            if (m.role === "tool" && m.tool) {
              const active = detail?.type === "tool" && detail.tool.callId === m.tool.callId;
              return (
                <ToolChip
                  key={m.id}
                  message={m}
                  active={active}
                  t={t}
                  onSetDetail={onSetDetail}
                />
              );
            }
            if (m.role === "subagent" && m.subagent) {
              const stage = m.stage ?? 0;
              if (canvasShown.has(stage)) return null;
              canvasShown.add(stage);
              const group = canvasByStage.get(stage) || [];
              return (
                <AgentCanvas
                  key={`canvas-${stage}`}
                  nodes={group}
                  t={t}
                  detail={detail}
                  onSetDetail={onSetDetail}
                  anchorId={m.id}
                />
              );
            }
            return (
              <ChatBubble
                key={m.id}
                message={m}
                t={t}
                busy={busy}
                editing={editingId === m.id}
                editDraft={editingId === m.id ? editDraft : ""}
                copied={copiedId === m.id}
                onSetDetail={onSetDetail}
                onCopyBubble={onCopyBubble}
                onStartEditUser={onStartEditUser}
                onEditDraftChange={onEditDraftChange}
                onCancelEdit={onCancelEdit}
                onRequestSubmitEdit={onRequestSubmitEdit}
                onToast={onToast}
                onCtrlClickUrl={onCtrlClickUrl}
              />
            );
          })}
          {askPrompt && onResolveAsk ? (
            <div className="thread-ask">
              <AskDialog
                question={askPrompt.question}
                options={askPrompt.options}
                allowCustom={askPrompt.allowCustom}
                customLabel={askPrompt.customLabel}
                choice={askChoice}
                otherText={askOtherText}
                submitting={askSubmitting}
                titleLabel={t("askNeeded")}
                dialogLabel={t("askDialog")}
                submitLabel={t("askSubmit")}
                otherPlaceholder={t("askOtherPlaceholder")}
                onPick={(key) => {
                  onAskChoice?.(key);
                  void onResolveAsk(key);
                }}
                onOtherChange={(text) => {
                  onAskChoice?.(ASK_CUSTOM_KEY);
                  onAskOtherText?.(text);
                }}
                onOtherFocus={() => onAskChoice?.(ASK_CUSTOM_KEY)}
                onSubmitCustom={() => void onResolveAsk(ASK_CUSTOM_KEY, askOtherText)}
              />
            </div>
          ) : null}
          {busy && !hasStreaming && (
            <div className="typing-row">
              <span className="typing">
                {stopping
                  ? t("stoppingNow")
                  : queuedCount
                    ? t("busyWorkingQueued", String(queuedCount))
                    : t("busyWorking")}
              </span>
              <button type="button" className="stop-btn" onClick={() => void onStopChat()}>
                {t("stop")}
              </button>
            </div>
          )}
          <div ref={bottomRef} />
        </div>
      </div>
    </>
  );
});
