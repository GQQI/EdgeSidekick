/** Sidebar plugin list paging. Shortcuts address the full list, not the visible page. */

export const PLUGIN_PAGE_SIZE = 9;

/** Ctrl+digit, Ctrl+Shift+digit, and Ctrl+Alt+digit cover three pages. */
export const PLUGIN_HOTKEY_PAGES = 3;

export function pluginPageCount(total: number): number {
  if (total <= 0) return 1;
  return Math.ceil(total / PLUGIN_PAGE_SIZE);
}

export function clampPluginPage(page: number, total: number): number {
  const pages = pluginPageCount(total);
  if (!Number.isFinite(page)) return 1;
  return Math.min(pages, Math.max(1, Math.trunc(page)));
}

export function pageSlice<T>(items: readonly T[], page: number): T[] {
  const current = clampPluginPage(page, items.length);
  const start = (current - 1) * PLUGIN_PAGE_SIZE;
  return items.slice(start, start + PLUGIN_PAGE_SIZE);
}

/** 0-based slot for Digit 1–9, or null when the key is not a plugin shortcut. */
export function hotkeySlot(key: string): number | null {
  if (key < "1" || key > "9") return null;
  return Number(key) - 1;
}

/**
 * Digit 1–9 picks a slot. Shift selects page 2, Alt selects page 3.
 * Shift+Alt is not a plugin chord.
 */
export function hotkeyChord(
  key: string,
  shift = false,
  alt = false,
): { page: number; slot: number } | null {
  const slot = hotkeySlot(key);
  if (slot === null || (shift && alt)) return null;
  return { page: alt ? 3 : shift ? 2 : 1, slot };
}

/** Label shown on a row. Empty when that page has no chord. */
export function hotkeyLabel(page: number, slot: number): string {
  if (page < 1 || page > PLUGIN_HOTKEY_PAGES || slot < 0 || slot > 8) return "";
  const n = String(slot + 1);
  if (page === 2) return `Ctrl+Shift+${n}`;
  if (page === 3) return `Ctrl+Alt+${n}`;
  return `Ctrl+${n}`;
}

/** Plugin at a chord, counting from the start of the full list. */
export function pluginAtHotkey<T>(items: readonly T[], key: string, shift = false, alt = false): T | undefined {
  const chord = hotkeyChord(key, shift, alt);
  if (!chord) return undefined;
  return items[(chord.page - 1) * PLUGIN_PAGE_SIZE + chord.slot];
}
