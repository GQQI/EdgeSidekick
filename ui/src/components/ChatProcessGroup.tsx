import {
  memo,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type TouchEvent as ReactTouchEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";
import { ToolChip } from "./ChatBubble";
import { MarkdownView } from "./MarkdownView";
import { sameVisibleSentence } from "../utils/streamRepeats";
import type { ChatMsg, DetailView } from "../types/chat";
import type { MsgKey } from "../i18n";

export type ProcessEntry =
  | { kind: "tool"; msg: ChatMsg }
  | { kind: "assistant"; msg: ChatMsg };

type Props = {
  t: (key: MsgKey, ...args: string[]) => string;
  entries: ProcessEntry[];
  detail: DetailView;
  onSetDetail: (d: DetailView) => void;
};

const MAX_PROCESS_CHARS = 12000;

function firstLine(text: string): string {
  // Only the opening line is shown in the collapsed row; never scan a huge
  // reasoning buffer for it.
  const clean = (text || "").slice(0, 600).replace(/\*\*/g, "").trim();
  if (!clean) return "";
  const line =
    clean
      .split(/\r?\n/)
      .map((part) => part.trim())
      .find(Boolean) || "";
  return line.length > 90 ? `${line.slice(0, 90)}…` : line;
}

/** Full raw text view for very long process entries: own scroll container
 *  with the same follow / pause / resume rules as the process panel. */
function ProcessRawBlock({ text, streaming }: { text: string; streaming: boolean }) {
  const ref = useRef<HTMLPreElement>(null);
  const pinnedRef = useRef(false);
  const programmaticRef = useRef(false);
  const lastWheelUpRef = useRef(0);
  const touchYRef = useRef<number | null>(null);
  const rafRef = useRef<number | null>(null);
  const clearTimerRef = useRef<number | null>(null);

  const scrollToBottom = () => {
    const el = ref.current;
    if (!el) return;
    programmaticRef.current = true;
    el.scrollTop = el.scrollHeight;
    if (clearTimerRef.current != null) {
      window.clearTimeout(clearTimerRef.current);
    }
    clearTimerRef.current = window.setTimeout(() => {
      clearTimerRef.current = null;
      programmaticRef.current = false;
    }, 120);
  };

  const follow = () => {
    if (!pinnedRef.current) return;
    if (rafRef.current != null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      if (pinnedRef.current) scrollToBottom();
    });
  };

  useLayoutEffect(() => {
    if (streaming) {
      pinnedRef.current = true;
      follow();
    }
  }, []);

  useLayoutEffect(() => {
    if (pinnedRef.current) follow();
  }, [text]);

  useEffect(
    () => () => {
      if (rafRef.current != null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      if (clearTimerRef.current != null) {
        window.clearTimeout(clearTimerRef.current);
        clearTimerRef.current = null;
      }
    },
    [],
  );

  const onWheel = (e: ReactWheelEvent<HTMLPreElement>) => {
    e.stopPropagation();
    programmaticRef.current = false;
    if (e.deltaY < 0) {
      pinnedRef.current = false;
      lastWheelUpRef.current = Date.now();
    } else if (e.deltaY > 0) {
      lastWheelUpRef.current = 0;
    }
  };

  const onTouchStart = (e: ReactTouchEvent<HTMLPreElement>) => {
    e.stopPropagation();
    programmaticRef.current = false;
    touchYRef.current = e.touches[0]?.clientY ?? null;
  };

  const onTouchMove = (e: ReactTouchEvent<HTMLPreElement>) => {
    e.stopPropagation();
    const y = e.touches[0]?.clientY;
    const prev = touchYRef.current;
    if (prev != null && y != null && y > prev) {
      pinnedRef.current = false;
      lastWheelUpRef.current = Date.now();
    }
    touchYRef.current = y ?? prev;
  };

  const onPointerDown = (e: ReactPointerEvent<HTMLPreElement>) => {
    e.stopPropagation();
    programmaticRef.current = false;
  };

  const onScroll = () => {
    if (programmaticRef.current) return;
    const el = ref.current;
    if (!el) return;
    const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
    const atBottom = dist <= 28;
    if (!atBottom) {
      pinnedRef.current = false;
      return;
    }
    const recentlyWheeledUp = Date.now() - lastWheelUpRef.current < 160;
    pinnedRef.current = !recentlyWheeledUp;
  };

  return (
    <pre
      ref={ref}
      className="chat-process-raw"
      onWheel={onWheel}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onPointerDown={onPointerDown}
      onScroll={onScroll}
    >
      {text}
    </pre>
  );
}

function sameProcessEntries(a: ProcessEntry[], b: ProcessEntry[]): boolean {
  if (a === b) return true;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i].kind !== b[i].kind || a[i].msg !== b[i].msg) return false;
  }
  return true;
}

function processGroupEqual(prev: Props, next: Props): boolean {
  return (
    prev.t === next.t &&
    prev.detail === next.detail &&
    prev.onSetDetail === next.onSetDetail &&
    sameProcessEntries(prev.entries, next.entries)
  );
}

/** Collapsed-by-default process group: thinking + tool calls fold into one quiet row. */
export const ChatProcessGroup = memo(function ChatProcessGroup({
  t,
  entries,
  detail,
  onSetDetail,
}: Props) {
  const [open, setOpen] = useState(false);
  const [expandedEntries, setExpandedEntries] = useState<Record<string, boolean>>({});
  const entriesRef = useRef<HTMLDivElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(false);
  const wasOpenRef = useRef(false);
  const programmaticRef = useRef(false);
  const lastWheelUpRef = useRef(0);
  const touchYRef = useRef<number | null>(null);
  const followRafRef = useRef<number | null>(null);
  const clearTimerRef = useRef<number | null>(null);

  const scrollEntriesToBottom = () => {
    const el = entriesRef.current;
    if (!el) return;
    programmaticRef.current = true;
    el.scrollTop = el.scrollHeight;
    if (clearTimerRef.current != null) {
      window.clearTimeout(clearTimerRef.current);
    }
    clearTimerRef.current = window.setTimeout(() => {
      clearTimerRef.current = null;
      programmaticRef.current = false;
    }, 120);
  };

  const followEntries = () => {
    if (!pinnedRef.current) return;
    if (followRafRef.current != null) return;
    followRafRef.current = window.requestAnimationFrame(() => {
      followRafRef.current = null;
      if (pinnedRef.current) scrollEntriesToBottom();
    });
  };

  const stats = useMemo(() => {
    let tools = 0;
    let errors = 0;
    let active = false;
    let latestTool: ChatMsg["tool"] | null = null;
    let latestReasoning = "";
    let firstTs = 0;
    let lastTs = 0;
    for (const entry of entries) {
      const m = entry.msg;
      if (m.ts) {
        if (!firstTs || m.ts < firstTs) firstTs = m.ts;
        if (m.ts > lastTs) lastTs = m.ts;
      }
      if (entry.kind === "tool" && m.tool) {
        tools += 1;
        const status = m.tool.status;
        if (status === "error") errors += 1;
        if (status === "running" || status === "streaming" || status === "pending") {
          active = true;
          latestTool = m.tool;
        } else if (!latestTool) {
          latestTool = m.tool;
        }
      } else if (entry.kind === "assistant") {
        if (m.streaming || m.reasoningStreaming) active = true;
        if (m.reasoning) latestReasoning = m.reasoning;
      }
    }
    return { tools, errors, active, latestTool, latestReasoning, firstTs, lastTs };
  }, [entries]);

  useLayoutEffect(() => {
    if (open && !wasOpenRef.current) {
      // Opening a live process group should land on the newest output.
      pinnedRef.current = stats.active;
      if (stats.active) followEntries();
    }
    wasOpenRef.current = open;
  }, [open, stats.active]);

  useLayoutEffect(() => {
    if (open && pinnedRef.current) followEntries();
  }, [open, entries]);

  useEffect(() => {
    if (!open) return;
    const inner = innerRef.current;
    if (!inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => followEntries());
    ro.observe(inner);
    return () => ro.disconnect();
  }, [open]);

  useEffect(
    () => () => {
      if (followRafRef.current != null) {
        window.cancelAnimationFrame(followRafRef.current);
        followRafRef.current = null;
      }
      if (clearTimerRef.current != null) {
        window.clearTimeout(clearTimerRef.current);
        clearTimerRef.current = null;
      }
    },
    [],
  );

  const onEntriesWheel = (e: ReactWheelEvent<HTMLDivElement>) => {
    programmaticRef.current = false;
    if (e.deltaY < 0) {
      pinnedRef.current = false;
      lastWheelUpRef.current = Date.now();
    } else if (e.deltaY > 0) {
      lastWheelUpRef.current = 0;
    }
  };

  const onEntriesTouchStart = (e: ReactTouchEvent<HTMLDivElement>) => {
    programmaticRef.current = false;
    touchYRef.current = e.touches[0]?.clientY ?? null;
  };

  const onEntriesTouchMove = (e: ReactTouchEvent<HTMLDivElement>) => {
    const y = e.touches[0]?.clientY;
    const prev = touchYRef.current;
    if (prev != null && y != null && y > prev) {
      // Finger dragged down = content scrolled upward: stop following.
      pinnedRef.current = false;
      lastWheelUpRef.current = Date.now();
    }
    touchYRef.current = y ?? prev;
  };

  const onEntriesPointerDown = (_e: ReactPointerEvent<HTMLDivElement>) => {
    programmaticRef.current = false;
  };

  const onEntriesScroll = () => {
    if (programmaticRef.current) return;
    const el = entriesRef.current;
    if (!el) return;
    const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
    const atBottom = dist <= 28;
    if (!atBottom) {
      pinnedRef.current = false;
      return;
    }
    const recentlyWheeledUp = Date.now() - lastWheelUpRef.current < 160;
    pinnedRef.current = !recentlyWheeledUp;
  };

  const hasVisible = entries.some(
    (entry) =>
      entry.kind === "tool" ||
      Boolean(entry.msg.reasoning && entry.msg.reasoning.trim()) ||
      Boolean(entry.msg.content && entry.msg.content.trim()),
  );
  if (!hasVisible) return null;

  const title =
    stats.tools > 0 ? t("processTitle") : t("processThinkingTitle");
  const parts: string[] = [title];
  if (stats.tools > 0) parts.push(t("processCalls", String(stats.tools)));
  if (stats.errors > 0) parts.push(t("processFailed", String(stats.errors)));
  const durationSec =
    stats.firstTs && stats.lastTs && stats.lastTs > stats.firstTs
      ? Math.round((stats.lastTs - stats.firstTs) / 1000)
      : 0;
  if (!stats.active && durationSec >= 1) parts.push(`${durationSec}s`);

  let preview = "";
  if (!open && stats.active) {
    if (stats.latestTool) {
      const label = stats.latestTool.summary || stats.latestTool.name || "tool";
      preview =
        stats.latestTool.status === "pending"
          ? t("processWaitingTool", label)
          : t("processRunningTool", label);
    } else if (stats.latestReasoning) {
      preview = firstLine(stats.latestReasoning);
    } else {
      preview = t("processThinkingNow");
    }
  }

  return (
    <section
      className={`chat-process-group${stats.active ? " is-live" : ""}${open ? " is-open" : ""}`}
      data-turn-process
    >
      <button
        type="button"
        className="chat-process-toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {stats.active ? (
          <span className="chat-process-spinner" aria-hidden />
        ) : (
          <span className="chat-process-dot" aria-hidden />
        )}
        <span className="chat-process-title">{parts.join(" · ")}</span>
        {preview ? (
          <span className="chat-process-preview">{preview}</span>
        ) : null}
        <span
          className={`chat-process-chevron${open ? " is-open" : ""}`}
          aria-hidden
        >
          ▾
        </span>
      </button>
      {open ? (
        <div
          className="chat-process-entries"
          ref={entriesRef}
          onWheel={onEntriesWheel}
          onTouchStart={onEntriesTouchStart}
          onTouchMove={onEntriesTouchMove}
          onPointerDown={onEntriesPointerDown}
          onScroll={onEntriesScroll}
        >
          <div className="chat-process-entries-inner" ref={innerRef}>
          {entries.map((entry) => {
            const m = entry.msg;
            if (entry.kind === "tool" && m.tool) {
              const activeTool =
                detail?.type === "tool" && detail.tool.callId === m.tool.callId;
              return (
                <div className="chat-process-entry is-tool" key={`tool-${m.id}`}>
                  <ToolChip
                    message={m}
                    active={activeTool}
                    t={t}
                    onSetDetail={onSetDetail}
                  />
                </div>
              );
            }
            const reasoning = (m.reasoning || "").trim();
            const content = (m.content || "").trim();
            const showReasoning =
              Boolean(reasoning) &&
              (Boolean(m.reasoningStreaming) ||
                !sameVisibleSentence(reasoning, content));
            if (!showReasoning && !content) return null;
            const entryKey = `assistant-${m.id}`;
            const expanded = Boolean(expandedEntries[entryKey]);
            const renderBody = (raw: string, streaming: boolean) => {
              if (raw.length <= MAX_PROCESS_CHARS) {
                return <MarkdownView content={raw} streaming={streaming} />;
              }
              if (expanded) {
                return (
                  <>
                    <ProcessRawBlock text={raw} streaming={streaming} />
                    <button
                      type="button"
                      className="chat-process-more"
                      onClick={() =>
                        setExpandedEntries((prev) => ({ ...prev, [entryKey]: false }))
                      }
                    >
                      收起完整内容
                    </button>
                  </>
                );
              }
              // Keep the rendered prefix stable while streaming so the markdown
              // parser is not asked to re-parse hundreds of KB on every token.
              const preview = `${raw.slice(0, MAX_PROCESS_CHARS)}\n\n…`;
              return (
                <>
                  <MarkdownView content={preview} streaming={streaming} />
                  <button
                    type="button"
                    className="chat-process-more"
                    onClick={() =>
                      setExpandedEntries((prev) => ({ ...prev, [entryKey]: true }))
                    }
                  >
                    展开完整内容（共 {raw.length.toLocaleString()} 字符）
                  </button>
                </>
              );
            };
            return (
              <div
                className="chat-process-entry is-assistant"
                key={entryKey}
              >
                {showReasoning ? (
                  <div className="chat-process-thought">
                    <span className="chat-process-thought-label">
                      {t("thinkingProcess")}
                    </span>
                    {renderBody(reasoning || "…", Boolean(m.reasoningStreaming))}
                  </div>
                ) : null}
                {content ? (
                  <div className="chat-process-narration">
                    {renderBody(content, Boolean(m.streaming))}
                  </div>
                ) : null}
              </div>
            );
          })}
          </div>
        </div>
      ) : null}
    </section>
  );
}, processGroupEqual);
