/** Collapse consecutive identical spans in streamed reasoning/text.
 *
 * Providers / models sometimes loop the same ~80+ char paragraph. Appending
 * every delta would paint a "tape recorder" in the thinking bubble. Keep at
 * most two trailing copies so the UI stays readable even if the backend is
 * slow to abort the completion.
 */
/** Whitespace-insensitive block key: a re-wrapped paragraph is still a repeat. */
function normalizeRepeatText(text: string): string {
  return (text || "").replace(/\s+/g, "");
}

function lastSignificantChar(text: string): string {
  const body = (text || "").replace(/\s+$/, "");
  return body.slice(-1);
}

function isSpaceCode(code: number): boolean {
  return code === 32 || code === 9 || code === 10 || code === 13;
}

/** Last non-whitespace char of blob[start:end], as a code — cheap gate. */
function lastNonSpaceCode(blob: string, start: number, end: number): number {
  for (let i = end - 1; i >= start; i -= 1) {
    const code = blob.charCodeAt(i);
    if (!isSpaceCode(code)) return code;
  }
  return -1;
}

export function collapseStreamingRepeats(
  text: string,
  opts?: { minSpan?: number; maxKeep?: number },
): string {
  const minSpan = opts?.minSpan ?? 80;
  const maxKeep = opts?.maxKeep ?? 2;
  let blob = text || "";

  const trailingReps = (unitLen: number, tailLast: number): number => {
    if (unitLen <= 0 || blob.length < unitLen) return 0;
    // Any repeated block must end with the same non-whitespace character as
    // the trailing unit. Rejecting on that char first avoids slicing and
    // running a regex for hundreds of impossible span lengths on every token.
    const unitStart = blob.length - unitLen;
    if (lastNonSpaceCode(blob, unitStart, blob.length) !== tailLast) return 0;
    if (unitStart <= 0) return 1;
    if (lastNonSpaceCode(blob, Math.max(0, unitStart - unitLen), unitStart) !== tailLast) {
      return 0;
    }
    const unit = blob.slice(unitStart);
    const normUnit = normalizeRepeatText(unit);
    if (!normUnit) return 0;
    let reps = 1;
    while (blob.length >= unitLen * (reps + 1)) {
      const start = blob.length - unitLen * (reps + 1);
      const end = blob.length - unitLen * reps;
      const prev = blob.slice(start, end);
      if (lastSignificantChar(prev) !== lastSignificantChar(unit)) break;
      if (normalizeRepeatText(prev) !== normUnit) break;
      reps += 1;
    }
    return reps;
  };

  for (let round = 0; round < 8; round++) {
    const maxUnit = Math.min(480, Math.floor(blob.length / (maxKeep + 1)));
    if (maxUnit < minSpan) break;
    const tailLast = lastNonSpaceCode(blob, 0, blob.length);
    let found = false;
    for (let unitLen = maxUnit; unitLen >= minSpan; unitLen--) {
      const reps = trailingReps(unitLen, tailLast);
      if (reps > maxKeep) {
        blob = blob.slice(0, blob.length - unitLen * (reps - maxKeep));
        found = true;
        break;
      }
    }
    if (!found) break;
  }
  return blob;
}

/** Merge reasoning/text chunks: deltas append; growing snapshots replace.
 *
 * Unlike tool-arg snapshot merging, a piece that is only a prefix of prev is
 * still appended — for prose that is usually another copy of the same
 * paragraph, which collapseStreamingRepeats then trims.
 */
export function mergeReasoningFragment(prev: string, piece: string): string {
  if (!piece) return prev || "";
  if (!prev) return piece;
  // Growing snapshot only. Identical piece = another copy — append it.
  if (piece.length > prev.length && piece.startsWith(prev)) return piece;
  return prev + piece;
}

/** First paragraph, whitespace collapsed. The verify appendix sits after a blank line. */
function visibleHead(text: string | undefined): string {
  // Only the opening paragraph matters for the duplicate-sentence check; cap
  // the scan so a multi-hundred-KB reasoning/answer does not get walked on
  // every render.
  return (text || "").slice(0, 4000).trim().split(/\n\s*\n/)[0].replace(/\s+/g, " ").trim();
}

/** True when two bubbles are the same sentence, including thought vs answer. */
export function sameVisibleSentence(a?: string, b?: string): boolean {
  const left = visibleHead(a);
  const right = visibleHead(b);
  if (left.length < 24 || right.length < 24) return false;
  return left === right;
}

export function absorbReasoningChunk(prev: string, piece: string): string {
  const merged = mergeReasoningFragment(prev, piece);
  // The backend already folds runaway loops. Running the full O(n) scan on a
  // very long stream for every token stalls the UI; past this size keep the
  // append cheap and let the backend's bounded fold handle loops.
  if (merged.length > 24000) return merged;
  return collapseStreamingRepeats(merged);
}

/** Thinking bubble variant.
 *
 * The backend already folds runaway repeat loops and sends one complete
 * round; the UI must not re-fold short legitimately repeated phrases. A
 * 16-char threshold with maxKeep=1 visibly cut thinking that repeated its
 * opening, so use the same conservative floor as visible prose.
 */
export function absorbReasoningStream(prev: string, piece: string): string {
  const merged = mergeReasoningFragment(prev, piece);
  if (merged.length > 24000) return merged;
  return collapseStreamingRepeats(merged);
}
