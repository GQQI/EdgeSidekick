/** After a real turn, offer one memory or one playbook. Nothing is written until the user clicks. */
import type { PracticeOffer, SocialStore } from "./types";

export function replyWorthPractice(
  text: string,
  opts: { silent?: boolean; usedTool?: boolean; noted?: boolean; lightweight?: boolean },
): boolean {
  if (opts.silent || opts.noted || opts.lightweight) return false;
  const body = text.trim();
  if (opts.usedTool) return body.length >= 12;
  return body.length >= 240;
}

export function parsePracticeOffer(raw: string): Pick<PracticeOffer, "folder" | "name" | "text"> | null {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return null;
  const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)```/i);
  const source = (fenced?.[1] || trimmed).trim();
  const start = source.indexOf("{");
  const end = source.lastIndexOf("}");
  if (start < 0 || end <= start) return null;
  let parsed: { folder?: unknown; name?: unknown; text?: unknown };
  try {
    parsed = JSON.parse(source.slice(start, end + 1)) as { folder?: unknown; name?: unknown; text?: unknown };
  } catch {
    return null;
  }
  const folder = parsed.folder === "playbook" ? "playbook" : parsed.folder === "memory" ? "memory" : "";
  const name = String(parsed.name || "").replace(/\.md$/i, "").trim().slice(0, 48);
  const text = String(parsed.text || "").trim().slice(0, 2000);
  if (!folder || !name || text.length < 8) return null;
  return { folder, name, text };
}

export async function suggestPractice(userText: string, reply: string): Promise<Pick<PracticeOffer, "folder" | "name" | "text"> | null> {
  const prompt = [
    "从这一轮里抽出一条以后还会用到的记忆或做法。只输出一个 JSON 对象，不要 markdown。",
    '字段：folder（memory 或 playbook）、name（短文件名，不要 .md）、text（正文；做法要写成下次能照着做的步骤）。',
    "记忆是事实或偏好。做法是下次同类事要照着做的步骤。",
    '没有值得留下的内容时，输出 {"folder":"","name":"","text":""}。',
    `用户：${userText.trim().slice(0, 500)}`,
    `回复：${reply.trim().slice(0, 1200)}`,
  ].join("\n");
  let out = "";
  try {
    const { streamChat } = await import("../api");
    await streamChat(
      prompt,
      `practice-${Date.now()}`,
      {
        onEvent: (ev) => {
          const anyEv = ev as { type?: string; data?: { chunk?: string; text?: string; delta?: string; reset?: boolean } };
          if (anyEv?.type !== "assistant_delta") return;
          const piece = String(anyEv.data?.chunk ?? anyEv.data?.text ?? anyEv.data?.delta ?? "");
          if (anyEv.data?.reset) out = "";
          if (piece) out += piece;
        },
        onFinal: (finalText) => {
          const merged = String(finalText || "").trim();
          if (merged) out = merged;
        },
        onError: () => undefined,
      },
      undefined,
      "agent",
      undefined,
      undefined,
      true,
      true,
      true,
      true,
    );
  } catch {
    return null;
  }
  return parsePracticeOffer(out);
}

type PracticeEnv = {
  text?: string;
  raw?: string;
  lightweightSocialTurn?: boolean;
  isStaleSend?: () => boolean;
  patchStore?: (fn: (store: SocialStore) => SocialStore) => void;
};

/** Fire-and-forget. Returns true when a card request was started. */
export function queuePracticeOffer(
  env: PracticeEnv,
  slot: {
    id: string;
    silent?: boolean;
    text?: string;
    agentId: string;
    usedTool?: boolean;
    noted?: boolean;
  },
): boolean {
  if (!env.patchStore) return false;
  if (!replyWorthPractice(String(slot.text || ""), {
    silent: slot.silent,
    usedTool: slot.usedTool,
    noted: slot.noted,
    lightweight: env.lightweightSocialTurn,
  })) {
    return false;
  }
  const messageId = slot.id;
  const agentId = slot.agentId;
  const userText = String(env.text || env.raw || "");
  const reply = String(slot.text || "");
  void suggestPractice(userText, reply).then((offer) => {
    if (!offer) return;
    try {
      if (env.isStaleSend?.()) return;
    } catch {
      return;
    }
    env.patchStore?.((store) => {
      const pending = Object.values(store.practiceOffers || {});
      if (pending.some((item) => item.agentId === agentId)) return store;
      store.practiceOffers = {
        ...(store.practiceOffers || {}),
        [messageId]: { ...offer, agentId },
      };
      return store;
    });
  });
  return true;
}
