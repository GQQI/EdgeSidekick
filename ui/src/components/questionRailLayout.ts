/** Short locator centered on the dialog thread. */
export const RAIL_H = 84;

export function railFrame(
  rect: { top: number; right: number; bottom: number },
  viewportWidth: number,
) {
  const span = Math.max(0, rect.bottom - rect.top);
  const height = Math.min(RAIL_H, Math.max(0, span - 16));
  return {
    top: rect.top + Math.max(0, (span - height) / 2),
    right: Math.max(4, viewportWidth - rect.right + 2),
    height,
  };
}
