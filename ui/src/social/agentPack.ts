/** Importable session-agent pack. Charter stays separate from memories. */

import type { AgentLibrary, AgentMemoryNote, AgentPrivateMemory, SocialAgent, SocialStore } from "./types";
import { DEFAULT_SKILLS, DEFAULT_TOOLS, emptyAgentMemory, nextAgentColor, uid } from "./store";
import { agentDossierPath, libraryFromPackParts, packFilesFromLibrary } from "./agentLibrary";

export const AGENT_PACK_KIND = "sidekick-agent-pack";

export type AgentPack = {
  schema: number;
  kind: string;
  card: {
    name: string;
    title?: string;
    blurb?: string;
    duty?: string;
    persona?: string;
    skills?: string[];
    boundSkills?: string[];
    tools?: string[];
  };
  memory?: Array<{ text?: string; kind?: string; pinned?: boolean }>;
  playbook?: Array<{ name?: string; when?: string; steps?: string }>;
  journal?: Array<{ text?: string; kind?: string; pinned?: boolean }>;
  files?: Array<{ path?: string; content?: string }>;
};

export function parseAgentPack(raw: string): AgentPack {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    throw new Error("这个文件不是智能体包");
  }
  if (!data || typeof data !== "object") throw new Error("这个文件不是智能体包");
  const pack = data as AgentPack;
  if (pack.kind !== AGENT_PACK_KIND || !pack.card || !String(pack.card.name || "").trim()) {
    throw new Error("这个文件不是智能体包");
  }
  return pack;
}

function noteFrom(
  text: string,
  kind: AgentMemoryNote["kind"],
  pinned: boolean,
): AgentMemoryNote {
  return {
    id: uid("mem"),
    text: text.slice(0, 240),
    at: Date.now(),
    kind,
    pinned,
    context: "import",
  };
}

export function importAgentPack(store: SocialStore, pack: AgentPack): SocialStore {
  const card = pack.card;
  const name = String(card.name || "").trim();
  const duty = String(card.duty || card.blurb || name).trim();
  const id = uid("agent");
  const agent: SocialAgent = {
    id,
    name,
    title: String(card.title || "会话助手").trim() || "会话助手",
    color: nextAgentColor(store.agents),
    blurb: String(card.blurb || duty).trim().slice(0, 48) || name,
    duty,
    persona:
      String(card.persona || "").trim() ||
      `你是「${name}」。职责：${duty}。沿用已确认的偏好和做法，不要复述旧对话原文。`,
    skills: card.skills?.length ? card.skills.map(String) : [...DEFAULT_SKILLS],
    boundSkills: Array.isArray(card.boundSkills)
      ? [...new Set(card.boundSkills.map((name) => String(name || "").trim()).filter(Boolean))]
      : [],
    tools: card.tools?.length ? card.tools.map(String) : [...DEFAULT_TOOLS],
    remark: "",
    location: "",
    dossier: agentDossierPath({ id, name, dossier: "" }),
  };
  const notes: AgentMemoryNote[] = [];
  for (const item of pack.memory || []) {
    const text = String(item?.text || "").trim();
    if (!text) continue;
    const kind = item.kind === "decision" ? "decision" : "preference";
    notes.push(noteFrom(text, kind, Boolean(item.pinned)));
  }
  for (const step of pack.playbook || []) {
    const steps = String(step?.steps || "").trim();
    if (!steps) continue;
    const title = String(step?.name || "做法").trim();
    const when = String(step?.when || "").trim();
    notes.push(noteFrom(`做法：${title}${when ? `（${when}）` : ""}。${steps}`, "routine", true));
  }
  for (const item of (pack.journal || []).slice(0, 6)) {
    const text = String(item?.text || "").trim();
    if (!text) continue;
    notes.push(noteFrom(text, "episode", false));
  }
  const memory: AgentPrivateMemory = notes.length
    ? { notes: notes.slice(-40), updatedAt: Date.now() }
    : emptyAgentMemory();
  const library = libraryFromPackParts(pack);
  return {
    ...store,
    agents: [...store.agents, agent],
    agentMemories: { ...(store.agentMemories || {}), [id]: memory },
    agentLibraries: { ...(store.agentLibraries || {}), [id]: library },
  };
}

const EMPTY_LIBRARY: AgentLibrary = { docs: [], updatedAt: 0 };

export function exportAgentPack(
  agent: SocialAgent,
  memory: AgentPrivateMemory,
  library: AgentLibrary = EMPTY_LIBRARY,
): string {
  const notes = memory.notes || [];
  const files = packFilesFromLibrary(library);
  const pack: AgentPack = {
    schema: 2,
    kind: AGENT_PACK_KIND,
    card: {
      name: agent.name,
      title: agent.title,
      blurb: agent.blurb,
      duty: agent.duty,
      persona: agent.persona,
      skills: agent.skills,
      boundSkills: agent.boundSkills?.length ? agent.boundSkills : undefined,
      tools: agent.tools,
    },
    memory: notes
      .filter(
        (n) =>
          n.kind === "preference" ||
          n.kind === "decision" ||
          (Boolean(n.pinned) && n.kind !== "routine" && n.kind !== "episode"),
      )
      .map((n) => ({ text: n.text, kind: n.kind || "preference", pinned: Boolean(n.pinned) })),
    playbook: notes
      .filter((n) => n.kind === "routine")
      .map((n) => ({ name: "做法", when: "", steps: n.text })),
    journal: notes
      .filter((n) => n.kind === "episode" || (!n.kind && !n.pinned))
      .slice(-6)
      .map((n) => ({ text: n.text, kind: "episode", pinned: false })),
    files,
  };
  return JSON.stringify(pack, null, 2);
}
