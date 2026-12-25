/**
 * Group turn intent analysis.
 *
 * Routing a group turn to the work harness vs. the free chat loop must not be
 * decided by phrase lists. The existing analyzer already returns a structured
 * TurnIntent (audience / action / pipeline / social); this module calls it once
 * for the turn and lets the caller use those fields.
 */

import { streamChat } from "../api";
import {
  buildTurnIntentPrompt,
  fallbackTurnIntent,
  parseTurnIntent,
  type ChatAgent,
  type ChatLine,
  type TurnIntent,
  type TurnIntentInput,
} from "./groupLoop";
import { uid } from "./store";

const INTENT_TIMEOUT_MS = 20_000;

export type GroupIntentOptions = {
  roster: ChatAgent[];
  /** Conversation including the new user message as the LAST line. */
  history: ChatLine[];
  userText: string;
  groupId?: string;
  workspacePath?: string;
  signal?: AbortSignal;
  isStale?: () => boolean;
  onStatus?: (text: string) => void;
};

export type GroupIntentModelOptions = {
  groupId?: string;
  workspacePath?: string;
  signal?: AbortSignal;
  isStale?: () => boolean;
  onStatus?: (text: string) => void;
};

/** One hidden, tool-free model call. The caller parses / retries as needed. */
export async function callGroupIntentModel(
  prompt: string,
  opts: GroupIntentModelOptions = {},
): Promise<string | null> {
  let out = "";
  const local = new AbortController();
  const timer = window.setTimeout(() => local.abort(), INTENT_TIMEOUT_MS);
  const onParent = () => local.abort();
  opts.signal?.addEventListener("abort", onParent);
  try {
    opts.onStatus?.("正在理解你的消息…");
    await streamChat(
      prompt,
      `social-intent-${opts.groupId || "g"}-${uid("i")}`,
      {
        onEvent: () => {},
        onFinal: (final) => {
          out = String(final || "");
        },
        onError: () => {},
      },
      local.signal,
      "agent",
      "",
      opts.workspacePath || "",
      true,
      true,
      true,
      true,
    );
  } catch {
    return null;
  } finally {
    window.clearTimeout(timer);
    opts.signal?.removeEventListener("abort", onParent);
  }
  if (opts.signal?.aborted || opts.isStale?.()) return null;
  return out.trim() || null;
}

/**
 * Resolve who the message is for and whether it asks for work.
 * Model output only; if it cannot be parsed, fall back to @/name syntax with
 * no action and no pipeline, so the turn stays in the free chat loop.
 */
export async function analyzeGroupIntent(opts: GroupIntentOptions): Promise<TurnIntent> {
  const input: TurnIntentInput = {
    roster: opts.roster,
    history: opts.history,
    userText: opts.userText,
  };
  const base = buildTurnIntentPrompt(input);
  let reason: TurnIntent["fallbackReason"] = "empty";
  for (let attempt = 0; attempt < 2; attempt += 1) {
    if (opts.signal?.aborted) break;
    const prompt =
      attempt === 0
        ? base
        : `${base}\n上一次的输出无法解析成 JSON。这次直接输出 JSON 对象本身，不要解释，不要写思考过程。`;
    const raw = await callGroupIntentModel(prompt, {
      groupId: opts.groupId,
      workspacePath: opts.workspacePath,
      signal: opts.signal,
      isStale: opts.isStale,
      onStatus: opts.onStatus,
    });
    if (opts.signal?.aborted || opts.isStale?.()) break;
    const parsed = raw && raw.trim() ? parseTurnIntent(raw, opts.roster, opts.userText) : null;
    if (parsed) return parsed;
    reason = raw && raw.trim() ? "unparseable" : "empty";
    if (reason === "empty") break;
  }
  const fallback = fallbackTurnIntent(
    { id: "user", role: "user", text: opts.userText },
    opts.roster,
  );
  return {
    ...fallback,
    fallbackReason: opts.signal?.aborted ? "aborted" : reason,
  };
}
