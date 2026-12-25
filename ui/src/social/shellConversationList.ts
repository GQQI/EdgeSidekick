/** Pure conversation list builder for SocialShell home. */
import { dmKey, groupKey } from "./store";
import type { SocialAgent, SocialFolder, SocialGroup, SocialChatMsg } from "./types";

export type ConversationRow =
  | {
      kind: "group";
      id: string;
      pinned?: boolean;
      sort?: number;
      name: string;
      at: number;
      preview: string;
    }
  | {
      kind: "agent";
      id: string;
      pinned?: boolean;
      sort?: number;
      name: string;
      at: number;
      preview: string;
    };

/** First meaningful line of a message, with block Markdown markers removed. */
function previewLine(text: string | undefined): string {
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) continue;
    if (/^```/.test(line)) continue;
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) continue;
    return line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^>\s?/, "")
      .replace(/^[-*+]\s+/, "")
      .replace(/^\d+[.)]\s+/, "")
      .trim();
  }
  return "";
}

export function buildConversationList(opts: {
  groups: SocialGroup[];
  agents: SocialAgent[];
  folders: SocialFolder[];
  threads: Record<string, SocialChatMsg[]>;
  homeSearch: string;
  homeFolderFilter: string;
  t: (...args: any[]) => string;
}): ConversationRow[] {
  const { groups, agents, folders, threads, homeSearch, homeFolderFilter, t } = opts;
  const q = homeSearch.trim().toLowerCase();
  const folderMatch = (folderId?: string) => {
    if (homeFolderFilter === "all") return true;
    if (homeFolderFilter === "none") return !folderId;
    if (homeFolderFilter.startsWith("folder:")) return folderId === homeFolderFilter.slice(7);
    return true;
  };
  const rows: ConversationRow[] = [];
  for (const g of groups) {
    if (!folderMatch(g.folderId)) continue;
    const hay = [g.name, g.remark, g.location, g.topic, folders.find((f) => f.id === g.folderId)?.name]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    if (q && !hay.includes(q)) continue;
    const thr = threads[groupKey(g.id)] || [];
    const last = thr[thr.length - 1];
    const preview = previewLine(last?.text).slice(0, 120);
    rows.push({
      kind: "group",
      id: g.id,
      pinned: g.pinned,
      sort: g.sort,
      name: g.name,
      at: last?.at || 0,
      preview,
    });
  }
  for (const a of agents) {
    if (!folderMatch(a.folderId)) continue;
    const hay = [
      a.name,
      a.remark,
      a.location,
      a.title,
      a.duty,
      a.blurb,
      folders.find((f) => f.id === a.folderId)?.name,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    if (q && !hay.includes(q)) continue;
    const thr = threads[dmKey(a.id)] || [];
    const last = thr[thr.length - 1];
    const preview = previewLine(last?.text).slice(0, 120);
    rows.push({
      kind: "agent",
      id: a.id,
      pinned: a.pinned,
      sort: a.sort,
      name: a.name,
      at: last?.at || 0,
      preview,
    });
  }
  rows.sort(
    (a, b) =>
      Number(!!b.pinned) - Number(!!a.pinned) ||
      (b.at || 0) - (a.at || 0) ||
      (a.sort ?? 0) - (b.sort ?? 0) ||
      a.name.localeCompare(b.name),
  );
  return rows;
}
