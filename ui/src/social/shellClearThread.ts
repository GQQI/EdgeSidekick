/** clearThread factory for SocialShell. */
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { AgentLiveState } from "./agentLive";
import {
  clearDmThreadOnly,
  clearGroupThreadAndMemories,
  dmKey,
  getDmActiveSession,
  groupKey,
  saveSocialStore,
} from "./store";
import { isWorkbenchLinkedAgent } from "./workbenchBridge";
import type { SocialStore, SocialThreadKey } from "./types";

export type ClearThreadDeps = {
  clearEpochRef: MutableRefObject<Record<string, number>>;
  setClearTick: Dispatch<SetStateAction<number>>;
  setBrowserCard: Dispatch<SetStateAction<any>>;
  abortByThreadRef: MutableRefObject<Record<string, AbortController>>;
  setBusyThreads: Dispatch<SetStateAction<Record<string, boolean>>>;
  setStore: Dispatch<SetStateAction<SocialStore>>;
  patchStore: (fn: (s: SocialStore) => SocialStore) => void;
  setCtx: Dispatch<SetStateAction<{ tokens: number; limit: number }>>;
  setCtxByAgent: Dispatch<SetStateAction<Record<string, { tokens: number; limit: number; windowLimit?: number }>>>;
  setAgentLive: Dispatch<SetStateAction<Record<string, AgentLiveState>>>;
  leadHydrateStampRef: MutableRefObject<string>;
  onWorkbenchClear?: () => void | Promise<void>;
  onToast: (msg: string) => void;
  t: (key: any, ...args: string[]) => string;
};

export function makeClearThread(deps: ClearThreadDeps) {
  const {
    clearEpochRef,
    setClearTick,
    setBrowserCard,
    abortByThreadRef,
    setBusyThreads,
    setStore,
    patchStore,
    setCtx,
    setCtxByAgent,
    setAgentLive,
    leadHydrateStampRef,
    onWorkbenchClear,
    onToast,
    t,
  } = deps;

  const clearThread = (key: SocialThreadKey) => {
    // Bump epoch first so any in-flight paint's setStore updater refuses to rewrite.
    clearEpochRef.current[key] = (clearEpochRef.current[key] || 0) + 1;
    setClearTick((n) => n + 1);
    // Drop the browser preview bubble if it belongs to the deleted thread.
    setBrowserCard((c: any) => (c && c.threadKey === key ? null : c));
    // Stop in-flight social runs so their paint/finally cannot resurrect bubbles.
    try {
      abortByThreadRef.current[key]?.abort();
    } catch {}
    delete abortByThreadRef.current[key];
    setBusyThreads((prev) => {
      if (!prev[key]) return prev;
      const n = { ...prev };
      delete n[key];
      return n;
    });

    if (key.startsWith("dm:")) {
      const parsed = key.slice(3);
      const colon = parsed.indexOf(":");
      const agentId = colon >= 0 ? parsed.slice(0, colon) : parsed;
      const epochAtClear = clearEpochRef.current[key] || 0;
      setStore((prev) => {
        if ((clearEpochRef.current[key] || 0) !== epochAtClear) return prev;
        const next = clearDmThreadOnly(prev, agentId);
        // Ensure the active thread key is empty of chat bubbles (notice-only).
        const sid = getDmActiveSession(next, agentId);
        const dk = dmKey(agentId, sid);
        const notice = (next.threads[dk] || []).filter((m) => m.role === "system").slice(-1);
        next.threads = { ...next.threads, [dk]: notice };
        // Also wipe legacy key forms if present
        if (dk !== key) next.threads[key] = notice;
        // Wipe bare dm:agentId if sessions differ
        const bare = `dm:${agentId}` as SocialThreadKey;
        if (bare !== dk && bare !== key) next.threads[bare] = notice;
        saveSocialStore(next);
        return next;
      });
      setCtx({ tokens: 0, limit: 48000 });
      setCtxByAgent((prev) => {
        const n = { ...prev };
        delete n[agentId];
        return n;
      });
      setAgentLive((prev) => {
        const n = { ...prev };
        delete n[agentId];
        return n;
      });
      if (isWorkbenchLinkedAgent(agentId)) {
        leadHydrateStampRef.current = "";
        void Promise.resolve(onWorkbenchClear?.()).finally(() => onToast(t("socialClearDmToast")));
      } else {
        onToast(t("socialClearDmToast"));
      }
      return;
    }
    if (key.startsWith("group:")) {
      const gid = key.slice("group:".length);
      const epochAtClear = clearEpochRef.current[key] || 0;
      setStore((prev) => {
        // Drop racing writes that still see the old epoch.
        if ((clearEpochRef.current[key] || 0) !== epochAtClear) return prev;
        const next = clearGroupThreadAndMemories(prev, gid);
        const gk = groupKey(gid);
        const notice = (next.threads[gk] || []).filter((m) => m.role === "system").slice(-1);
        // Keep only the clear notice — never leave agent bubbles behind.
        next.threads = { ...next.threads, [gk]: notice, [key]: notice };
        saveSocialStore(next);
        return next;
      });
      setCtx({ tokens: 0, limit: 48000 });
      setCtxByAgent({});
      setAgentLive({});
      // Late stream budget events can land after abort; re-clear on next tick.
      const epochAtClear2 = epochAtClear;
      const gk = key;
      queueMicrotask(() => {
        if ((clearEpochRef.current[gk] || 0) !== epochAtClear2) return;
        setCtx({ tokens: 0, limit: 48000 });
        setCtxByAgent({});
        setAgentLive({});
      });
      onToast(t("socialClearGroupToast"));
      return;
    }
    patchStore((s) => {
      s.threads[key] = [];
      return s;
    });
    setCtx({ tokens: 0, limit: 48000 });
    onToast(t("socialThreadCleared"));
  };

  return clearThread;
}
