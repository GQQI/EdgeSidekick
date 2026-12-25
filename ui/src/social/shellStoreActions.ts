/** Store mutation helpers for SocialShell (folders, fields, announcements). */
import { uid } from "./store";
import type { SocialAgent, SocialGroup } from "./types";

export function makeFolderActions(opts: {
  folderDraft: string;
  setFolderDraft: (v: string) => void;
  setFolderCreateOpen: (v: boolean) => void;
  setHomeFolderFilter: (v: string) => void;
  homeFolderFilter: string;
  folders: Array<{ id: string; name: string }>;
  patchStore: (fn: (s: any) => any) => void;
  onToast: (msg: string) => void;
  t: (...args: any[]) => string;
}) {
  const {
    folderDraft,
    setFolderDraft,
    setFolderCreateOpen,
    setHomeFolderFilter,
    homeFolderFilter,
    folders,
    patchStore,
    onToast,
    t,
  } = opts;
  const createFolder = () => {
    const name = folderDraft.trim();
    if (!name) {
      onToast(t("socialNeedFolderName"));
      return;
    }
    const id = uid("folder");
    patchStore((s) => {
      if (!s.folders) s.folders = [];
      s.folders.push({ id, name, sort: s.folders.length });
      return s;
    });
    setFolderDraft("");
    setFolderCreateOpen(false);
    setHomeFolderFilter("folder:" + id);
    onToast(t("socialFolderCreated", name));
  };
  const deleteFolder = (folderId: string) => {
    const folder = folders.find((f) => f.id === folderId);
    if (!folder) return;
    if (!window.confirm(t("socialDeleteFolderConfirm", folder.name))) return;
    patchStore((s) => {
      s.folders = (s.folders || []).filter((f: any) => f.id !== folderId);
      for (const a of s.agents) {
        if (a.folderId === folderId) a.folderId = "";
      }
      for (const g of s.groups) {
        if (g.folderId === folderId) g.folderId = "";
      }
      return s;
    });
    if (homeFolderFilter === "folder:" + folderId) setHomeFolderFilter("all");
    onToast(t("socialFolderDeleted", folder.name));
  };
  return { createFolder, deleteFolder };
}

export function makeFieldActions(opts: {
  patchStore: (fn: (s: any) => any) => void;
  view: any;
  onAdoptWorkspace?: (path: string) => void;
}) {
  const { patchStore } = opts;
  const updateAgentField = (id: string, patch: Partial<SocialAgent>) => {
    patchStore((s) => {
      const a = s.agents.find((x: any) => x.id === id);
      if (a) {
        Object.assign(a, patch);
        a.workspace = "";
      }
      return s;
    });
  };
  return { updateAgentField };
}

export function makeAnnouncementActions(opts: {
  patchStore: (fn: (s: any) => any) => void;
  t: (...args: any[]) => string;
}) {
  const { patchStore, t } = opts;
  const addAnnouncement = (groupId: string, title: string, body: string) => {
    if (!title.trim() || !body.trim()) return;
    patchStore((s) => {
      const g = s.groups.find((x: any) => x.id === groupId);
      if (!g) return s;
      const ann = {
        id: uid("ann"),
        title: title.trim(),
        body: body.trim(),
        createdAt: Date.now(),
        authorKind: "user" as const,
        authorName: t("socialYou"),
      };
      g.announcements = [ann, ...(g.announcements || [])];
      return s;
    });
  };
  const dropAnnouncement = (groupId: string, id: string) => {
    patchStore((s) => {
      const g = s.groups.find((x: any) => x.id === groupId);
      if (!g) return s;
      g.announcements = (g.announcements || []).filter((a: any) => a.id !== id);
      return s;
    });
  };
  return { addAnnouncement, dropAnnouncement };
}


export function makeMemberActions(opts: {
  store: { agents: any[]; groups: any[] };
  patchStore: (fn: (s: any) => any) => void;
  view: any;
  setView: (v: any) => void;
  setAgentPanel: (v: any) => void;
  setConfigSheet: (v: any) => void;
  onAdoptWorkspace?: (path: string) => void;
  onToast: (msg: string) => void;
  t: (...args: any[]) => string;
  groupKey: (id: string) => string;
  isGroupMemoryContext: (context: any, groupId: string) => boolean;
}) {
  const {
    store,
    patchStore,
    view,
    setView,
    setAgentPanel,
    setConfigSheet,
    onAdoptWorkspace,
    onToast,
    t,
    groupKey,
    isGroupMemoryContext,
  } = opts;

  const updateGroupField = (
    id: string,
    patch: Partial<any>,
    fieldOpts?: { syncName?: boolean },
  ) => {
    let syncedName: string | null = null;
    patchStore((s) => {
      const g = s.groups.find((x: any) => x.id === id);
      if (!g) return s;
      const oldName = g.name;
      Object.assign(g, patch);
      if (fieldOpts?.syncName && patch.name && patch.name !== oldName) {
        syncedName = patch.name;
        const tagRe = /所属群组[\uFF1A:][^\n]*/;
        const line = "所属群组\uFF1A" + patch.name;
        for (const mid of g.memberIds) {
          const a = s.agents.find((x: any) => x.id === mid);
          if (!a) continue;
          const swap = (v?: string) =>
            (v || "").split(oldName).join(patch.name!).replace(tagRe, line);
          a.persona = swap(a.persona) || a.persona;
          a.blurb = swap(a.blurb) || a.blurb;
          a.duty = swap(a.duty) || a.duty;
          if (!(a.persona || "").includes("所属群组")) {
            a.persona = ((a.persona || "").trim() + "\n" + line).trim();
          }
        }
      }
      return s;
    });
    if (syncedName) onToast(t("socialGroupRenamedSync", syncedName));
    if (patch.workspace && view.kind === "group" && view.groupId === id) {
      onAdoptWorkspace?.(String(patch.workspace));
    }
  };

  const removeAgentFromGroup = (groupId: string, agentId: string) => {
    const g = store.groups.find((x) => x.id === groupId);
    if (!g) return;
    if ((g.memberIds || []).length <= 1) {
      onToast(t("socialNeedMembers"));
      return;
    }
    if (!(g.memberIds || []).includes(agentId)) return;
    patchStore((s) => {
      const gg = s.groups.find((x: any) => x.id === groupId);
      if (!gg) return s;
      gg.memberIds = (gg.memberIds || []).filter((id: string) => id !== agentId);
      const removedDuties = gg.duties;
      if (removedDuties) {
        (["propose", "build", "accept"] as const).forEach((key) => {
          if (removedDuties[key] === agentId) delete removedDuties[key];
        });
      }
      return s;
    });
    onToast(t("socialRemovedFromGroup"));
  };

  const deleteAgent = (agentId: string) => {
    const a = store.agents.find((x) => x.id === agentId);
    if (!a) return;
    if (store.agents.length <= 1) {
      onToast(t("socialNeedOneAgent"));
      return;
    }
    if (!window.confirm(t("socialDeleteAgentConfirm", a.name))) return;
    patchStore((s) => {
      s.agents = s.agents.filter((x: any) => x.id !== agentId);
      for (const g of s.groups) {
        g.memberIds = (g.memberIds || []).filter((id: string) => id !== agentId);
        const leftDuties = g.duties;
        if (leftDuties) {
          (["propose", "build", "accept"] as const).forEach((key) => {
            if (leftDuties[key] === agentId) delete leftDuties[key];
          });
        }
      }
      const nextThreads: typeof s.threads = { ...s.threads };
      for (const key of Object.keys(nextThreads)) {
        if (key === `dm:${agentId}` || key.startsWith(`dm:${agentId}:`)) {
          delete nextThreads[key as keyof typeof nextThreads];
        }
      }
      s.threads = nextThreads;
      if (s.agentMemories) {
        const mem = { ...s.agentMemories };
        delete mem[agentId];
        s.agentMemories = mem;
      }
      if (s.dmActiveSession) {
        const dm = { ...s.dmActiveSession };
        delete dm[agentId];
        s.dmActiveSession = dm;
      }
      if (s.dmSessionMode) {
        const mode = { ...s.dmSessionMode };
        delete mode[agentId];
        s.dmSessionMode = mode;
      }
      return s;
    });
    setAgentPanel(null);
    setConfigSheet(null);
    if (view.kind === "dm" && view.agentId === agentId) {
      setView({ kind: "home" });
    } else if (view.kind === "editAgent" && view.agentId === agentId) {
      setView({ kind: "home" });
    }
    onToast(t("socialAgentDeleted", a.name));
  };

  const deleteGroup = (groupId: string) => {
    const g = store.groups.find((x) => x.id === groupId);
    if (!g) return;
    if (!window.confirm(t("socialDeleteGroupConfirm", g.name))) return;
    patchStore((s) => {
      s.groups = s.groups.filter((x: any) => x.id !== groupId);
      const nextThreads = { ...s.threads };
      delete nextThreads[groupKey(groupId)];
      s.threads = nextThreads;
      if (s.boards) {
        const boards = { ...s.boards };
        delete boards[groupId];
        s.boards = boards;
      }
      if (s.agentMemories) {
        const mem = { ...s.agentMemories };
        for (const [aid, note] of Object.entries(mem) as any) {
          const notes = (note.notes || []).filter((n: any) => !isGroupMemoryContext(n.context, groupId));
          if (notes.length !== (note.notes || []).length) {
            mem[aid] = { notes, updatedAt: Date.now() };
          }
        }
        s.agentMemories = mem;
      }
      return s;
    });
    setAgentPanel((panel: any) => (panel?.groupId === groupId ? null : panel));
    setConfigSheet(null);
    if (
      (view.kind === "group" && view.groupId === groupId) ||
      (view.kind === "editGroup" && view.groupId === groupId)
    ) {
      setView({ kind: "home" });
    }
    onToast(t("socialGroupDeleted", g.name));
  };

  return { updateGroupField, removeAgentFromGroup, deleteAgent, deleteGroup };
}
