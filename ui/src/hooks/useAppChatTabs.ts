/** Chat tab + workspace forget helpers for App. */
import { useEffect, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import { sameFolder, tabWorkspaceKey } from "../appWorkspaceKeys";
import { loadOpenTabs, saveOpenTabs, type ChatTabRef } from "../chatTabsPersist";
import type { WorkspaceItem } from "../api";

export type AppChatTabsDeps = {
  openTabs: ChatTabRef[];
  setOpenTabs: Dispatch<SetStateAction<ChatTabRef[]>>;
  activeWs: { path: string; name?: string; id?: string } | null | undefined;
  setActiveWs: Dispatch<SetStateAction<any>>;
  desiredWsRef: MutableRefObject<string>;
  sessionId: string | null | undefined;
  sessions: any[];
  setSessions: Dispatch<SetStateAction<any[]>>;
  historySessions: Array<{ id: string; workspace?: string; workspace_id?: string; workspace_name?: string }>;
  workspaces: WorkspaceItem[];
  chat: { runningSessionIds: string[]; reconcileRunningSessions?: (sessions: any[]) => void };
  busy: boolean;
  actions: {
    openSession: (id: string, opts?: { workspacePath?: string }) => void | Promise<void>;
    newChat: () => void | Promise<void>;
    removeWorkspaceEntry: (path: string) => void | Promise<void>;
  };
  session: { cachedSessions: (path: string, id?: string) => any[] | null | undefined };
};

export function useAppChatTabs(deps: AppChatTabsDeps) {
  const {
    openTabs,
    setOpenTabs,
    activeWs,
    setActiveWs,
    desiredWsRef,
    sessionId,
    setSessions,
    historySessions,
    workspaces,
    chat,
    busy,
    actions,
    session,
  } = deps;

  function selectChatTab(id: string) {
    // Restore the tab's workspace immediately so the file explorer does not
    // keep showing the previous chat's folder while fetchSession is in flight.
    const tab = openTabs.find((t) => t.id === id);
    if (tab?.workspace) {
      desiredWsRef.current = tab.workspace;
      if (!sameFolder(tab.workspace, activeWs?.path)) {
        setSessions(session.cachedSessions(tab.workspace, tab.workspaceId) ?? []);
      }
      setActiveWs({
        path: tab.workspace,
      name: tab.workspaceName || tab.workspace,
        id: tab.workspaceId,
      });
    }
    void actions.openSession(id, { workspacePath: tab?.workspace || activeWs?.path || "" });
  }

  /**
   * Remove a workspace from the recent list AND close any chat tabs still
   * pinned to it, so it fully disappears everywhere (settings, hub row,
   * chat tab strip) — not just from the "recent folders" list.
   */
  function forgetWorkspaceEverywhere(path: string) {
    const targetId = workspaces.find((w) => w.path === path)?.id;
    const key = targetId || path;
    const closing = openTabs.filter((t) => tabWorkspaceKey(t) === key);
    if (closing.length) {
      const closingIds = new Set(closing.map((t) => t.id));
      setOpenTabs((prev) => prev.filter((t) => !closingIds.has(t.id)));
      if (sessionId && closingIds.has(sessionId)) {
        const remaining = openTabs.filter((t) => !closingIds.has(t.id));
        if (remaining.length) selectChatTab(remaining[0].id);
        else void actions.newChat();
      }
    }
    void actions.removeWorkspaceEntry(path);
  }

  // Auto-surface any session that is actually running server-side, even if
  // the user never explicitly "opened" it as a tab (e.g. it kept going in
  // the background while they were looking at a different workspace).
  useEffect(() => {
    const runningIds = new Set(chat.runningSessionIds);
    if (sessionId) runningIds.add(sessionId);
    if (runningIds.size === 0) return;
    setOpenTabs((prev) => {
      const known = new Set(prev.map((t) => t.id));
      const additions: ChatTabRef[] = [];
      for (const id of runningIds) {
        if (known.has(id)) continue;
        const hit = historySessions.find((s) => s.id === id);
        additions.push({
          id,
          workspace: hit?.workspace || (id === sessionId ? activeWs?.path || "" : ""),
          workspaceId: hit?.workspace_id || (id === sessionId ? activeWs?.id : undefined),
          workspaceName: hit?.workspace_name || (id === sessionId ? activeWs?.name || "" : ""),
        });
      }
      if (!additions.length) return prev;
      return [...prev, ...additions].slice(0, 16);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chat.runningSessionIds, sessionId]);

  useEffect(() => {
    saveOpenTabs(openTabs);
  }, [openTabs]);

  // Keep the active tab's workspace stamp in sync with the session we just
  // loaded (or the hub pick), so switching away and back restores the right folder.
  useEffect(() => {
    if (!sessionId || !activeWs?.path) return;
    setOpenTabs((prev) => {
      const hit = prev.find((t) => t.id === sessionId);
      if (
        hit &&
        hit.workspace === activeWs.path &&
        hit.workspaceId === activeWs.id &&
        hit.workspaceName === (activeWs.name || hit.workspaceName)
      ) {
        return prev;
      }
      if (hit) {
        return prev.map((t) =>
          t.id === sessionId
            ? {
                ...t,
                workspace: activeWs.path,
                workspaceId: activeWs.id,
                workspaceName: activeWs.name || t.workspaceName,
              }
            : t,
        );
      }
      return [
        ...prev,
        {
          id: sessionId,
          workspace: activeWs.path,
          workspaceId: activeWs.id,
          workspaceName: activeWs.name || "",
        },
      ].slice(0, 16);
    });
  }, [sessionId, activeWs?.path, activeWs?.id, activeWs?.name, setOpenTabs]);

  const openTabWorkspaces = openTabs
    .filter((tab) => tab.workspace)
    .map((tab) => ({
      path: tab.workspace,
      name: tab.workspaceName || tab.workspace,
      running: chat.runningSessionIds.includes(tab.id) || Boolean(busy && tab.id === sessionId),
    }));

  return { selectChatTab, forgetWorkspaceEverywhere, openTabWorkspaces };
}

export { loadOpenTabs, saveOpenTabs };
