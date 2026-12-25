import { getAgentLibrary, safeDocName, upsertAgentDoc } from "./agentLibrary";
import type { AgentLibrary, AgentLibraryDoc, AgentLibraryFolder, SocialStore } from "./types";

/** Raw turns kept so the reply can connect. Older dialogue stays in notes the agent wrote. */
export const RECENT_TURNS = 3;

const FOLDERS = new Set<AgentLibraryFolder>(["memory", "playbook", "journal", "files"]);

function clip(text: string, limit: number) {
  const clean = text.replace(/\r\n/g, "\n").trim();
  return clean.length <= limit ? clean : clean.slice(0, limit);
}

function norm(text: string) {
  return text.replace(/\s+/g, "").toLowerCase();
}

/** Store one note the agent wrote. Same folder and title replaces the previous note. */
export function saveAgentNote(
  store: SocialStore,
  agentId: string,
  note: { folder?: string; name?: string; text?: string },
): SocialStore {
  const folder = String(note.folder || "") as AgentLibraryFolder;
  const name = safeDocName(String(note.name || "").replace(/[\\/]+/g, " ").trim(), folder);
  const text = String(note.text || "").trim();
  if (!FOLDERS.has(folder) || !String(note.name || "").trim() || !text) return store;
  const before = getAgentLibrary(store, agentId);
  const prev = before.docs.find((doc) => doc.folder === folder && doc.name === name);
  if (prev && norm(prev.text) === norm(text)) return store;
  const library = upsertAgentDoc(before, {
    id: prev?.id,
    folder,
    name,
    text: clip(text, folder === "playbook" ? 4000 : folder === "files" ? 4000 : folder === "journal" ? 2200 : 2000),
    pinned: folder === "memory" || folder === "playbook",
  });
  return {
    ...store,
    agentLibraries: { ...(store.agentLibraries || {}), [agentId]: library },
  };
}

function overlap(query: string, text: string) {
  const left = norm(query);
  const right = norm(text);
  if (left.length < 2 || right.length < 2) return 0;
  let score = 0;
  const window = left.slice(0, 24);
  if (right.includes(window)) score += 4;
  for (let i = 0; i < window.length - 1; i += 1) {
    if (right.includes(window.slice(i, i + 2))) score += 1;
  }
  return score;
}

export function agentNoteGuide(dossier: string): string {
  const where = dossier ? `dossier 填 ${dossier}。` : "";
  return (
    `需要留下以后还会用的内容时，调用 agent_note，自己写 folder、name 和 text。${where}` +
    `folder 只能是 memory、playbook、journal、files。没有新的就不要调用，也不要把原文对话写进去。`
  );
}

const FOLDER_TITLE: Record<string, string> = {
  memory: "记忆",
  playbook: "做法",
  journal: "纪要",
  files: "材料",
};

const FOLDER_ORDER: AgentLibraryFolder[] = ["memory", "playbook", "journal", "files"];

/** How many entries per folder the index may list. Beyond this the model reads the folder. */
const INDEX_QUOTA: Record<AgentLibraryFolder, number> = {
  memory: 20,
  playbook: 16,
  journal: 8,
  files: 12,
};

/** One-line gist, so the model can answer "你有哪些记忆" without opening every file. */
function gist(text: string, limit = 48): string {
  const line =
    String(text || "")
      .replace(/\r\n/g, "\n")
      .split("\n")
      .map((item) => item.replace(/^#+\s*/, "").replace(/^[-*+]\s+/, "").trim())
      .find(Boolean) || "";
  const clean = line.replace(/\s+/g, " ");
  return clean.length <= limit ? clean : clean.slice(0, limit) + "…";
}

function stripMdName(name: string): string {
  return String(name || "").replace(/\.md$/i, "");
}

/**
 * Progressive disclosure: the prompt carries a compact index (title + one-line
 * gist) and the model opens a document only when the question needs its body.
 * Pasting every document here used to blow up the context as the dossier grew.
 */
export function formatExperienceForPrompt(library: AgentLibrary, query: string, dossier = ""): string {
  const docs = library?.docs || [];
  const head = [
    `【你的资料库】${dossier ? `目录名：${dossier}` : ""}`.trim(),
    "这些是你自己留下的文档（记忆、做法、纪要、材料），不是从对话里抽出来的原文。",
    "资料库存在用户目录下，和工作区无关：换工作区它仍然在。",
    "用户问「你有哪些记忆 / 做法 / 资料」时，按下面的目录如实列举，能说出标题就说出标题。",
    "工作台的 memory_* 工具是另一个共享记忆库，和这里的资料库是两回事，不要用它的空结果回答。",
  ];
  if (!docs.length) return head.join("\n") + "\n目前资料库还没有文档。";

  const lines: string[] = [];
  let shown = 0;
  let hidden = 0;
  for (const folder of FOLDER_ORDER) {
    const mine = docs.filter((doc) => doc.folder === folder);
    if (!mine.length) continue;
    const ordered = mine
      .map((doc) => ({ doc, score: overlap(query, `${doc.name}\n${doc.text}`) }))
      .sort(
        (a, b) =>
          Number(Boolean(b.doc.pinned)) - Number(Boolean(a.doc.pinned)) ||
          b.score - a.score ||
          b.doc.at - a.doc.at,
      )
      .map((item) => item.doc);
    const keep = ordered.slice(0, INDEX_QUOTA[folder]);
    hidden += ordered.length - keep.length;
    lines.push(`${FOLDER_TITLE[folder]}/`);
    for (const doc of keep) {
      lines.push(`- ${stripMdName(doc.name)} — ${gist(doc.text)}`);
      shown += 1;
    }
    if (ordered.length > keep.length) {
      lines.push(`- （另有 ${ordered.length - keep.length} 篇未列出，需要时读取该目录）`);
    }
  }
  const readHint =
    `正文没有全部展开。需要某篇全文时调用 agent_dossier(action=read, folder=<folder>, name=<文件名>)` +
    `，dossier 填 ${dossier || "上面这个目录名"}。也能先用 agent_dossier(action=list) 看完整目录。` +
    "读不到就按这一句提要回答，并说明全文未展开。";
  const playbookRule = docs.some((doc) => doc.folder === "playbook")
    ? "目录里有做法。遇到同类事，动手前必须先 agent_dossier(action=read) 读相关做法的全文，再开始。不要跳过做法，从零重读仓库来代替它。"
    : "";

  return (
    head.join("\n") +
    `\n共 ${docs.length} 篇${hidden ? `（未列出 ${hidden} 篇）` : ""}。\n` +
    `\n目录：\n${lines.join("\n")}\n\n${readHint}${playbookRule ? `\n${playbookRule}` : ""}`
  );
}
