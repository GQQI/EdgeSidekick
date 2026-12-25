import { memo, useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import { fetchPlugin, fetchPlugins, PLUGIN_CHROME_BARE, type InstalledPlugin } from "../api";
import type { MsgKey } from "../i18n";
import { usePrefs } from "../prefs";
import { PluginFrame } from "./PluginFrame";
import {
  type DockFrame,
  type FloatBox,
  type FloatPlace,
  type FloatShape,
  type PluginDisplayMode,
  BARE_H,
  BARE_W,
  DOCK_CHAT_MIN,
  DOCK_GUTTER,
  DOCK_MIN_W,
  DRAG_HOLD_MS,
  DRAG_SLOP,
  EDGE,
  FLOAT_H,
  clampOrigin,
  defaultBox,
  dockColumn,
  isFloatShape,
  isPluginDisplayMode,
  MIN_H,
  MIN_W,
  nextShape,
  panelSize,
  PLUGIN_DISPLAY_MODES,
  shapePreset,
  snapBox,
  snapLength,
} from "./pluginFloat";

export const PLUGINS_CHANGED = "sidekick-plugins-changed";

export function notifyPluginsChanged() {
  window.dispatchEvent(new Event(PLUGINS_CHANGED));
}

export function useInstalledPlugins() {
  const [plugins, setPlugins] = useState<InstalledPlugin[]>([]);
  const load = useCallback(() => {
    void fetchPlugins()
      .then((next) => {
        setPlugins((prev) => (samePluginList(prev, next) ? prev : next));
      })
      .catch(() => {
        /* Keep the plus button. A failed refresh must not blank it. */
      });
  }, []);
  useEffect(() => {
    load();
    window.addEventListener(PLUGINS_CHANGED, load);
    return () => window.removeEventListener(PLUGINS_CHANGED, load);
  }, [load]);
  return plugins;
}

function samePluginList(prev: InstalledPlugin[], next: InstalledPlugin[]): boolean {
  if (prev.length !== next.length) return false;
  return prev.every((item, index) => {
    const other = next[index];
    const slots = item.ui?.slots.join(",") ?? "";
    const otherSlots = other.ui?.slots.join(",") ?? "";
    return (
      item.id === other.id &&
      item.enabled === other.enabled &&
      item.version === other.version &&
      item.icon === other.icon &&
      item.description === other.description &&
      item.ui?.chrome === other.ui?.chrome &&
      slots === otherSlots
    );
  });
}

const FLOAT_KEY = "sidekick.pluginFloat.v3";
const FLOAT_KEY_PREV = "sidekick.pluginFloat.v2";
/** Which panels were open, so a reload restores the same working set. */
const OPEN_KEY = "sidekick.pluginFloat.open.v1";
/** A panel moved / resized / re-moded — the overlay re-reads the saved boxes. */
export const PLUGIN_BOX_CHANGED = "sidekick-plugin-box";
/** The user's per-plugin display choice changed (page / dock / float). */
export const PLUGIN_DISPLAY_CHANGED = "sidekick-plugin-display";
/** Routed by the overlay when a plugin is set to full-page display. */
export const PLUGIN_PAGE_OPEN = "sidekick-plugin-page-open";
export const PLUGIN_PAGE_CLOSE = "sidekick-plugin-page-close";

function viewport(): { vw: number; vh: number } {
  return { vw: window.innerWidth, vh: window.innerHeight };
}

type DragPreview = { x: number; y: number; place: FloatPlace; w?: number; h?: number };

/** Right edge of the sidebar, in viewport pixels, plus the workbench gap. */
function measureDockFrame(): DockFrame {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const fallback: DockFrame = {
    sidebarRight: EDGE,
    top: EDGE,
    bottom: Math.max(EDGE + MIN_H, vh - EDGE),
    vw,
    vh,
  };
  const workbench = document.querySelector(".workbench");
  if (!workbench) return fallback;
  const anchor =
    workbench.querySelector(":scope > .sidebar-resizer") ||
    workbench.querySelector(":scope > .activity-rail");
  const wb = workbench.getBoundingClientRect();
  if (!anchor) {
    return { ...fallback, top: Math.round(wb.top), bottom: Math.round(wb.bottom) };
  }
  const rect = anchor.getBoundingClientRect();
  const marginRight = parseFloat(window.getComputedStyle(anchor).marginRight) || 0;
  const gap = parseFloat(window.getComputedStyle(workbench).columnGap || window.getComputedStyle(workbench).gap) || 0;
  return {
    sidebarRight: Math.round(rect.right + marginRight + gap),
    top: Math.round(wb.top),
    bottom: Math.round(wb.bottom),
    vw,
    vh,
  };
}

/** While the pointer is down the window tracks it exactly — no snapping. */
function followAt(origin: FloatBox, dx: number, dy: number): DragPreview {
  const frame = measureDockFrame();
  const size = panelSize("free", frame.vw, frame.vh, { w: origin.w, h: origin.h });
  const clamped = clampOrigin(origin.x + dx, origin.y + dy, size.w, size.h, frame.vw, frame.vh);
  return { x: clamped.x, y: clamped.y, place: "free", w: size.w, h: size.h };
}

const EDGES = ["left", "right", "bottom"] as const;

/** Nearest page edge — a docked panel is always embedded in the page. */
function nearestEdge(x: number, y: number, w: number, h: number, frame: DockFrame): FloatPlace {
  const gaps: Record<(typeof EDGES)[number], number> = {
    left: x - frame.sidebarRight,
    right: frame.vw - (x + w),
    bottom: frame.vh - (y + h),
  };
  let best: (typeof EDGES)[number] = "right";
  for (const edge of EDGES) if (gaps[edge] < gaps[best]) best = edge;
  return best;
}

/** Release point → final geometry. A float window stays exactly where it was dropped. */
function settleAt(box: FloatBox, mode: PluginDisplayMode): FloatBox {
  const frame = measureDockFrame();
  const size = panelSize("free", frame.vw, frame.vh, { w: box.w, h: box.h });
  if (mode !== "dock") {
    const free = clampOrigin(box.x, box.y, size.w, size.h, frame.vw, frame.vh);
    return withShape({ x: free.x, y: free.y, place: "free", w: size.w, h: size.h }, box.shape);
  }
  const place = nearestEdge(box.x, box.y, size.w, size.h, frame);
  return withShape(snapBox(box.x, box.y, place, frame.vw, frame.vh, size, frame), box.shape);
}

/** The slot the panel would occupy if released now; null for a float window. */
function dockTarget(preview: DragPreview, mode: PluginDisplayMode): FloatBox | null {
  if (mode !== "dock") return null;
  const frame = measureDockFrame();
  const size = panelSize("free", frame.vw, frame.vh, { w: preview.w, h: preview.h });
  const place = nearestEdge(preview.x, preview.y, size.w, size.h, frame);
  return snapBox(preview.x, preview.y, place, frame.vw, frame.vh, size, frame);
}

function sameBox(a: FloatBox, b: FloatBox): boolean {
  return a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h && a.place === b.place && a.shape === b.shape;
}

function readBoxes(): Record<string, FloatBox> {
  try {
    const current = localStorage.getItem(FLOAT_KEY);
    const legacy = current == null;
    const raw = JSON.parse(current || localStorage.getItem(FLOAT_KEY_PREV) || "{}") as unknown;
    if (!raw || typeof raw !== "object") return {};
    const out: Record<string, FloatBox> = {};
    for (const [id, value] of Object.entries(raw as Record<string, unknown>)) {
      if (!value || typeof value !== "object") continue;
      const row = value as { x?: unknown; y?: unknown; place?: unknown; w?: unknown; h?: unknown; shape?: unknown; mode?: unknown };
      const place = row.place;
      if (place !== "free" && place !== "left" && place !== "right" && place !== "bottom") continue;
      if (typeof row.x !== "number" || typeof row.y !== "number") continue;
      const box: FloatBox = { x: row.x, y: row.y, place };
      if (typeof row.w === "number" && typeof row.h === "number") {
        box.w = row.w;
        box.h = row.h;
      }
      // Older builds stretched every left dock to the full column and saved that
      // height. Bring those back to a normal window once; a later resize is kept.
      if (legacy && box.place === "left" && (box.h ?? 0) >= 640) box.h = FLOAT_H;
      if (isFloatShape(row.shape)) box.shape = row.shape;
      if (isPluginDisplayMode(row.mode)) box.mode = row.mode;
      out[id] = box;
    }
    if (legacy && Object.keys(out).length) localStorage.setItem(FLOAT_KEY, JSON.stringify(out));
    return out;
  } catch {
    return {};
  }
}

function writeBox(id: string, box: FloatBox) {
  try {
    const all = readBoxes();
    // Geometry writers (drag / resize / shape) must not drop the saved mode.
    const mode = all[id]?.mode;
    all[id] = mode ? { ...box, mode } : box;
    localStorage.setItem(FLOAT_KEY, JSON.stringify(all));
  } catch {
    /* ignore quota / private mode */
  }
  window.dispatchEvent(new CustomEvent(PLUGIN_BOX_CHANGED));
}

function readOpenIds(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(OPEN_KEY) || "[]") as unknown;
    return Array.isArray(raw) ? raw.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

/** Stored choice, or the manifest default: overlay → float, otherwise page. */
export function pluginDisplayMode(plugin: InstalledPlugin): PluginDisplayMode {
  const saved = readBoxes()[plugin.id]?.mode;
  if (saved) return saved;
  return plugin.ui?.slots.includes("overlay") ? "float" : "page";
}

export function setPluginDisplayMode(id: string, mode: PluginDisplayMode) {
  const all = readBoxes();
  all[id] = { ...(all[id] ?? defaultBox("right", window.innerWidth, window.innerHeight)), mode };
  try {
    localStorage.setItem(FLOAT_KEY, JSON.stringify(all));
  } catch {
    /* ignore quota / private mode */
  }
  window.dispatchEvent(new CustomEvent(PLUGIN_DISPLAY_CHANGED, { detail: { id, mode } }));
}

const SHAPE_KEY: Record<FloatShape, MsgKey> = {
  card: "pluginShapeCard",
  mini: "pluginShapeMini",
  round: "pluginShapeRound",
  pill: "pluginShapePill",
  blob: "pluginShapeBlob",
};

/** Label key per display mode — shared by the rail and the plugin settings page. */
export const DISPLAY_MODE_KEY: Record<PluginDisplayMode, MsgKey> = {
  page: "pluginDisplayPage",
  dock: "pluginDisplayDock",
  float: "pluginDisplayFloat",
};

function withShape(box: FloatBox, shape?: FloatShape): FloatBox {
  return shape ? { ...box, shape } : box;
}

/** Menu size used to keep a right-click menu inside the viewport. */
const MODE_MENU_W = 176;
const MODE_MENU_H = 136;

/**
 * Right-click menu for choosing how a plugin window is shown. Returns the
 * handler plus the element to render; the menu itself is portaled to the body.
 */
export function usePluginModeMenu() {
  const { t } = usePrefs();
  const [target, setTarget] = useState<{ plugin: InstalledPlugin; x: number; y: number } | null>(null);
  const openAt = useCallback((plugin: InstalledPlugin, x: number, y: number) => {
    setTarget({
      plugin,
      x: Math.max(0, Math.min(x, window.innerWidth - MODE_MENU_W)),
      y: Math.max(0, Math.min(y, window.innerHeight - MODE_MENU_H)),
    });
  }, []);
  const openMenu = (plugin: InstalledPlugin) => (event: ReactMouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    openAt(plugin, event.clientX, event.clientY);
  };
  const menu = target
    ? createPortal(
        <>
          <div className="plugin-mode-menu-backdrop" onPointerDown={() => setTarget(null)} />
          <div className="plugin-mode-menu" role="menu" style={{ left: target.x, top: target.y }}>
            <span className="plugin-mode-menu-title">{t("pluginDisplayMode")}</span>
            {PLUGIN_DISPLAY_MODES.map((mode) => (
              <button
                key={mode}
                type="button"
                role="menuitem"
                className={pluginDisplayMode(target.plugin) === mode ? "active" : ""}
                onClick={() => {
                  setPluginDisplayMode(target.plugin.id, mode);
                  setTarget(null);
                }}
              >
                {t(DISPLAY_MODE_KEY[mode])}
              </button>
            ))}
          </div>
        </>,
        document.body,
      )
    : null;
  return { openMenu, openAt, menu };
}

function initialFloat(plugin: InstalledPlugin, edge: "left" | "right"): FloatBox {
  const saved = readBoxes()[plugin.id];
  if (saved) return saved;
  const box = defaultBox(edge, window.innerWidth, window.innerHeight);
  if (plugin.ui?.chrome === PLUGIN_CHROME_BARE) return { ...box, w: BARE_W, h: BARE_H };
  return box;
}

function PluginFloat({
  plugin,
  open,
  z,
  sessionId,
  mode,
  onOpen,
  onClose,
  onFocus,
}: {
  plugin: InstalledPlugin;
  open: boolean;
  z: number;
  sessionId?: string | null;
  /** dock = embedded in the page; float = above every element. */
  mode: PluginDisplayMode;
  onOpen: () => void;
  onClose: () => void;
  onFocus: () => void;
}) {
  const edge = plugin.ui?.edge === "left" ? "left" : "right";
  const bare = plugin.ui?.chrome === PLUGIN_CHROME_BARE;
  const { t } = usePrefs();
  const [box, setBox] = useState<FloatBox>(() => initialFloat(plugin, edge));
  const [drag, setDrag] = useState<DragPreview | null>(null);
  const [holding, setHolding] = useState(false);
  const [resizing, setResizing] = useState(false);
  /** Where the panel would dock if released now — drawn while dragging. */
  const [dockHint, setDockHint] = useState<FloatBox | null>(null);
  const boxRef = useRef(box);
  const resizingRef = useRef(false);
  boxRef.current = box;
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const { openMenu, openAt, menu } = usePluginModeMenu();
  const label = plugin.ui?.label || plugin.name;

  useEffect(() => {
    const onContext = (event: Event) => {
      const detail = (event as CustomEvent<{ id?: string; x?: number; y?: number }>).detail;
      if (!detail || detail.id !== plugin.id) return;
      openAt(plugin, detail.x ?? 0, detail.y ?? 0);
    };
    window.addEventListener("sidekick-plugin-contextmenu", onContext);
    return () => window.removeEventListener("sidekick-plugin-contextmenu", onContext);
  }, [plugin, openAt]);

  useEffect(() => {
    const followLayout = () => {
      if (resizingRef.current) return;
      const frame = measureDockFrame();
      setBox((current) => {
        const size = panelSize(current.place, frame.vw, frame.vh, current);
        const next =
          current.place === "free"
            ? {
                ...current,
                ...clampOrigin(current.x, current.y, size.w, size.h, frame.vw, frame.vh),
                w: size.w,
                h: size.h,
              }
            : withShape(snapBox(current.x, current.y, current.place, frame.vw, frame.vh, size, frame), current.shape);
        return sameBox(current, next) ? current : next;
      });
    };
    followLayout();
    window.addEventListener("resize", followLayout);
    const workbench = document.querySelector(".workbench");
    let obs: ResizeObserver | null = null;
    let mo: MutationObserver | null = null;
    if (workbench && typeof ResizeObserver !== "undefined") {
      obs = new ResizeObserver(() => followLayout());
      const watch = () => {
        obs?.disconnect();
        obs?.observe(workbench);
        workbench.querySelectorAll(":scope > .activity-rail, :scope > .side-panel-wrap, :scope > .sidebar-resizer").forEach((el) => {
          obs?.observe(el);
        });
      };
      watch();
      mo = new MutationObserver(watch);
      mo.observe(workbench, { childList: true });
    }
    return () => {
      window.removeEventListener("resize", followLayout);
      obs?.disconnect();
      mo?.disconnect();
      document.body.classList.remove("plugin-dock-resizing");
    };
  }, []);

  useEffect(() => {
    if (!bare) return;
    let session: { x: number; y: number; origin: FloatBox; moved: boolean; next: DragPreview } | null = null;
    let armed = false;
    let hold = 0;
    let startedAt = 0;
    let frame = 0;
    let latest: DragPreview | null = null;
    const clearHold = () => {
      if (hold) {
        window.clearTimeout(hold);
        hold = 0;
      }
      setHolding(false);
    };
    const moveTo = (dx: number, dy: number) => {
      if (!session) return;
      const preview = followAt(session.origin, dx, dy);
      session.next = preview;
      latest = preview;
      if (!frame) {
        frame = requestAnimationFrame(() => {
          frame = 0;
          if (!session || !latest) return;
          setDrag(latest);
          setDockHint(dockTarget(latest, modeRef.current));
        });
      }
    };
    const endGesture = () => {
      const done = session;
      session = null;
      armed = false;
      latest = null;
      clearHold();
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      document.body.classList.remove("plugin-float-dragging");
      setDrag(null);
      setDockHint(null);
      window.dispatchEvent(new CustomEvent("sidekick-plugin-drag-end", { detail: { id: plugin.id } }));
      if (!done?.moved) return;
      const settled = settleAt(done.next, modeRef.current);
      boxRef.current = settled;
      setBox(settled);
      writeBox(plugin.id, settled);
    };
    const onDrag = (event: Event) => {
      const detail = (event as CustomEvent<{ id?: string; phase?: string; x?: number; y?: number }>).detail;
      if (!detail || detail.id !== plugin.id) return;
      const px = detail.x ?? 0;
      const py = detail.y ?? 0;
      if (detail.phase === "start") {
        clearHold();
        armed = false;
        startedAt = performance.now();
        const origin = boxRef.current;
        session = {
          x: px,
          y: py,
          origin,
          moved: false,
          next: { x: origin.x, y: origin.y, place: origin.place, w: origin.w, h: origin.h },
        };
        // A click or a normal drag inside the page must not move the window:
        // the pointer has to stay down for DRAG_HOLD_MS first.
        // The press point stays the anchor, so once armed the panel tracks the
        // cursor 1:1 and the grabbed spot never slides away from the pointer.
        hold = window.setTimeout(() => {
          hold = 0;
          if (!session) return;
          armed = true;
          setHolding(true);
        }, DRAG_HOLD_MS);
        return;
      }
      if (!session) return;
      if (detail.phase === "end") {
        // The iframe sends its own final frame before this marker. Use the
        // real release point so a throttled bridge never drops the last pixels.
        const dx = px - session.x;
        const dy = py - session.y;
        if (!session.moved && armed && Math.hypot(dx, dy) >= DRAG_SLOP) {
          session.moved = true;
          moveTo(dx, dy);
        }
        endGesture();
        return;
      }
      if (detail.phase !== "move") return;
      if (!armed) {
        // Belt and braces: the hold is also measured from the events, so a
        // lost timer cannot leave the window stuck in place.
        if (performance.now() - startedAt < DRAG_HOLD_MS) return;
        armed = true;
        setHolding(true);
      }
      const dx = px - session.x;
      const dy = py - session.y;
      if (!session.moved && Math.hypot(dx, dy) < DRAG_SLOP) return;
      if (!session.moved) {
        session.moved = true;
        document.body.classList.add("plugin-float-dragging");
      }
      moveTo(dx, dy);
    };
    window.addEventListener("sidekick-plugin-drag", onDrag);
    return () => {
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      clearHold();
      document.body.classList.remove("plugin-float-dragging");
      window.removeEventListener("sidekick-plugin-drag", onDrag);
    };
  }, [bare, plugin.id]);

  const startDrag = (event: ReactPointerEvent, fromLauncher = false) => {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement | null;
    if (!fromLauncher && target?.closest("button, a, input, textarea")) return;
    event.preventDefault();
    onFocus();
    const handle = event.currentTarget as HTMLElement;
    try {
      handle.setPointerCapture(event.pointerId);
    } catch {
      /* iframe would otherwise swallow the rest of the gesture */
    }
    // The panel floats while it is dragged, whatever mode it is in; docking is
    // decided once, from where the pointer is released.
    const origin = boxRef.current;
    let armed = false;
    let moved = false;
    // The press point stays the anchor: the grabbed spot stays under the cursor.
    const armX = event.clientX;
    const armY = event.clientY;
    let next: DragPreview = { x: origin.x, y: origin.y, place: "free", w: origin.w, h: origin.h };
    let frame = 0;
    let latest: DragPreview | null = null;
    const hold = window.setTimeout(() => {
      armed = true;
      setHolding(true);
    }, DRAG_HOLD_MS);
    const move = (ev: PointerEvent) => {
      if (ev.pointerId !== event.pointerId) return;
      if (!armed) return;
      const dx = ev.clientX - armX;
      const dy = ev.clientY - armY;
      if (!moved && Math.hypot(dx, dy) < DRAG_SLOP) return;
      if (!moved) {
        moved = true;
        document.body.classList.add("plugin-float-dragging");
      }
      next = followAt(origin, dx, dy);
      latest = next;
      if (!frame) {
        frame = requestAnimationFrame(() => {
          frame = 0;
          if (!latest) return;
          setDrag(latest);
          setDockHint(dockTarget(latest, modeRef.current));
        });
      }
    };
    const up = (ev: PointerEvent) => {
      if (ev.pointerId !== event.pointerId) return;
      window.clearTimeout(hold);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      try {
        handle.releasePointerCapture(event.pointerId);
      } catch {
        /* already released */
      }
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      document.body.classList.remove("plugin-float-dragging");
      setHolding(false);
      setDrag(null);
      setDockHint(null);
      window.dispatchEvent(new CustomEvent("sidekick-plugin-drag-end", { detail: { id: plugin.id } }));
      if (!moved) {
        if (!open) onOpen();
        return;
      }
      const settled = settleAt(latest || next, modeRef.current);
      boxRef.current = settled;
      setBox(settled);
      writeBox(plugin.id, settled);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  };

  const startResize = (event: ReactPointerEvent) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const handle = event.currentTarget as HTMLElement;
    try {
      handle.setPointerCapture(event.pointerId);
    } catch {
      /* keep listening on window */
    }
    const origin = boxRef.current;
    const dockedLeft = origin.place === "left";
    const { vw, vh } = viewport();
    const size = panelSize(origin.place, vw, vh, origin);
    const startX = event.clientX;
    const startY = event.clientY;
    let frame = 0;
    let latest: FloatBox | null = null;
    resizingRef.current = true;
    setResizing(true);
    if (dockedLeft) document.body.classList.add("plugin-dock-resizing");
    const move = (ev: PointerEvent) => {
      if (ev.pointerId !== event.pointerId) return;
      let next: FloatBox;
      if (dockedLeft) {
        const slot = measureDockFrame();
        const columnH = Math.max(MIN_H, slot.bottom - slot.top);
        const room = Math.max(DOCK_MIN_W, slot.vw - slot.sidebarRight - DOCK_CHAT_MIN);
        const rawW = snapLength(size.w + ev.clientX - startX, room, DOCK_MIN_W);
        const rawH = snapLength(size.h + ev.clientY - startY, columnH, MIN_H);
        const col = dockColumn(rawW, rawH, origin.y, slot);
        next = { ...origin, ...col, place: "left" };
      } else {
        const maxW = Math.max(160, vw - EDGE);
        const maxH = Math.max(160, vh - EDGE);
        const shape = origin.shape ?? "card";
        let w = Math.round(Math.min(maxW, Math.max(Math.min(MIN_W, maxW), size.w + ev.clientX - startX)));
        let h = Math.round(Math.min(maxH, Math.max(Math.min(MIN_H, maxH), size.h + ev.clientY - startY)));
        if (shape === "round") {
          const side = Math.min(Math.min(maxW, maxH), Math.max(MIN_W, Math.max(w, h)));
          w = side;
          h = side;
        } else if (shape === "pill") {
          h = Math.min(140, Math.max(72, h));
        }
        const clamped = snapBox(origin.x, origin.y, origin.place, vw, vh, { w, h }, measureDockFrame());
        next = { ...clamped, shape: origin.shape };
      }
      latest = next;
      if (!frame) {
        frame = requestAnimationFrame(() => {
          frame = 0;
          if (!latest) return;
          boxRef.current = latest;
          setBox(latest);
        });
      }
    };
    const up = (ev: PointerEvent) => {
      if (ev.pointerId !== event.pointerId) return;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      try {
        handle.releasePointerCapture(event.pointerId);
      } catch {
        /* already released */
      }
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      if (latest) {
        boxRef.current = latest;
        setBox(latest);
      }
      resizingRef.current = false;
      setResizing(false);
      document.body.classList.remove("plugin-dock-resizing");
      writeBox(plugin.id, boxRef.current);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  };

  const pickShape = (event: ReactMouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    const origin = boxRef.current;
    const current = origin.shape ?? "card";
    const shape = nextShape(current);
    const preset = shapePreset(shape);
    const slot = measureDockFrame();
    const nextSize = preset ?? panelSize(origin.place, slot.vw, slot.vh, origin);
    const next = withShape(snapBox(origin.x, origin.y, origin.place, slot.vw, slot.vh, nextSize, slot), shape);
    boxRef.current = next;
    setBox(next);
    writeBox(plugin.id, next);
  };

  // The preview is the source of truth while the pointer is down.
  const shown = drag
    ? { x: drag.x, y: drag.y, place: drag.place, w: drag.w ?? box.w, h: drag.h ?? box.h, shape: box.shape }
    : box;
  const fitted = panelSize(shown.place, window.innerWidth, window.innerHeight, shown);
  const size = shown.place === "left" ? { w: fitted.w, h: shown.h ?? fitted.h } : fitted;
  const shape = shown.shape ?? "card";

  // Dock reservation (--plugin-dock-*) is owned by PluginOverlay so several
  // open panels reserve the widest one instead of fighting over the value.
  const style = {
    left: 0,
    top: 0,
    transform: `translate3d(${shown.x}px, ${shown.y}px, 0)`,
    width: size.w,
    height: open ? size.h : 44,
    zIndex: z,
  };

  const hint = mode === "dock" && drag ? dockHint : null;
  const hintSize = hint ? panelSize(hint.place, window.innerWidth, window.innerHeight, hint) : null;

  return (
    <>
      {hint && hintSize ? (
        <div
          className="plugin-dock-hint"
          aria-hidden
          style={{
            left: 0,
            top: 0,
            transform: `translate3d(${hint.x}px, ${hint.y}px, 0)`,
            width: hintSize.w,
            height: hintSize.h,
            zIndex: z - 1,
          }}
        />
      ) : null}
      <section
        className={`plugin-float is-selected shape-${shape} place-${shown.place}${bare ? " chrome-bare" : ""}${holding ? " is-holding" : ""}${drag ? " is-dragging" : ""}${resizing ? " is-resizing" : ""}`}
        style={style}
        aria-label={label}
        onPointerDown={onFocus}
      >
      {shape === "blob" && !bare ? (
        <button type="button" className="plugin-mascot" aria-label={label} onPointerDown={(event) => startDrag(event, true)}>
          <PluginLogo plugin={plugin} />
        </button>
      ) : null}
      <div className="plugin-float-body">
        {bare ? (
          <button type="button" className="plugin-bare-close ghost" onClick={onClose} aria-label={t("pluginFloatCollapse")}>
            {t("pluginFloatCollapse")}
          </button>
        ) : (
          <header
            className="plugin-float-bar"
            onPointerDown={startDrag}
            onContextMenu={openMenu(plugin)}
          >
            <strong>{label}</strong>
            <span className="plugin-float-grip">{t("pluginFloatDrag")}</span>
            <button type="button" className="plugin-float-shape" onClick={pickShape} title={t("pluginFloatShape")}>
              {t(SHAPE_KEY[shape])}
            </button>
            <button type="button" className="ghost" onClick={onClose} aria-label={t("pluginFloatCollapse")}>
              {t("pluginFloatCollapse")}
            </button>
          </header>
        )}
        <PluginFrame plugin={plugin} slot="overlay" sessionId={sessionId} />
        <button
          type="button"
          className="plugin-float-resize"
          aria-label={t("pluginFloatResize")}
          title={shown.place === "left" ? t("pluginDockResize") : t("pluginFloatResize")}
          onPointerDown={startResize}
        />
      </div>
      {menu}
      </section>
    </>
  );
}

function pluginLabel(plugin: InstalledPlugin) {
  return plugin.ui?.label || plugin.name;
}

function PluginLogo({ plugin }: { plugin: InstalledPlugin }) {
  const name = pluginLabel(plugin);
  if (plugin.icon) return <img src={plugin.icon} alt="" />;
  return <span aria-hidden>{name.slice(0, 1)}</span>;
}


const PLUGIN_FLOAT_Z = 46;
export const PluginOverlay = memo(function PluginOverlay({
  sessionId,
}: {
  sessionId?: string | null;
}) {
  const plugins = useInstalledPlugins().filter((plugin) => plugin.enabled && plugin.ui);
  const pluginsRef = useRef(plugins);
  pluginsRef.current = plugins;
  /** Open panels, last = on top. Several plugins can be open at once. */
  const [openIds, setOpenIds] = useState<string[]>(() => readOpenIds());
  const [boxes, setBoxes] = useState<Record<string, FloatBox>>(() => readBoxes());
  const [frame, setFrame] = useState<DockFrame>(() => measureDockFrame());

  useEffect(() => {
    try {
      localStorage.setItem(OPEN_KEY, JSON.stringify(openIds));
    } catch {
      /* ignore quota / private mode */
    }
  }, [openIds]);

  useEffect(() => {
    const modeOf = (id: string) => {
      const plugin = pluginsRef.current.find((item) => item.id === id);
      return plugin ? pluginDisplayMode(plugin) : null;
    };
    /** Later windows fill the free area on a grid instead of a fixed cascade. */
    const addOpen = (current: string[], id: string) => {
      if (current.includes(id)) return current;
      if (current.length && !readBoxes()[id]) {
        const plugin = pluginsRef.current.find((item) => item.id === id);
        const base = defaultBox(plugin?.ui?.edge === "left" ? "left" : "right", window.innerWidth, window.innerHeight);
        const area = measureDockFrame();
        const size = panelSize("free", area.vw, area.vh, base);
        const areaW = Math.max(size.w, area.vw - area.sidebarRight - EDGE * 2);
        const areaH = Math.max(size.h, area.bottom - area.top - EDGE * 2);
        const cols = Math.max(1, Math.floor(areaW / (size.w + EDGE)));
        const rows = Math.max(1, Math.floor(areaH / (size.h + EDGE)));
        const index = current.length;
        const x = area.sidebarRight + EDGE + (index % cols) * (size.w + EDGE);
        const y = area.top + EDGE + (Math.floor(index / cols) % rows) * (size.h + EDGE);
        writeBox(id, { ...base, ...clampOrigin(x, y, size.w, size.h, area.vw, area.vh), w: size.w, h: size.h });
      }
      return [...current, id];
    };
    const onOpen = (event: Event) => {
      const id = (event as CustomEvent<{ id?: string }>).detail?.id;
      const mode = id ? modeOf(id) : null;
      if (!id || !mode) return;
      if (mode === "page") {
        window.dispatchEvent(new CustomEvent(PLUGIN_PAGE_OPEN, { detail: { id } }));
        return;
      }
      setOpenIds((current) => addOpen(current, id));
    };
    const onClose = (event: Event) => {
      const id = (event as CustomEvent<{ id?: string }>).detail?.id;
      if (!id) return;
      if (modeOf(id) === "page") {
        window.dispatchEvent(new CustomEvent(PLUGIN_PAGE_CLOSE, { detail: { id } }));
        return;
      }
      setOpenIds((current) => current.filter((item) => item !== id));
    };
    const onToggle = (event: Event) => {
      const id = (event as CustomEvent<{ id?: string }>).detail?.id;
      const mode = id ? modeOf(id) : null;
      if (!id || !mode) return;
      if (mode === "page") {
        window.dispatchEvent(new CustomEvent(PLUGIN_PAGE_OPEN, { detail: { id, toggle: true } }));
        return;
      }
      setOpenIds((current) => (current.includes(id) ? current.filter((item) => item !== id) : addOpen(current, id)));
    };
    const onChanged = () => {
      setBoxes(readBoxes());
      setFrame(measureDockFrame());
    };
    const onCloseAll = () => setOpenIds([]);
    window.addEventListener("sidekick-open-plugin", onOpen);
    window.addEventListener("sidekick-close-plugin", onClose);
    window.addEventListener("sidekick-close-all-plugins", onCloseAll);
    window.addEventListener("sidekick-toggle-plugin", onToggle);
    window.addEventListener(PLUGIN_BOX_CHANGED, onChanged);
    window.addEventListener(PLUGIN_DISPLAY_CHANGED, onChanged);
    window.addEventListener("resize", onChanged);
    return () => {
      window.removeEventListener("sidekick-open-plugin", onOpen);
      window.removeEventListener("sidekick-close-plugin", onClose);
      window.removeEventListener("sidekick-close-all-plugins", onCloseAll);
      window.removeEventListener("sidekick-toggle-plugin", onToggle);
      window.removeEventListener(PLUGIN_BOX_CHANGED, onChanged);
      window.removeEventListener(PLUGIN_DISPLAY_CHANGED, onChanged);
      window.removeEventListener("resize", onChanged);
    };
  }, []);

  useEffect(() => {
    // An empty list means the plugin fetch has not landed yet; restoring the
    // saved panels must wait for it.
    if (!plugins.length) return;
    setOpenIds((current) =>
      current.filter((id) => {
        const plugin = plugins.find((item) => item.id === id);
        return Boolean(plugin && pluginDisplayMode(plugin) !== "page");
      }),
    );
  }, [plugins]);

  const modeById = new Map(plugins.map((plugin) => [plugin.id, pluginDisplayMode(plugin)]));
  const docked = openIds.filter((id) => modeById.get(id) === "dock");

  // A docked panel always sits on a page edge, so a panel that was floating in
  // the middle parks on its plugin's preferred edge the first time it docks.
  useEffect(() => {
    for (const plugin of plugins) {
      if (pluginDisplayMode(plugin) !== "dock") continue;
      const box = readBoxes()[plugin.id];
      if (box && box.place !== "free") continue;
      const edge = plugin.ui?.edge === "left" ? "left" : "right";
      const base = box ?? defaultBox(edge, frame.vw, frame.vh);
      const size = panelSize(edge, frame.vw, frame.vh, base);
      writeBox(plugin.id, withShape(snapBox(base.x, base.y, edge, frame.vw, frame.vh, size, frame), base.shape));
    }
  }, [plugins, boxes, frame]);

  // One owner for the reserved space: the widest docked panel per side wins.
  useEffect(() => {
    const root = document.documentElement;
    let left = 0;
    let right = 0;
    let bottom = 0;
    for (const id of docked) {
      const box = boxes[id];
      if (!box || box.place === "free") continue;
      const settled = panelSize(box.place, frame.vw, frame.vh, box);
      if (box.place === "left") left = Math.max(left, Math.round(settled.w) + DOCK_GUTTER);
      if (box.place === "right") right = Math.max(right, Math.min(settled.w + EDGE + 8, Math.round(frame.vw * 0.46)));
      if (box.place === "bottom") bottom = Math.max(bottom, Math.min(settled.h + EDGE + 8, Math.round(frame.vh * 0.5)));
    }
    root.style.setProperty("--plugin-dock-left", `${left}px`);
    root.style.setProperty("--plugin-dock-right", `${right}px`);
    root.style.setProperty("--plugin-dock-bottom", `${bottom}px`);
    return () => {
      root.style.setProperty("--plugin-dock-left", "0px");
      root.style.setProperty("--plugin-dock-right", "0px");
      root.style.setProperty("--plugin-dock-bottom", "0px");
    };
  });

  if (!plugins.length || typeof document === "undefined") return null;
  const open = openIds
    .map((id) => plugins.find((plugin) => plugin.id === id))
    .filter((plugin): plugin is InstalledPlugin => Boolean(plugin));
  if (!open.length) return null;
  const panel = (plugin: InstalledPlugin, index: number) => (
    <PluginFloat
      key={plugin.id}
      plugin={plugin}
      open
      z={PLUGIN_FLOAT_Z + index}
      sessionId={sessionId}
      mode={modeById.get(plugin.id) ?? "float"}
      onOpen={() => setOpenIds((current) => [...current.filter((item) => item !== plugin.id), plugin.id])}
      onClose={() => setOpenIds((current) => current.filter((item) => item !== plugin.id))}
      onFocus={() => setOpenIds((current) => [...current.filter((item) => item !== plugin.id), plugin.id])}
    />
  );
  return createPortal(
    <>
      {/* Docked panels live inside the page layout, below any dialog. */}
      <div className="plugin-dock-layer">
        {open.filter((plugin) => modeById.get(plugin.id) === "dock").map(panel)}
      </div>
      {/* Floating windows sit above every element of the page. */}
      <div className="plugin-float-layer">
        {open.filter((plugin) => modeById.get(plugin.id) !== "dock").map(panel)}
      </div>
    </>,
    document.body,
  );
});

export function PluginPage({
  id,
  sessionId,
  onBack,
  backLabel,
  noUiLabel = "",
}: {
  id: string;
  sessionId?: string | null;
  onBack: () => void;
  backLabel: string;
  noUiLabel?: string;
}) {
  const [plugin, setPlugin] = useState<InstalledPlugin | null>(null);
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    let live = true;
    setMissing(false);
    void fetchPlugin(id)
      .then((item) => {
        if (live) setPlugin(item);
      })
      .catch(() => {
        if (live) setMissing(true);
      });
    return () => {
      live = false;
    };
  }, [id]);

  return (
    <section className="chat pane plugin-page">
      <header className="plugin-page-bar">
        <button type="button" className="ghost" onClick={onBack}>
          {backLabel}
        </button>
        <strong>{plugin?.ui?.label || plugin?.name || id}</strong>
      </header>
      {plugin?.ui ? <PluginFrame plugin={plugin} slot="activity" sessionId={sessionId} /> : null}
      {plugin && !plugin.ui ? <p className="hint plugin-page-missing">{noUiLabel || plugin.name}</p> : null}
      {missing ? <p className="hint plugin-page-missing">{id}</p> : null}
    </section>
  );
}
