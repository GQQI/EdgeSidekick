/** Per-agent dossier: several documents in memory, playbook, journal, and files. */

import type { AgentLibrary, AgentLibraryDoc, AgentLibraryFolder, SocialAgent, SocialStore } from "./types";
import { uid } from "./store";

export const AGENT_FOLDERS = ["memory", "playbook", "journal", "files"] as const;
export type AgentFolder = AgentLibraryFolder;
export type AgentDoc = AgentLibraryDoc;

const FOLDER_CAP: Record<AgentFolder, number> = {
  memory: 30,
  playbook: 20,
  journal: 20,
  files: 20,
};

const TEXT_CAP: Record<AgentFolder, number> = {
  memory: 4000,
  playbook: 6000,
  journal: 2500,
  files: 8000,
};

export function emptyLibrary(): AgentLibrary {
  return { docs: [], updatedAt: Date.now() };
}

/**
 * Dossier folder name under the USER agents dir (``%APPDATA%\\Sidekick\\agents``
 * when installed, ``src/agents`` in dev). It is deliberately workspace-free:
 * switching workspace must not hide an agent's documents.
 */
export function agentDossierPath(agent: Pick<SocialAgent, "id" | "name" | "dossier">): string {
  const raw = String(agent.dossier || "").trim().replace(/\\/g, "/").replace(/\/+$/, "");
  const existing = raw.replace(/^\.sidekick\/agents\//, "").replace(/^agents\//, "");
  if (existing) return existing;
  const slug = String(agent.name || "agent")
    .replace(/[\\/:*?"<>|\s]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 24) || "agent";
  const tail = String(agent.id || "agent").slice(-6);
  return `${slug}-${tail}`;
}

export function getAgentLibrary(store: SocialStore, agentId: string): AgentLibrary {
  return store.agentLibraries?.[agentId] || emptyLibrary();
}

function folderOf(path: string): AgentFolder | null {
  const folder = path.replace(/\\/g, "/").split("/")[0];
  return (AGENT_FOLDERS as readonly string[]).includes(folder) ? (folder as AgentFolder) : null;
}

function fileTitle(path: string, fallback: string): string {
  const base = path.replace(/\\/g, "/").split("/").pop() || fallback;
  return base.replace(/\.md$/i, "") || fallback;
}

/** Same rule as ``dossier_doc_name`` in the backend. Spaces stay; only \\ / : * ? " < > | become hyphens. */
export function safeDocName(name: string, fallback: string): string {
  const base = String(name || "")
    .replace(/[\\/:*?"<>|]+/g, "-")
    .trim()
    .slice(0, 48);
  const stem = (base || fallback).replace(/\.md$/i, "");
  return `${stem || fallback}.md`;
}

function clip(text: string, limit: number): string {
  const raw = String(text || "").trim();
  return raw.length <= limit ? raw : raw.slice(0, limit);
}

function trimFolder(docs: AgentDoc[], folder: AgentFolder): AgentDoc[] {
  const mine = docs.filter((d) => d.folder === folder);
  const pinned = mine.filter((d) => d.pinned);
  const rest = mine.filter((d) => !d.pinned);
  const room = Math.max(0, FOLDER_CAP[folder] - pinned.length);
  return [...pinned, ...rest.slice(-room)];
}

export function upsertAgentDoc(
  library: AgentLibrary,
  draft: { id?: string; folder: AgentFolder; name: string; text: string; pinned?: boolean },
): AgentLibrary {
  const text = clip(draft.text, TEXT_CAP[draft.folder]);
  if (!text) return library;
  const name = safeDocName(draft.name, draft.folder);
  const others = library.docs.filter((d) => d.folder !== draft.folder);
  let mine = library.docs.filter((d) => d.folder === draft.folder);
  const existing = draft.id ? mine.find((d) => d.id === draft.id) : undefined;
  // 记忆 and 做法 are the always-relevant folders: a document the user wrote
  // there must reach the model on every turn, not only when the question
  // happens to share keywords with it.
  const pinnedByFolder = draft.folder === "memory" || draft.folder === "playbook";
  const doc: AgentDoc = {
    id: existing?.id || draft.id || uid("doc"),
    folder: draft.folder,
    name,
    text,
    pinned: draft.pinned ?? existing?.pinned ?? pinnedByFolder,
    at: Date.now(),
  };
  mine = mine.filter((d) => d.id !== doc.id);
  mine.push(doc);
  return { ...library, docs: [...others, ...trimFolder(mine, draft.folder)], updatedAt: Date.now() };
}

export function removeAgentDoc(library: AgentLibrary, docId: string): AgentLibrary {
  return { ...library, docs: library.docs.filter((d) => d.id !== docId), updatedAt: Date.now() };
}

export function libraryFromPackParts(parts: {
  memory?: Array<{ text?: string; kind?: string; pinned?: boolean }>;
  playbook?: Array<{ name?: string; when?: string; steps?: string }>;
  journal?: Array<{ text?: string }>;
  files?: Array<{ path?: string; content?: string }>;
}): AgentLibrary {
  let library = emptyLibrary();
  const embedded = parts.files || [];
  if (embedded.length) {
    for (const file of embedded) {
      const path = String(file?.path || "").trim();
      const folder = folderOf(path);
      const text = String(file?.content || "").trim();
      if (!folder || !text) continue;
      library = upsertAgentDoc(library, {
        folder,
        name: fileTitle(path, folder),
        text,
        pinned: folder === "memory" || folder === "playbook",
      });
    }
    return library;
  }
  for (const item of parts.memory || []) {
    const text = String(item?.text || "").trim();
    if (!text) continue;
    library = upsertAgentDoc(library, {
      folder: "memory",
      name: text.slice(0, 24),
      text,
      pinned: true,
    });
  }
  for (const step of parts.playbook || []) {
    const steps = String(step?.steps || "").trim();
    if (!steps) continue;
    const title = String(step?.name || "做法").trim();
    const when = String(step?.when || "").trim();
    library = upsertAgentDoc(library, {
      folder: "playbook",
      name: title,
      text: when ? `# ${title}\n\n何时：${when}\n\n${steps}` : steps,
      pinned: true,
    });
  }
  for (const item of parts.journal || []) {
    const text = String(item?.text || "").trim();
    if (!text) continue;
    library = upsertAgentDoc(library, { folder: "journal", name: "记录", text, pinned: false });
  }
  return library;
}

export function packFilesFromLibrary(library: AgentLibrary): Array<{ path: string; content: string }> {
  return library.docs.map((doc) => ({ path: `${doc.folder}/${doc.name}`, content: doc.text }));
}

export function formatLibraryForPrompt(library: AgentLibrary, dossier: string): string {
  if (!library.docs.length) return "";
  const lines = [
    `【资料目录】${dossier}`,
    "下面是这个智能体自己的目录。置顶文档给了摘要；需要全文时读取对应文件。",
  ];
  let budget = 3600;
  for (const folder of AGENT_FOLDERS) {
    const docs = library.docs.filter((d) => d.folder === folder);
    if (!docs.length) continue;
    lines.push(`${folder}/`);
    for (const doc of docs) {
      const path = `${folder}/${doc.name}`;
      lines.push(`- ${path}${doc.pinned ? "（置顶）" : ""}`);
      if (!doc.pinned || budget <= 0) continue;
      const excerpt = doc.text.slice(0, 800);
      budget -= excerpt.length;
      lines.push(excerpt);
    }
  }
  return lines.join("\n") + "\n";
}
