import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { ChatMsg } from "../types/chat";
import { isSkillInjectMessage, stripToolCallMarkup } from "../utils/chatHelpers";
import { usePrefs } from "../prefs";
import { railFrame } from "./questionRailLayout";

type Turn = {
  id: string;
  prompt: string;
  detail: string;
  summary: string;
  skill: boolean;
};

const TIP_W = 280;

function clean(raw: string): string {
  return stripToolCallMarkup(raw || "")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)]\([^)]*\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/[*_~>|]+/g, " ")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function clip(text: string, max: number): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max).trimEnd()}…`;
}

// Cleaned text is cached per message object: during streaming every flush
// re-runs buildTurns, but only the streaming bubble actually changed.
const _cleanCache = new WeakMap<ChatMsg, { content: string; text: string }>();
function cleanMessage(m: ChatMsg): string {
  const content = m.content || "";
  const hit = _cleanCache.get(m);
  if (hit && hit.content === content) return hit.text;
  const text = clean(content);
  _cleanCache.set(m, { content, text });
  return text;
}

function buildTurns(messages: ChatMsg[]): Turn[] {
  const rows: Turn[] = [];
  let cur: Turn | null = null;

  for (const m of messages) {
    if (m.role === "user") {
      const skill = isSkillInjectMessage(m.content);
      const names = (m.attachments || [])
        .map((item) => item.name)
        .filter(Boolean)
        .join("、");
      const detail = skill ? "" : clip(cleanMessage(m), 2000);
      const prompt = skill ? "" : detail.replace(/\s+/g, " ").trim() || names;
      if (!skill && !prompt) {
        cur = null;
        continue;
      }
      cur = { id: m.id, prompt, detail: detail || prompt, summary: "", skill };
      rows.push(cur);
      continue;
    }
    if (!cur) continue;
    if (m.role === "assistant" || m.role === "system") {
      const text = clip(cleanMessage(m).replace(/\s+/g, " ").trim(), 360);
      if (text) cur.summary = text;
    } else if (m.role === "subagent" && m.subagent && !cur.summary) {
      const text = clip(clean(m.subagent.summary || m.subagent.goal || m.content), 360);
      if (text) cur.summary = text.replace(/\s+/g, " ").trim();
    }
  }
  return rows;
}

function indexAnchors(root: HTMLElement): Map<string, HTMLElement> {
  const map = new Map<string, HTMLElement>();
  root.querySelectorAll<HTMLElement>("[data-msg-id]").forEach((el) => {
    const value = el.getAttribute("data-msg-id");
    if (value && !map.has(value)) map.set(value, el);
  });
  return map;
}

function resolveAnchor(map: Map<string, HTMLElement>, id: string): HTMLElement | null {
  const exact = map.get(id);
  if (exact) return exact;
  for (const [key, el] of map) {
    if (key.startsWith(`${id}#`)) return el;
  }
  return null;
}

function placeTip(anchorLeft: number, itemTop: number): { top: number; left: number } {
  let left = anchorLeft - 56 - TIP_W;
  if (left < 8) left = 8;
  let top = itemTop - 8;
  const limit = window.innerHeight - 24;
  if (top > limit - 160) top = Math.max(12, limit - 220);
  if (top < 12) top = 12;
  return { top, left };
}

function paintRoll(panel: HTMLElement, hoverAt: number, focusAt: number, spin: number) {
  const items = panel.querySelectorAll<HTMLElement>(".qrail-item");
  const mid = panel.scrollTop + panel.clientHeight / 2;
  const half = Math.max(1, panel.clientHeight / 2);
  const emphasis = hoverAt >= 0 ? hoverAt : focusAt;
  items.forEach((item, index) => {
    const itemMid = item.offsetTop + item.offsetHeight / 2;
    const signed = (itemMid - mid) / half;
    const dist = Math.min(1, Math.abs(signed));
    const face = Math.cos((dist * Math.PI) / 2);
    let scale = 0.62 + face * 1.05;
    let weight = 0.7 + face * 0.85;
    let opacity = 0.22 + face * 0.78;
    const near = emphasis >= 0 ? Math.abs(index - emphasis) : 99;
    if (near === 0) {
      scale = 2.55;
      weight = 2.2;
      opacity = 1;
    } else if (near === 1) {
      scale = Math.max(scale, 1.7);
      weight = Math.max(weight, 1.5);
      opacity = Math.max(opacity, 0.86);
    } else if (emphasis >= 0) {
      // Dim distant lines while the pointer is on one line, so the hovered
      // line reads immediately instead of blending into the grid.
      scale *= 0.88;
      weight *= 0.9;
      opacity *= 0.55;
    }
    const tilt = Math.max(-68, Math.min(68, signed * 62 + spin));
    item.style.setProperty("--qrail-scale", scale.toFixed(3));
    item.style.setProperty("--qrail-weight", weight.toFixed(3));
    item.style.setProperty("--qrail-op", opacity.toFixed(3));
    item.style.setProperty("--qrail-tilt", `${tilt.toFixed(2)}deg`);
  });
}

export function QuestionRail({
  messages,
  threadRef,
}: {
  messages: ChatMsg[];
  threadRef: RefObject<HTMLDivElement | null>;
}) {
  const { t } = usePrefs();
  const turns = useMemo(() => buildTurns(messages), [messages]);
  const turnIds = useMemo(() => turns.map((turn) => turn.id).join("\u0000"), [turns]);
  const [activeId, setActiveId] = useState("");
  const [tip, setTip] = useState<{ turn: Turn; top: number; left: number } | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const hovering = useRef(false);
  const hoverIndex = useRef(-1);
  const focusIndex = useRef(-1);
  const syncing = useRef(false);
  const closeTimer = useRef(0);
  const spinRef = useRef(0);
  const scrollMark = useRef({ top: 0, time: 0 });
  const decayRef = useRef(0);
  const idleRef = useRef(0);
  const [frame, setFrame] = useState<{ top: number; right: number; height: number } | null>(null);

  useEffect(
    () => () => {
      window.clearTimeout(closeTimer.current);
      window.clearTimeout(idleRef.current);
      window.cancelAnimationFrame(decayRef.current);
    },
    [],
  );

  useEffect(() => {
    setTip((prev) => {
      if (!prev) return prev;
      const next = turns.find((turn) => turn.id === prev.turn.id);
      return next ? { ...prev, turn: next } : null;
    });
  }, [turns]);

  useEffect(() => {
    const root = threadRef.current;
    if (!root || !turns.length) return;
    let frame = 0;
    const update = () => {
      frame = 0;
      const map = indexAnchors(root);
      const line = root.getBoundingClientRect().top + 28;
      let current = turns[0]?.id ?? "";
      for (const turn of turns) {
        const el = resolveAnchor(map, turn.id);
        if (!el) continue;
        if (el.getBoundingClientRect().top <= line) current = turn.id;
      }
      setActiveId((prev) => (prev === current ? prev : current));
    };
    const onScroll = () => {
      if (frame) return;
      frame = window.requestAnimationFrame(update);
    };
    update();
    root.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      root.removeEventListener("scroll", onScroll);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [threadRef, turnIds]);

  const draw = () => {
    const panel = panelRef.current;
    if (panel) paintRoll(panel, hoverIndex.current, focusIndex.current, spinRef.current);
  };

  useLayoutEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    const index = turns.findIndex((turn) => turn.id === activeId);
    focusIndex.current = index;
    const item = index >= 0 ? panel.querySelectorAll<HTMLElement>(".qrail-item")[index] : null;
    if (item && !hovering.current) {
      const max = Math.max(0, panel.scrollHeight - panel.clientHeight);
      const next = Math.max(0, Math.min(item.offsetTop - panel.clientHeight / 2 + item.offsetHeight / 2, max));
      const prev = panel.scrollTop;
      if (Math.abs(next - prev) > 1) {
        const now = performance.now();
        const dt = Math.max(16, now - scrollMark.current.time);
        syncing.current = true;
        panel.scrollTop = next;
        syncing.current = false;
        spinRef.current = Math.max(-26, Math.min(26, ((next - prev) / dt) * 42));
        scrollMark.current = { top: panel.scrollTop, time: now };
        window.clearTimeout(idleRef.current);
        idleRef.current = window.setTimeout(settle, 90);
      }
    }
    draw();
  }, [activeId, turns.length]);

  const settle = () => {
    window.cancelAnimationFrame(decayRef.current);
    const step = () => {
      spinRef.current *= 0.84;
      if (Math.abs(spinRef.current) < 0.4) {
        spinRef.current = 0;
        draw();
        return;
      }
      draw();
      decayRef.current = window.requestAnimationFrame(step);
    };
    decayRef.current = window.requestAnimationFrame(step);
  };

  useLayoutEffect(() => {
    const root = threadRef.current;
    if (!root) return;
    const place = () => {
      const next = railFrame(root.getBoundingClientRect(), window.innerWidth);
      setFrame((prev) =>
        prev && prev.top === next.top && prev.right === next.right && prev.height === next.height ? prev : next,
      );
    };
    place();
    const observer = new ResizeObserver(place);
    observer.observe(root);
    if (root.parentElement) observer.observe(root.parentElement);
    window.addEventListener("resize", place);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", place);
    };
  }, [threadRef, turns.length]);

  const onPanelScroll = () => {
    const panel = panelRef.current;
    if (!panel) return;
    const now = performance.now();
    const top = panel.scrollTop;
    const mark = scrollMark.current;
    const dt = Math.max(16, now - mark.time);
    scrollMark.current = { top, time: now };
    if (syncing.current) return;
    const velocity = (top - mark.top) / dt;
    spinRef.current = Math.max(-26, Math.min(26, velocity * 42));
    draw();
    window.clearTimeout(idleRef.current);
    idleRef.current = window.setTimeout(settle, 90);
  };

  if (!turns.length) return null;

  const cancelClose = () => window.clearTimeout(closeTimer.current);
  const armClose = () => {
    cancelClose();
    closeTimer.current = window.setTimeout(() => {
      hovering.current = false;
      setTip(null);
    }, 140);
  };

  const showTip = (turn: Turn, el: HTMLElement, index: number) => {
    cancelClose();
    hovering.current = true;
    hoverIndex.current = index;
    draw();
    const item = el.getBoundingClientRect();
    setTip({ turn, ...placeTip(item.left, item.top) });
  };

  const clearHover = () => {
    hoverIndex.current = -1;
    draw();
  };

  const jump = (turn: Turn) => {
    const root = threadRef.current;
    if (!root) return;
    const el = resolveAnchor(indexAnchors(root), turn.id);
    if (!el) return;
    const rootRect = root.getBoundingClientRect();
    const elRect = el.getBoundingClientRect();
    const top = root.scrollTop + (elRect.top - rootRect.top) - 10;
    root.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
    setActiveId(turn.id);
    el.classList.remove("turn-land");
    void el.offsetWidth;
    el.classList.add("turn-land");
    window.setTimeout(() => el.classList.remove("turn-land"), 900);
  };

  const labelOf = (turn: Turn) => (turn.skill ? t("skillInjected") : turn.prompt);

  return (
    <>
      {frame
        ? createPortal(
      <div className="qrail-float" style={{ top: frame.top, right: frame.right, height: frame.height }}>
      <div
        className="qrail-wrap"
        onMouseEnter={() => {
          cancelClose();
          hovering.current = true;
        }}
        onMouseLeave={() => {
          clearHover();
          armClose();
        }}
      >
        <div
          className="qrail-panel"
          ref={panelRef}
          role="navigation"
          aria-label={t("turnGridTitle")}
          onScroll={onPanelScroll}
        >
          {turns.map((turn, index) => {
            const label = labelOf(turn);
            const active = turn.id === activeId;
            return (
              <button
                key={turn.id}
                type="button"
                tabIndex={-1}
                className={`qrail-item${active ? " active" : ""}`}
                data-turn-id={turn.id}
                aria-current={active ? "true" : undefined}
                aria-label={label}
                onMouseEnter={(event) => showTip(turn, event.currentTarget, index)}
                onFocus={(event) => showTip(turn, event.currentTarget, index)}
                onClick={() => jump(turn)}
              >
                <span className="qrail-tick" aria-hidden />
              </button>
            );
          })}
        </div>
      </div>
      </div>,
      document.body,
      )
        : null}
      {tip
        ? createPortal(
            <div
              className="qrail-tip"
              style={{ top: tip.top, left: tip.left }}
              role="tooltip"
              onMouseEnter={cancelClose}
              onMouseLeave={armClose}
            >
              <p>{tip.turn.skill ? t("skillInjected") : tip.turn.detail || tip.turn.prompt}</p>
              {tip.turn.summary ? <p className="qrail-tip-sum">{tip.turn.summary}</p> : null}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
