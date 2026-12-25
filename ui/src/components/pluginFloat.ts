/** Geometry for a draggable plugin panel. Pure: no DOM. */

export type FloatPlace = "free" | "left" | "right" | "bottom";

/** How a plugin page is shown: full page, docked column, or floating window. */
export const PLUGIN_DISPLAY_MODES = ["page", "dock", "float"] as const;

export type PluginDisplayMode = (typeof PLUGIN_DISPLAY_MODES)[number];

export function isPluginDisplayMode(value: unknown): value is PluginDisplayMode {
  return typeof value === "string" && (PLUGIN_DISPLAY_MODES as readonly string[]).includes(value);
}

export function nextDisplayMode(mode: PluginDisplayMode): PluginDisplayMode {
  return PLUGIN_DISPLAY_MODES[(PLUGIN_DISPLAY_MODES.indexOf(mode) + 1) % PLUGIN_DISPLAY_MODES.length];
}

export const FLOAT_SHAPES = ["card", "mini", "round", "pill", "blob"] as const;

export type FloatShape = (typeof FLOAT_SHAPES)[number];

export type FloatBox = {
  x: number;
  y: number;
  place: FloatPlace;
  w?: number;
  h?: number;
  shape?: FloatShape;
  mode?: PluginDisplayMode;
};

/** Workbench slot to the right of the sidebar and to the left of the chat. */
export type DockFrame = {
  sidebarRight: number;
  top: number;
  bottom: number;
  vw: number;
  vh: number;
};

/**
 * Park a window in the column beside the sidebar.
 * Width and height stay whatever the user dragged; nothing is stretched
 * to the full column. y is kept and only clamped so the window stays inside.
 */
export function dockColumn(
  width: number,
  height: number,
  y: number,
  frame: DockFrame,
): { x: number; y: number; w: number; h: number } {
  const columnH = Math.max(MIN_H, Math.round(frame.bottom - frame.top));
  const room = frame.vw - frame.sidebarRight - DOCK_CHAT_MIN;
  const maxW = Math.max(DOCK_MIN_W, room);
  const w = clampDim(width, Math.min(DOCK_MIN_W, maxW), maxW);
  const h = clampDim(height, Math.min(MIN_H, columnH), columnH);
  const minY = Math.round(frame.top);
  const maxY = Math.max(minY, Math.round(frame.bottom - h));
  return {
    x: Math.round(frame.sidebarRight),
    y: Math.round(Math.min(maxY, Math.max(minY, y))),
    w,
    h,
  };
}

/** Pull a dragged length onto half or the whole span when it is already close. */
export function snapLength(value: number, span: number, min: number, threshold = 28): number {
  const half = Math.round(span / 2);
  const targets = [half, Math.round(span)].filter((target) => target >= min);
  for (const target of targets) {
    if (Math.abs(value - target) <= threshold) return target;
  }
  return Math.round(value);
}

export const FLOAT_W = 380;
export const FLOAT_H = 520;
export const DOCK_W = 340;
export const DOCK_BOTTOM_H = 220;
export const EDGE = 16;
export const MIN_W = 140;
export const MIN_H = 72;
/** Narrowest column between the sidebar and the conversation. */
export const DOCK_MIN_W = 200;
/** Leave at least this much of the conversation visible. */
export const DOCK_CHAT_MIN = 320;
/** How close the panel must get to the sidebar before it docks beside it. */
export const DOCK_NEAR = 96;
/** Gap between the docked column and the conversation. */
export const DOCK_GUTTER = 6;
export const BARE_W = 240;
export const BARE_H = 280;
/** Pointer travel before a press counts as a drag. */
export const DRAG_SLOP = 4;
/** Hold the title bar this long before the window can move. */
export const DRAG_HOLD_MS = 450;

const SHAPE_SIZE: Partial<Record<FloatShape, { w: number; h: number }>> = {
  mini: { w: 240, h: 168 },
  round: { w: 260, h: 260 },
  pill: { w: 340, h: 96 },
  blob: { w: 300, h: 220 },
};

export function isFloatShape(value: unknown): value is FloatShape {
  return typeof value === "string" && (FLOAT_SHAPES as readonly string[]).includes(value);
}

export function nextShape(shape: FloatShape): FloatShape {
  const index = FLOAT_SHAPES.indexOf(shape);
  return FLOAT_SHAPES[(index + 1) % FLOAT_SHAPES.length];
}

/** Size applied when the user picks a shape. Card keeps whatever size it already has. */
export function shapePreset(shape: FloatShape): { w: number; h: number } | null {
  return SHAPE_SIZE[shape] ?? null;
}

function clampDim(value: number, min: number, max: number): number {
  return Math.round(Math.min(Math.max(min, max), Math.max(min, value)));
}

export function panelSize(
  place: FloatPlace,
  vw: number,
  vh: number,
  custom?: { w?: number; h?: number },
): { w: number; h: number } {
  const width = Math.max(160, vw);
  const height = Math.max(160, vh);
  const maxW = Math.max(MIN_W, width - EDGE * 2);
  const maxH = Math.max(MIN_H, height - EDGE * 2);
  const fallbackW =
    place === "left" || place === "right" ? Math.min(DOCK_W, Math.round(width * 0.42)) : place === "bottom" ? Math.min(480, maxW) : FLOAT_W;
  const fallbackH = place === "bottom" ? DOCK_BOTTOM_H : FLOAT_H;
  return {
    w: clampDim(custom?.w ?? fallbackW, Math.min(MIN_W, maxW), maxW),
    h: clampDim(custom?.h ?? fallbackH, Math.min(MIN_H, maxH), maxH),
  };
}

/** Keep the whole panel inside the page so it cannot slide under the window edge. */
export function clampOrigin(
  x: number,
  y: number,
  w: number,
  h: number,
  vw: number,
  vh: number,
): { x: number; y: number } {
  const maxX = Math.max(EDGE, vw - w - EDGE);
  const maxY = Math.max(EDGE, vh - h - EDGE);
  return {
    x: Math.round(Math.min(maxX, Math.max(EDGE, x))),
    y: Math.round(Math.min(maxY, Math.max(EDGE, y))),
  };
}

/**
 * Drop zones from where the panel sits, not from its center.
 * A tall card in the middle stays free. The left zone is the sidebar's
 * right edge when a dock frame is known, otherwise the screen edge.
 */
export function placeAt(
  x: number,
  y: number,
  w: number,
  h: number,
  vw: number,
  vh: number,
  frame?: DockFrame,
): FloatPlace {
  const near = 48;
  const left = frame ? x <= frame.sidebarRight + DOCK_NEAR : x <= near;
  const right = x + w >= vw - near;
  const bottom = y + h >= vh - near && y > vh * 0.35;
  if (left && right) return x <= vw - (x + w) ? "left" : "right";
  if (left) return "left";
  if (right) return "right";
  if (bottom) return "bottom";
  return "free";
}

export function snapBox(
  x: number,
  y: number,
  place: FloatPlace,
  vw: number,
  vh: number,
  size?: { w: number; h: number },
  frame?: DockFrame,
): FloatBox {
  const fitted = panelSize("free", vw, vh, size ?? panelSize(place, vw, vh));
  const { w, h } = fitted;
  if (place === "left" && frame) {
    return { ...dockColumn(w, h, y, frame), place };
  }
  if (place === "left") {
    const c = clampOrigin(EDGE, y, w, h, vw, vh);
    return { x: EDGE, y: c.y, place, w, h };
  }
  if (place === "right") {
    const xEdge = Math.max(EDGE, vw - w - EDGE);
    const c = clampOrigin(xEdge, y, w, h, vw, vh);
    return { x: xEdge, y: c.y, place, w, h };
  }
  if (place === "bottom") {
    const yEdge = Math.max(EDGE, vh - h - EDGE);
    const c = clampOrigin(x, yEdge, w, h, vw, vh);
    return { x: c.x, y: yEdge, place, w, h };
  }
  const c = clampOrigin(x, y, w, h, vw, vh);
  return { x: c.x, y: c.y, place: "free", w, h };
}

/** First appearance is a free card, clear of every dock edge. */
export function defaultBox(edge: "left" | "right", vw: number, vh: number): FloatBox {
  const { w, h } = panelSize("free", vw, vh);
  const gap = 80;
  const x = edge === "left" ? gap : Math.max(gap, vw - w - gap);
  const y = Math.max(gap, Math.round((vh - h) / 2));
  return { x, y, place: "free" };
}
