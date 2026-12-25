/** stop-turn factory for SocialShell. */
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { isActiveAgentPhase, type AgentActivityKind, type AgentLiveState } from "./agentLive";
import { uid } from "./store";
import type { SocialStore, SocialThreadKey } from "./types";

export type StopDeps = {
  threadKey: SocialThreadKey | null;
  abortByThreadRef: MutableRefObject<Record<string, AbortController>>;
  setBusyThreads: Dispatch<SetStateAction<Record<string, boolean>>>;
  setAgentLive: Dispatch<SetStateAction<Record<string, AgentLiveState>>>;
  browserUserClosedRef: MutableRefObject<boolean>;
  patchStore: (fn: (s: SocialStore) => SocialStore) => void;
};

export function makeStop(deps: StopDeps) {
  const {
    threadKey,
    abortByThreadRef,
    setBusyThreads,
    setAgentLive,
    browserUserClosedRef,
    patchStore,
  } = deps;

  const stop = () => {
    if (threadKey) {
      try {
        abortByThreadRef.current[threadKey]?.abort();
      } catch {}
      delete abortByThreadRef.current[threadKey];
      setBusyThreads((prev) => {
        const n = { ...prev };
        delete n[threadKey];
        return n;
      });
      // Stop is a terminal UI transition: no member may remain animated after
      // its request was aborted. Keep a short audit state in task details.
      setAgentLive((prev) => {
        const next: typeof prev = {};
        for (const [agentId, live] of Object.entries(prev)) {
          if (!isActiveAgentPhase(live.phase)) {
            next[agentId] = live;
            continue;
          }
          next[agentId] = {
            ...live,
            phase: "done",
            summary: "已停止",
            activity: [
              ...(live.activity || []),
              { id: uid("activity"), kind: "done" as AgentActivityKind, detail: "用户停止了本轮处理", at: Date.now() },
            ].slice(-24),
            updatedAt: Date.now(),
          };
        }
        return next;
      });
    }
    // Stop the turn, but keep the sandbox page so the in-bubble preview
    // (and workbench sidebar) are not left on about:blank / 「已关闭」.
    browserUserClosedRef.current = true;
    if (threadKey) {
      const tk = threadKey;
      patchStore((s) => {
        const rows = s.threads[tk] || [];
        s.threads[tk] = rows.map((msg) =>
          msg.browserUrl ? { ...msg, browserBusy: false } : msg,
        );
        return s;
      });
    }
  };

  return stop;
}
