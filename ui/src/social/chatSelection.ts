/** CSS Highlight API helpers for quote-from-selection in social chat. */

export function paintSelectHighlight(range: Range | null): void {
  const css = window.CSS as unknown as {
    highlights?: { set: (name: string, value: unknown) => void; delete: (name: string) => void };
  } | undefined;
  const HighlightCtor = (window as unknown as { Highlight?: new (...ranges: Range[]) => unknown }).Highlight;
  if (!css?.highlights || !HighlightCtor) return;
  if (!range) {
    css.highlights.delete("social-select");
    return;
  }
  css.highlights.set("social-select", new HighlightCtor(range));
}

export function clearSelectHighlight(): void {
  paintSelectHighlight(null);
  try {
    window.getSelection()?.removeAllRanges();
  } catch {
    /* ignore */
  }
}
