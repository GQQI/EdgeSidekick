/** Types for social send / multi-agent turn loops. */
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { MsgKey } from "../i18n";
import type { AgentLiveState } from "./agentLive";
import type { SocialAgent, SocialChatMsg, SocialGroup, SocialStore, SocialThreadKey } from "./types";
import type { SocialAttachment, View } from "./shellTypes";

  export type SocialSendSlot = {
    id: string;
    agent: import("./types").SocialAgent;
    text: string;
    streaming: boolean;
    silent?: boolean;
    decided?: boolean;
    /** Group optional: only true after DECISION:reply — gates bubble paint. */
    replyConfirmed?: boolean;
    reasoning?: string;
    reasoningStreaming?: boolean;
    /** Current lifecycle stage for status UI; independent from whether a bubble is visible. */
    stage: "reading" | "deciding" | "queued" | "executing" | "done" | "error";
    /** Live browser preview attached to this agent's bubble. */
    browserUrl?: string;
    browserBusy?: boolean;
  };

export type SocialSendHost = {
  t: (key: MsgKey, ...args: string[]) => string;
  sessionId: string | null;
  onSessionId: (id: string | null) => void;
  onToast: (msg: string) => void;
  onOpenBrowserUrl?: (url: string) => void;
  store: SocialStore;
  setStore: Dispatch<SetStateAction<SocialStore>>;
  patchStore: (fn: (s: SocialStore) => SocialStore) => void;
  view: View;
  input: string;
  setInput: (v: string) => void;
  attachments: SocialAttachment[];
  setAttachments: Dispatch<SetStateAction<SocialAttachment[]>>;
  quote: string | null;
  setQuote: (v: string | null) => void;
  setMentionOpen: (v: boolean) => void;
  setBusyThreads: Dispatch<SetStateAction<Record<string, boolean>>>;
  setAgentLive: Dispatch<SetStateAction<Record<string, AgentLiveState>>>;
  setCtx: Dispatch<SetStateAction<{ tokens: number; limit: number }>>;
  setCtxByAgent: Dispatch<SetStateAction<Record<string, { tokens: number; limit: number; windowLimit?: number }>>>;
  setBrowserCard: Dispatch<SetStateAction<any>>;
  setThreadMessages: (key: SocialThreadKey, msgs: SocialChatMsg[]) => void;
  agents: SocialAgent[];
  groups: SocialGroup[];
  activeAgent: SocialAgent | null | undefined;
  activeGroup: SocialGroup | null | undefined;
  groupMembers: (g: SocialGroup) => SocialAgent[];
  chatWorkspacePath: string | null;
  threadKey: SocialThreadKey | null;
  threadBusy: boolean;
  messages: SocialChatMsg[];
  abortByThreadRef: MutableRefObject<Record<string, AbortController>>;
  browserHoldRef: MutableRefObject<boolean>;
  browserUserClosedRef: MutableRefObject<boolean>;
  busyThreadsRef: MutableRefObject<Record<string, boolean>>;
  clearEpochRef: MutableRefObject<Record<string, number>>;
  threadKeyRef: MutableRefObject<SocialThreadKey | null>;
  threadScrollerRef: MutableRefObject<HTMLDivElement | null>;
  workLogsRef: MutableRefObject<Record<string, string[]>>;
  openSocialBrowserSidebar: () => void;
  buildTextWithAttachments: (userText: string) => string;
  rewardNotesFor: (userText: string) => string;
};
