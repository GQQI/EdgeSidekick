import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useStickToBottom } from "../hooks/useStickToBottom";
import { browserAct, streamChat, uploadFile, truncateSession } from "../api";
import {
  WORKBENCH_LINKED_AGENT_ID,
  hydrateLinkedDmFromSession,
  isWorkbenchLinkedAgent,
} from "./workbenchBridge";
import {
  rememberSocialView,
} from "./workbenchSocialLink";
import { MarkdownView } from "../components/MarkdownView";
import { formatAssistantDisplay } from "../utils/assistantDisplay";
import { stripToolCallMarkup } from "../utils/chatHelpers";
import { SchedulesPanel } from "../components/SchedulesPanel";
import { ThinkingBlock } from "../components/ThinkingBlock";
import { absorbReasoningStream } from "../utils/streamRepeats";
import { IconChat, IconCheck, IconFiles, IconX, IconPaperclip, IconSearch, IconSend,
  IconCalendar,
  IconGlobe,
  IconPin,
  IconTrash,
  IconUser} from "../components/icons";
import { loadLocale, type MsgKey } from "../i18n";
import { buildSocialBackendMessage, extractOwnReply, stripAgentTags } from "./buildPrompt";
import { AgentAvatar, GroupAvatar } from "./avatars";
import { ConversationList } from "./ConversationList";
import { appendRlTransition, applyOutcome, abstractWorkflow, classifySituation, ensureStrategy, strategyHint } from "./strategy";
import {
  buildReplyDecisionPrompt,
  defaultMaxAgentMessages,
  formatPipelineNotice,
  type ExplicitPipeline,
  parseReplyDecision,
  runGroupConversation,
  type ChatLine,
  type JudgeInput,
  type LoopEvent,
  type ReplyInput,
} from "./groupLoop";
import {
  buildGroupBrief,
  normalizeTaskKey,
  isLightweightSocialTurn,
  isCollectiveGreeting,
  isGroupGreeting,
  greetingFallback,
  groupTurnStatusLabel,
  hasUnfinishedActionCommitment,
  isExecutionRequested,
  isAuthorCallback,
  resolveAuthorId,
  isContinuationRequest,
  isScheduleRequest,
  isDirectAnswerTurn,
  isCapabilityQuestion,
  mergeExecutionTasks,
  doneTasksForExecution,
  canRunTasksInParallel,
  dutyScore,
  pickSoloSpeaker,
  planReactionOrder,
  maxReactionTurns,
  buildSpeakJudgePrompt,
  parseSpeakVerdict,
  visibleReplyAfterJudge,
  formatPeerDiscuss,
  tasksClaimedInText,
  isSelfAccept,
  extractNominees,
  formatMsgTime,
  agentsConfirmedUserTaskDone,
  agentAsksForUserInput,
  isPublicHttpUrl,
  msgFingerprint,
  isNearDuplicateBubble,
  workNoteFromTool,
  findHandoffAgentIds,
  findAskedAgentIds,
  discussHasOwner,
  findPendingDiscussIds,
  resolveExecSlots,
  coordinationAsksInText,
  defaultGroupDuties,
  formatGroupDiscussionMessage,
  sharedFileFromToolEvent,
  pickExecSlots,
  copyBubbleText,
} from "./turnLogic";
import {
  applyAgentOutcome,
  emptyBoard,
  commitConsensusFacts,
  autoExtractFacts,
  beginWorkingRound,
  boardProtocolHint,
  bumpWorkingEntry,
  commitRound,
  applyStandingRules,
  formatBoardForPrompt,
  parseAgentDecision,
  parseStandingRules,
  summarizeReply, cleanDisplayText } from "./sharedBoard";
import {
  agentById,
  agentByName,
  dmKey,
  ensureThread,
  groupKey,
  DEFAULT_SKILLS,
  DEFAULT_TOOLS,
  loadSocialStore,
  nextAgentColor,
  parseMentions,
  resolveGroupTurn,
  mentionsEveryone,
  appendAgentMemory,
  formatAgentMemoryForPrompt,
  saveSocialStore,
  uid,
  getGroupBoard,
  setGroupBoard,
  getDmActiveSession,
  setDmActiveSession,
  startFreshDmSession,
  clearDmThreadOnly,
  getDmSessionMode,
  markDmAware,
  setDmSessionMode,
  getDmStreamNonce,
  bumpDmStreamNonce,
  clearGroupThreadAndMemories,
  isGroupMemoryContext,
  getAgentMemory,
  dmMemoryContext} from "./store";
import { exportAgentPack, importAgentPack, parseAgentPack } from "./agentPack";
import { agentDossierPath, emptyLibrary, getAgentLibrary, removeAgentDoc, safeDocName, upsertAgentDoc, type AgentDoc, type AgentFolder } from "./agentLibrary";
import { loadDossierDocs, removeDossierDoc, syncDossierDocs, writeDossierDoc } from "./agentDossierSync";
import { formatSpeakerLabel } from "../utils/assistantDisplay";
import type {
  SocialAgent,
  SocialAnnouncement,
  SocialChatMsg,
  SocialFolder,
  SocialGroup,
  SocialStore,
  SocialThreadKey,
} from "./types";

import type { Props, SocialAttachment, View } from "./shellTypes";
import {
  agentActivityLabel,
  agentLivePhaseLabel,
  isActiveAgentPhase,
  type AgentActivity,
  type AgentActivityKind,
  type AgentLivePhase,
  type AgentLiveState,
} from "./agentLive";
import { AgentForm } from "./AgentForm";
import { GroupForm } from "./GroupForm";
import { AnnComposer } from "./AnnComposer";
import { ConfigSheet } from "./ConfigSheet";
import { SocialHomeView } from "./SocialHomeView";
import { SocialTopBar } from "./SocialTopBar";
import { SocialChatView } from "./SocialChatView";
import { paintSelectHighlight, clearSelectHighlight } from "./chatSelection";
import { createSocialSend } from "./shellSend";
import { buildConversationList } from "./shellConversationList";
import { makeAnnouncementActions, makeFieldActions, makeFolderActions, makeMemberActions } from "./shellStoreActions";
import { makeClearThread } from "./shellClearThread";
import { makeStop } from "./shellStop";
import { buildSocialSendHost } from "./shellSendHost";

export type { SocialView, SocialShellProps, SocialAttachment, View, Props } from "./shellTypes";
export type {
  AgentLivePhase,
  AgentActivityKind,
  AgentActivity,
  AgentLiveState,
} from "./agentLive";
export { isActiveAgentPhase, agentLivePhaseLabel, agentActivityLabel } from "./agentLive";
export { AgentForm } from "./AgentForm";
export { GroupForm } from "./GroupForm";
export { AnnComposer } from "./AnnComposer";
export { ConfigSheet } from "./ConfigSheet";
export { paintSelectHighlight, clearSelectHighlight } from "./chatSelection";

export function SocialShell({
  t,
  sessionId,
  workspacePath,
  workspaces = [],
  onAdoptWorkspace,
  onSessionId,
  onOpenSettings,
  onToast,
  renderCollabTool,
  onWorkbenchReload,
  onWorkbenchClear,
  onOpenWorkbench,
  onOpenBrowserUrl,
  browserOpenNonce,
  browserHeld = false,
  forcedView,
  embedded = false,
}: Props) {
  const [store, setStore] = useState<SocialStore>(() => loadSocialStore());
  const [view, setView] = useState<View>(() => forcedView || { kind: "home" });


  useEffect(() => {
    rememberSocialView(view);
  }, [view]);

  useEffect(() => {
    if (forcedView) setView(forcedView);
  }, [forcedView]);

  /**
   * localStorage stays authoritative, but the user dir may hold documents this
   * browser profile has not seen (cleared cache, second machine). Fill only
   * agents whose local library is still empty, and never overwrite real edits.
   */
  useEffect(() => {
    let cancel = false;
    const missing = (store.agents || []).filter(
      (agent) => !(store.agentLibraries?.[agent.id]?.docs || []).length,
    );
    if (!missing.length) return () => { cancel = true; };
    void (async () => {
      for (const agent of missing) {
        const docs = await loadDossierDocs(agentDossierPath(agent));
        if (cancel || !docs.length) continue;
        patchStore((prev) => {
          if ((prev.agentLibraries?.[agent.id]?.docs || []).length) return prev;
          let lib = emptyLibrary();
          for (const doc of docs) lib = upsertAgentDoc(lib, doc);
          return { ...prev, agentLibraries: { ...(prev.agentLibraries || {}), [agent.id]: lib } };
        });
      }
    })();
    return () => { cancel = true; };
    // Run once per mount: agents created later already have a local library.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<SocialAttachment[]>([]);
  const [attachBusy, setAttachBusy] = useState(false);
  const attachInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const [busyThreads, setBusyThreads] = useState<Record<string, boolean>>({});
  const [agentLive, setAgentLive] = useState<Record<string, AgentLiveState>>({});
  const [quote, setQuote] = useState<string | null>(null);
  const [quoteMenu, setQuoteMenu] = useState<{ x: number; y: number; text: string } | null>(null);
  const selectGesture = useRef({ x: 0, y: 0 });
  useEffect(() => {
    const clearPaint = () => {
      const css = window.CSS as unknown as { highlights?: { delete: (name: string) => void } } | undefined;
      try { css?.highlights?.delete("social-select"); } catch { /* ignore */ }
    };
    const onDown = (ev: PointerEvent) => {
      const el = ev.target as HTMLElement | null;
      if (el?.closest?.(".social-quote-menu")) return;
      selectGesture.current = { x: ev.clientX, y: ev.clientY };
      clearPaint();
      setQuoteMenu(null);
      // A press inside a bubble starts a new selection. Anywhere else dismisses it.
      if (!el?.closest?.(".social-bubble")) {
        try { window.getSelection()?.removeAllRanges(); } catch { /* ignore */ }
      }
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, []);
  const [ctx, setCtx] = useState({ tokens: 0, limit: 48000 });
  const [ctxByAgent, setCtxByAgent] = useState<Record<string, { tokens: number; limit: number; windowLimit?: number }>>({});
  const [homeSearch, setHomeSearch] = useState("");
  /** all | none | folder:<id> */
  const [homeFolderFilter, setHomeFolderFilter] = useState<string>("all");
  const [folderDraft, setFolderDraft] = useState("");
  const [folderCreateOpen, setFolderCreateOpen] = useState(false);
  const [createMenuOpen, setCreateMenuOpen] = useState(false);
  const [createWizard, setCreateWizard] = useState<null | "group" | "agent">(null);
  const [configSheet, setConfigSheet] = useState<
    null | { kind: "agent"; id: string } | { kind: "group"; id: string }
  >(null);
  const [mentionOpen, setMentionOpen] = useState(false);
  const [mentionFilter, setMentionFilter] = useState("");
  const [shareCollapsed, setShareCollapsed] = useState(() => {
    try { return localStorage.getItem("sidekick.social.shareCollapsed") === "1"; } catch { return false; }
  });
  useEffect(() => {
    try { localStorage.setItem("sidekick.social.shareCollapsed", shareCollapsed ? "1" : "0"); } catch { /* ignore */ }
  }, [shareCollapsed]);
  const [shareTab, setShareTab] = useState<"ann" | "members" | "search" | "files" | "schedule" | "browser">("files");
  const [scheduleRefresh, setScheduleRefresh] = useState(0);

  const browserHoldRef = useRef(false);
  /** User dismissed the browser this turn — don't auto-reopen on later tool_start. */
  const browserUserClosedRef = useRef(false);
  /**
   * Tracks the agent-opened page for the left share-pane browser tab
   * (same BrowserPanel mount as workbench, via renderCollabTool("browser")).
   */
  const [browserCard, setBrowserCard] = useState<{
    url: string;
    threadKey: string;
    agent?: { name: string; color: string; avatar?: string };
  } | null>(null);

  const openSocialBrowserSidebar = useCallback(() => {
    setShareCollapsed(false);
    setShareTab("browser");
  }, []);

  // App-driven sandbox open (settings confirm, etc.) — mirror workbench by
  // revealing the left share pane browser tab so BrowserPanel can mount.
  useEffect(() => {
    if (!browserOpenNonce) return;
    openSocialBrowserSidebar();
  }, [browserOpenNonce, openSocialBrowserSidebar]);

  // Desktop: the live browser is a native BrowserView painted ABOVE the DOM.
  // When the fullscreen sheet closes, the mini preview card re-attaches the
  // SAME view at its own (small) bounds — so only hide when no live card
  // exists. The card-aware hide effect lives below the `messages` decl.
  // Leaving the social shell (e.g. switching to the workbench) must not leak
  // the floating view either — regardless of whether it was shown by the
  // fullscreen sheet or by the mini preview card.
  const [agentPanel, setAgentPanel] = useState<{ agentId: string; groupId?: string } | null>(null);
  const [agentPanelTab, setAgentPanelTab] = useState<"actions" | "tasks">("actions");
  const [listPage, setListPage] = useState(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const threadScrollerRef = useRef<HTMLDivElement | null>(null);
  const abortByThreadRef = useRef<Record<string, AbortController>>({});
  const leadHydrateStampRef = useRef("");
  /** Tracks focused social thread so background group turns cannot steal the browser UI. */
  const threadKeyRef = useRef<SocialThreadKey | null>(null);
  const workLogsRef = useRef<Record<string, string[]>>(store.workLogs || {});
  const busyThreadsRef = useRef<Record<string, boolean>>({});
  /** Bumped on clearThread so in-flight send paint/finally cannot rewrite cleared bubbles. */
  const clearEpochRef = useRef<Record<string, number>>({});
  /** Remount message list after clear so ghost bubbles cannot linger in the DOM. */
  const [clearTick, setClearTick] = useState(0);

  // Transient loaders are never durable conversation state. A crash, reload,
  // or a closed desktop window must not resurrect an old “处理中” indicator
  // from local storage on the next launch.
  useEffect(() => {
    setBusyThreads({});
    setAgentLive({});
    setStore((prev) => {
      let changed = false;
      const next = structuredClone(prev);
      for (const [key, rows] of Object.entries(next.threads)) {
        const cleaned = rows
          .filter((row) => {
            const transientSystem = row.role === "system" && (row.readingStatus || Boolean((row as any).collaboration));
            if (transientSystem) changed = true;
            return !transientSystem;
          })
          .map((row) => {
            if (!row.streaming && !row.reading && !row.reasoningStreaming) return row;
            changed = true;
            return { ...row, streaming: false, reading: false, reasoningStreaming: false };
          });
        next.threads[key] = cleaned;
      }
      if (changed) saveSocialStore(next);
      return changed ? next : prev;
    });

    const abortAll = () => {
      for (const controller of Object.values(abortByThreadRef.current)) {
        try { controller.abort(); } catch {}
      }
      abortByThreadRef.current = {};
    };
    window.addEventListener("pagehide", abortAll);
    return () => {
      window.removeEventListener("pagehide", abortAll);
      abortAll();
    };
  }, []);


  const patchStore = useCallback(
    (fn: (s: SocialStore) => SocialStore) => {
      setStore((prev) => {
        const next = fn(structuredClone(prev));
        saveSocialStore(next);
        return next;
      });
    },
    [],
  );

  // Scheduled runs stream on the workbench session. Mirror tokens into the linked DM.
  useEffect(() => {
    const bubble = { id: "" };
    const onEv = (e: Event) => {
      const ev = (e as CustomEvent<{ type?: string; ts?: number; data?: Record<string, unknown> }>).detail;
      if (!ev || !sessionId) return;
      const sid = String(ev.data?.session_id || "");
      if (sid !== sessionId) return;
      const key = dmKey(WORKBENCH_LINKED_AGENT_ID, sid);
      const taskId = String(ev.data?.task_id || "task");
      if (ev.type === "schedule_trigger" && String(ev.data?.event || "") === "started") {
        const stamp = Math.floor(Number(ev.ts || Date.now()));
        bubble.id = `sched-live-${taskId}-${stamp}`;
        const title = String(ev.data?.title || "").trim();
        patchStore((s) => {
          const agent = s.agents.find((a) => a.id === WORKBENCH_LINKED_AGENT_ID);
          const rows = s.threads[key] || [];
          s.threads[key] = [
            ...rows,
            {
              id: `sched-note-${taskId}-${stamp}`,
              role: "system",
              text: `定时任务 · ${title}`,
              at: Date.now(),
            },
            {
              id: bubble.id,
              role: "agent",
              agentId: WORKBENCH_LINKED_AGENT_ID,
              agentName: agent?.name || "助手",
              text: "",
              streaming: true,
              at: Date.now(),
            },
          ];
          return s;
        });
        return;
      }
      if (ev.type === "assistant_delta") {
        const chunk = String(ev.data?.chunk ?? "");
        const reset = Boolean(ev.data?.reset);
        const discard = Boolean(ev.data?.discard);
        if (!bubble.id) bubble.id = `sched-live-${sid}`;
        patchStore((s) => {
          const rows = [...(s.threads[key] || [])];
          let idx = rows.findIndex((m) => m.id === bubble.id);
          if (idx < 0) {
            const agent = s.agents.find((a) => a.id === WORKBENCH_LINKED_AGENT_ID);
            rows.push({
              id: bubble.id,
              role: "agent",
              agentId: WORKBENCH_LINKED_AGENT_ID,
              agentName: agent?.name || "助手",
              text: "",
              streaming: true,
              at: Date.now(),
            });
            idx = rows.length - 1;
          }
          const cur = rows[idx];
          if (discard) {
            rows[idx] = { ...cur, text: "", streaming: true };
          } else {
            rows[idx] = { ...cur, text: reset ? chunk : `${cur.text || ""}${chunk}`, streaming: true };
          }
          s.threads[key] = rows;
          return s;
        });
        return;
      }
      if (ev.type === "final") {
        const text = String(ev.data?.text || "");
        const id = bubble.id;
        bubble.id = "";
        if (!id) return;
        patchStore((s) => {
          s.threads[key] = (s.threads[key] || []).map((m) =>
            m.id === id ? { ...m, streaming: false, text: (m.text || "").trim() ? m.text : text } : m,
          );
          return s;
        });
      }
    };
    window.addEventListener("sidekick-schedule-event", onEv);
    return () => window.removeEventListener("sidekick-schedule-event", onEv);
  }, [sessionId, patchStore]);

  useEffect(() => {
    const bump = () => setScheduleRefresh((n) => n + 1);
    window.addEventListener("sidekick-schedule", bump);
    return () => window.removeEventListener("sidekick-schedule", bump);
  }, []);

  const agents = store.agents;
  const groups = store.groups;
  const folders: SocialFolder[] = store.folders || [];
  const sortedGroups = useMemo(
    () =>
      [...groups].sort(
        (a, b) =>
          Number(b.pinned) - Number(a.pinned) ||
          (a.sort ?? 0) - (b.sort ?? 0) ||
          a.name.localeCompare(b.name),
      ),
    [groups],
  );
  const sortedAgents = useMemo(
    () =>
      [...agents].sort(
        (a, b) =>
          Number(b.pinned) - Number(a.pinned) ||
          (a.sort ?? 0) - (b.sort ?? 0) ||
          a.name.localeCompare(b.name),
      ),
    [agents],
  );

  useEffect(() => {
    setListPage(0);
  }, [homeSearch, homeFolderFilter]);

  const conversationList = useMemo(
    () =>
      buildConversationList({
        groups,
        agents,
        folders,
        threads: store.threads,
        homeSearch,
        homeFolderFilter,
        t,
      }),
    [groups, agents, folders, store.threads, homeSearch, homeFolderFilter, t],
  );

  const LIST_PAGE_SIZE = 10;
  const listPageCount = Math.max(1, Math.ceil(conversationList.length / LIST_PAGE_SIZE));
  const safeListPage = Math.min(listPage, listPageCount - 1);
  const pagedConversationList = useMemo(
    () => conversationList.slice(safeListPage * LIST_PAGE_SIZE, (safeListPage + 1) * LIST_PAGE_SIZE),
    [conversationList, safeListPage],
  );

  const activeGroup = useMemo(() => {
    if (view.kind === "group") return groups.find((g) => g.id === view.groupId) || null;
    if (view.kind === "dm" && view.fromGroupId)
      return groups.find((g) => g.id === view.fromGroupId) || null;
    return null;
  }, [view, groups]);

  const activeAgent = useMemo(() => {
    if (view.kind === "dm") return agentById(agents, view.agentId) || null;
    return null;
  }, [view, agents]);

  const foldersSorted = useMemo(
    () => [...folders].sort((a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.name.localeCompare(b.name)),
    [folders],
  );

  /** Groups may pin a workspace. Agents follow whichever workspace is open. */
  const boundWorkspace = useMemo(() => {
    if (view.kind === "group") return (activeGroup?.workspace || "").trim();
    return "";
  }, [view, activeGroup?.workspace]);

  const chatWorkspacePath = boundWorkspace || workspacePath || null;

  const bindWorkspaceToCurrent = useCallback(
    (path: string) => {
      const clean = String(path || "").trim();
      if (!clean) return;
      if (view.kind === "dm") {
        onAdoptWorkspace?.(clean);
        return;
      }
      if (view.kind === "group") {
        patchStore((s) => {
          const g = s.groups.find((x) => x.id === view.groupId);
          if (g) g.workspace = clean;
          return s;
        });
      }
      onAdoptWorkspace?.(clean);
    },
    [view, patchStore, onAdoptWorkspace],
  );

  const focusChatId =
    view.kind === "dm" ? view.agentId : view.kind === "group" ? view.groupId : "";
  // When entering a chat that has its own workspace, soft-adopt it for the file pane.
  useEffect(() => {
    if (view.kind !== "dm" && view.kind !== "group") return;
    if (!boundWorkspace) return;
    if (boundWorkspace === (workspacePath || "")) return;
    onAdoptWorkspace?.(boundWorkspace);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only re-adopt when the focused chat or its binding changes
  }, [view.kind, focusChatId, boundWorkspace]);

  // Hub / explorer workspace switches while in social: bind only this chat.
  useEffect(() => {
    const onBind = (ev: Event) => {
      const path = String((ev as CustomEvent<{ path?: string }>).detail?.path || "").trim();
      if (!path) return;
      if (view.kind === "dm" || view.kind === "group") {
        bindWorkspaceToCurrent(path);
      } else {
        onAdoptWorkspace?.(path);
      }
    };
    window.addEventListener("sidekick-social-bind-workspace", onBind);
    return () => window.removeEventListener("sidekick-social-bind-workspace", onBind);
  }, [view, bindWorkspaceToCurrent, onAdoptWorkspace]);

  const { createFolder, deleteFolder } = makeFolderActions({
    folderDraft,
    setFolderDraft,
    setFolderCreateOpen,
    setHomeFolderFilter,
    homeFolderFilter,
    folders,
    patchStore,
    onToast,
    t,
  });


    const threadKey: SocialThreadKey | null = useMemo(() => {
    if (view.kind === "group") return groupKey(view.groupId);
    if (view.kind === "dm") {
      const sid = getDmActiveSession(store, view.agentId);
      return dmKey(view.agentId, sid);
    }
    return null;
  }, [view, store.dmActiveSession]);

  const threadBusy = threadKey ? !!busyThreads[threadKey] : false;
  threadKeyRef.current = threadKey;
  busyThreadsRef.current = busyThreads;

  // Switching group/DM clears the shared browser so the previous turn cannot keep showing.
  const prevSocialThreadRef = useRef<SocialThreadKey | null>(null);
  useEffect(() => {
    const prev = prevSocialThreadRef.current;
    prevSocialThreadRef.current = threadKey;
    if (prev && threadKey && prev !== threadKey) {
      browserUserClosedRef.current = true;
      setBrowserCard(null);
    }
  }, [threadKey]);

  useEffect(() => {
    if (!threadKey) return;
    setStore((prev) => {
      if (prev.threads[threadKey]?.length) return prev;
      const welcome =
        view.kind === "group"
          ? t("socialGroupWelcome")
          : view.kind === "dm"
            ? t("socialDmWelcome", activeAgent?.name || "")
            : t("socialWelcome");
      const next = structuredClone(prev);
      ensureThread(next, threadKey, welcome);
      saveSocialStore(next);
      return next;
    });
  }, [threadKey, view.kind, activeAgent?.name, t]);

  const messages: SocialChatMsg[] = threadKey ? store.threads[threadKey] || [] : [];
  const lastBubbleSig = messages.length
    ? `${messages[messages.length - 1]?.id}:${String(messages[messages.length - 1]?.text || "").length}`
    : "0";
  useStickToBottom(threadScrollerRef, [messages.length, threadBusy, clearTick], { threshold: 96 });

  // Card-aware hide (desktop): after the fullscreen sheet closes, only hide
  // the native BrowserView when no live preview card exists — the card
  // re-attaches the SAME view at its own (small) bounds, and a blind hide()
  // here would race and override the card's show().

  useEffect(() => {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = Math.min(Math.max(el.scrollHeight, 44), 168) + "px";
  }, [input]);

  const groupMembers = useCallback(
    (g: SocialGroup) => g.memberIds.map((id) => agentById(agents, id)).filter(Boolean) as SocialAgent[],
    [agents],
  );

  const mentionCandidates = useMemo(() => {
    const pool =
      view.kind === "group" && activeGroup
        ? groupMembers(activeGroup)
        : agents;
    const f = mentionFilter.trim().toLowerCase();
    if (!f) return pool;
    return pool.filter(
      (a) =>
        a.name.toLowerCase().includes(f) ||
        a.title.toLowerCase().includes(f) ||
        a.id.toLowerCase().includes(f),
    );
  }, [view, activeGroup, agents, mentionFilter, groupMembers]);

  const onInputChange = (v: string) => {
    setInput(v);
    if (view.kind !== "group") {
      setMentionOpen(false);
      return;
    }
    const m = /(^|\s)@([\w\u4e00-\u9fff]*)$/.exec(v);
    if (m) {
      setMentionOpen(true);
      setMentionFilter(m[2] || "");
    } else {
      setMentionOpen(false);
    }
  };

  const insertMention = (a: SocialAgent) => {
    setInput((prev) => prev.replace(/(^|\s)@([\w\u4e00-\u9fff]*)$/, `$1@${a.name} `));
    setMentionOpen(false);
  };

  const setThreadMessages = (key: SocialThreadKey, msgs: SocialChatMsg[]) => {
    patchStore((s) => {
      s.threads[key] = msgs;
      return s;
    });
  };

  const rewardNotesFor = (userText: string) => strategyHint(store.strategy, userText);

  const rateReply = (key: SocialThreadKey, msgId: string, score: number) => {
    patchStore((s) => {
      const thread = s.threads[key] || [];
      const msg = thread.find((m) => m.id === msgId);
      if (!msg || msg.role !== "agent") return s;
      msg.score = score;
      const idx = thread.indexOf(msg);
      const priorUser = [...thread.slice(0, idx)].reverse().find((m) => m.role === "user");
      const userText = String(priorUser?.text || "");
      const situation = classifySituation(userText);
      const success = score >= 4;
      const reply = String(msg.text || "");
      const workflow = success ? abstractWorkflow(reply) : "";
      s.strategy = applyOutcome(ensureStrategy(s.strategy), situation, success, score, workflow);
      const policy = s.strategy[situation].policy;
      appendRlTransition({
        id: uid("rl"),
        at: Date.now(),
        threadKey: key,
        agentId: msg.agentId || "",
        agentName: msg.agentName || "",
        situation,
        state: { userText },
        action: { reply: String(msg.text || ""), policy },
        reward: score,
        rewardSource: "user_score",
      });
      return s;
    });
  };

  const clearThread = makeClearThread({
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
  });

  const { updateAgentField } = makeFieldActions({
    patchStore,
    view,
    onAdoptWorkspace,
  });


  const { updateGroupField, removeAgentFromGroup, deleteAgent, deleteGroup } = makeMemberActions({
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
  });

  async function addAttachments(files: FileList | null) {
    if (!files || files.length === 0) return;
    setAttachBusy(true);
    try {
      const next = [...attachments];
      for (const file of Array.from(files)) {
        const uploaded = await uploadFile(file, {
          dest: "_uploads/",
          workspace: chatWorkspacePath || undefined,
        });
        const text =
          typeof uploaded.content === "string"
            ? uploaded.content
            : typeof uploaded.preview === "string"
              ? uploaded.preview
              : "";
        next.push({
          id: uid("att"),
          name: uploaded.name || file.name,
          path: uploaded.path,
          kind: String(uploaded.kind || "file"),
          text: text.slice(0, 12000),
          size: uploaded.size ?? file.size,
        });
      }
      setAttachments(next);
      onToast(t("socialAttach"));
    } catch (e) {
      onToast(e instanceof Error ? e.message : t("socialAttachFail"));
    } finally {
      setAttachBusy(false);
      if (attachInputRef.current) attachInputRef.current.value = "";
    }
  }

  function buildTextWithAttachments(userText: string) {
    if (attachments.length === 0) return userText;
    const blocks = attachments.map((a) => {
      const head = `【附件: ${a.name} | ${a.path}】`;
      if (a.text && a.text.trim()) return `${head}\n${a.text}`;
      return `${head}\n${t("attachBinary")}`;
    });
    return `${userText.trim()}\n\n` + blocks.join("\n\n");
  }


  const send = createSocialSend(buildSocialSendHost({
    t,
    sessionId,
    onSessionId,
    onToast,
    onOpenBrowserUrl,
    store,
    setStore,
    patchStore,
    view,
    input,
    setInput,
    attachments,
    setAttachments,
    quote,
    setQuote,
    setMentionOpen,
    setBusyThreads,
    setAgentLive,
    setCtx,
    setCtxByAgent,
    setBrowserCard,
    setThreadMessages,
    agents,
    groups,
    activeAgent,
    activeGroup,
    groupMembers,
    chatWorkspacePath,
    threadKey,
    threadBusy,
    messages,
    abortByThreadRef,
    browserHoldRef,
    browserUserClosedRef,
    busyThreadsRef,
    clearEpochRef,
    threadKeyRef,
    threadScrollerRef,
    workLogsRef,
    openSocialBrowserSidebar,
    buildTextWithAttachments,
    rewardNotesFor,
  }));


  function onChatSelect(e: React.MouseEvent) {
    const target = e.target as HTMLElement | null;
    const gesture = selectGesture.current;
    const dragged = Math.hypot(e.clientX - gesture.x, e.clientY - gesture.y) > 4;
    const picked = dragged || e.detail >= 2;
    if (!picked || target?.closest?.("button, input, textarea")) {
      clearSelectHighlight();
      setQuoteMenu(null);
      return;
    }
    const sel = window.getSelection();
    const text = sel?.toString().trim() || "";
    if (!text || text.length < 2 || !sel || sel.rangeCount < 1) {
      clearSelectHighlight();
      setQuoteMenu(null);
      return;
    }
    paintSelectHighlight(sel.getRangeAt(0).cloneRange());
    setQuoteMenu({ x: e.clientX, y: e.clientY, text: text.slice(0, 2000) });
  }

  function applyQuote(text: string) {
    setQuote(text);
    clearSelectHighlight();
    setQuoteMenu(null);
  }

  const stop = makeStop({
    threadKey,
    abortByThreadRef,
    setBusyThreads,
    setAgentLive,
    browserUserClosedRef,
    patchStore,
  });




    // Read-only workbench timeline for the group share pane.
  // Do NOT depend on `agents` — patchStore structuredClones the store and would retrigger forever.
  const agentsRef = useRef(agents);
  agentsRef.current = agents;
  


  const linkedWorkbenchDm =
    view.kind === "dm" && isWorkbenchLinkedAgent(view.agentId);
  const linkedDmAgentId = view.kind === "dm" ? view.agentId : "";

    // Keep lead-agent DM on the same timeline as the workbench session.
  // Guard with a stamp so structuredClone(agents) cannot retrigger an infinite rewrite loop.
  useEffect(() => {
    if (!linkedWorkbenchDm || !sessionId || !threadKey) {
      if (!linkedWorkbenchDm) leadHydrateStampRef.current = "";
      return;
    }
    const stamp = `${sessionId}::${threadKey}`;
    if (leadHydrateStampRef.current === stamp) return;
    let cancelled = false;
    const list = agentsRef.current;
    const agent =
      agentById(list, linkedDmAgentId) ||
      list.find((a) => a.id === WORKBENCH_LINKED_AGENT_ID);
    if (!agent) return;
    void hydrateLinkedDmFromSession(sessionId, agent)
      .then((msgs) => {
        if (cancelled) return;
        const banner: SocialChatMsg = {
          id: "workbench-sync-banner",
          role: "system",
          text: t("socialWorkbenchSyncBanner"),
          at: 0,
        };
        const nextMsgs = [banner, ...msgs.filter((m) => m.role !== "system")];
        leadHydrateStampRef.current = stamp;
        setThreadMessages(threadKey, nextMsgs);
      })
      .catch((e) => {
        if (!cancelled) onToast(String((e as Error)?.message || e));
      });
    return () => {
      cancelled = true;
    };
  }, [linkedWorkbenchDm, linkedDmAgentId, sessionId, threadKey, t, onToast]);


  const openDm = (agentId: string, fromGroupId?: string) => {
    setShareTab("search");
    // From a group: that group's context only. From the agent list: a private chat
    // with no group roster and no DECISION:silent protocol.
    setStore((prev) => {
      const next = fromGroupId
        ? markDmAware(prev, agentId)
        : setDmSessionMode(prev, agentId, "blank");
      saveSocialStore(next);
      return next;
    });
    setView({ kind: "dm", agentId, fromGroupId });
    setInput("");
  };

  const startFreshDm = () => {
    if (view.kind !== "dm") return;
    if (isWorkbenchLinkedAgent(view.agentId)) {
      onToast(t("socialWorkbenchNoBlankSession"));
      return;
    }
    const agentId = view.agentId;
    const fromGroupId = view.fromGroupId;
    const result = startFreshDmSession(store, agentId);
    setStore(result.store);
    saveSocialStore(result.store);
    setCtx({ tokens: 0, limit: 48000 });
    setCtxByAgent((prev) => {
      const next = { ...prev };
      delete next[agentId];
      return next;
    });
    setView({ kind: "dm", agentId, fromGroupId });
    setInput("");
    onToast(t("socialDmNewSessionToast"));
  };


  const { addAnnouncement, dropAnnouncement } = makeAnnouncementActions({
    patchStore,
    t,
  });

  const saveAgent = (draft: {
    id?: string;
    name: string;
    title: string;
    blurb: string;
    duty: string;
    persona: string;
    remark?: string;
    location?: string;
    folderId?: string;
    avatar?: string;
    boundSkills?: string[];
    libraryDocs?: AgentDoc[];
  }) => {
    const name = draft.name.trim();
    if (!name) {
      onToast(t("socialNeedName"));
      return;
    }
    patchStore((s) => {
      if (draft.id) {
        const a = s.agents.find((x) => x.id === draft.id);
        if (a) {
          a.name = name;
          a.title = draft.title.trim() || a.title;
          a.blurb = draft.blurb.trim() || a.blurb;
          a.duty = draft.duty.trim() || a.duty;
          a.persona = draft.persona.trim() || a.persona;
          a.remark = (draft.remark || "").trim();
          a.location = (draft.location || "").trim();
          a.folderId = (draft.folderId || "").trim();
          a.workspace = "";
          a.boundSkills = [...new Set((draft.boundSkills || []).map((name) => String(name || "").trim()).filter(Boolean))];
          if (draft.avatar !== undefined) a.avatar = draft.avatar;
        }
      } else {
        const id = uid("agent");
        s.agents.push({
          id,
          name,
          title: draft.title.trim() || t("socialAgentDefaultTitle"),
          color: nextAgentColor(s.agents),
          blurb: draft.blurb.trim() || draft.duty.trim().slice(0, 24) || name,
          duty: draft.duty.trim() || draft.blurb.trim() || name,
          persona:
            draft.persona.trim() ||
            `\u4f60\u662f\u667a\u80fd\u4f53\u300c${name}\u300d\uff0c\u804c\u8d23\u662f\uff1a${draft.duty.trim() || draft.blurb.trim() || name}\u3002`,
          skills: [...DEFAULT_SKILLS],
          boundSkills: [...new Set((draft.boundSkills || []).map((name) => String(name || "").trim()).filter(Boolean))],
          tools: [...DEFAULT_TOOLS],
          remark: (draft.remark || "").trim(),
          location: (draft.location || "").trim(),
          folderId: (draft.folderId || "").trim(),
          workspace: "",
          avatar: draft.avatar || "",
        });
        if (draft.libraryDocs?.length) {
          let lib = { docs: [] as AgentDoc[], updatedAt: Date.now() };
          for (const doc of draft.libraryDocs) {
            lib = upsertAgentDoc(lib, doc);
          }
          const created = s.agents[s.agents.length - 1];
          created.dossier = agentDossierPath(created);
          s.agentLibraries = { ...(s.agentLibraries || {}), [id]: lib };
          // Dossiers live in the user data dir, not the workspace.
          void syncDossierDocs(null, created.dossier, lib.docs, created.persona).catch(() => undefined);
        }
        // Only join the group the user is currently viewing.
        // Never fall back to groups[0] — that wrongly lists new agents in old groups.
        if (view.kind === "group") {
          const target = s.groups.find((g) => g.id === view.groupId);
          if (target && !target.memberIds.includes(id)) target.memberIds.push(id);
        }
      }
      return s;
    });
    // Stay in the current group chat after creating an agent there.
    if (view.kind === "group") {
      setView({ kind: "group", groupId: view.groupId });
    } else {
      setView({ kind: "home" });
    }
  };

  const saveGroup = (draft: {
    id?: string;
    name: string;
    topic: string;
    memberIds: string[];
  }) => {
    const name = draft.name.trim();
    if (!name) {
      onToast(t("socialNeedName"));
      return;
    }
    if (!draft.memberIds.length) {
      onToast(t("socialNeedMembers"));
      return;
    }
    let nextId = draft.id;
    patchStore((s) => {
      if (draft.id) {
        const g = s.groups.find((x) => x.id === draft.id);
        if (g) {
          const oldName = g.name;
          g.name = name;
          g.topic = draft.topic.trim() || undefined;
          g.memberIds = [...draft.memberIds];
          const keptDuties = g.duties;
          if (keptDuties) {
            const keep = new Set(g.memberIds);
            (["propose", "build", "accept"] as const).forEach((key) => {
              if (keptDuties[key] && !keep.has(keptDuties[key] || "")) delete keptDuties[key];
            });
          }
          if (oldName !== name) {
            const tagRe = /所属群组[\uFF1A:][^\n]*/;
            const line = "所属群组\uFF1A" + name;
            for (const mid of g.memberIds) {
              const a = s.agents.find((x) => x.id === mid);
              if (!a) continue;
              const swap = (v?: string) =>
                (v || "").split(oldName).join(name).replace(tagRe, line);
              a.persona = swap(a.persona) || a.persona;
              a.blurb = swap(a.blurb) || a.blurb;
              a.duty = swap(a.duty) || a.duty;
              if (!(a.persona || "").includes("所属群组")) {
                a.persona = ((a.persona || "").trim() + "\n" + line).trim();
              }
            }
          }
        }
      } else {
        nextId = uid("group");
        s.groups.push({
          id: nextId!,
          name,
          topic: draft.topic.trim() || undefined,
          memberIds: [...draft.memberIds],
          duties: defaultGroupDuties(draft.memberIds),
          announcements: [
            {
              id: uid("ann"),
              title: t("socialDefaultAnnTitle"),
              body: t("socialDefaultAnnBody"),
              createdAt: Date.now(),
            },
          ],
          shared: [],
          createdAt: Date.now(),
        });
      }
      return s;
    });
    setView({ kind: "group", groupId: nextId! });
  };

  const saveLibraryDoc = async (
    agentId: string,
    draft: { id?: string; folder: AgentFolder; name: string; text: string },
  ) => {
    const agent = store.agents.find((item) => item.id === agentId);
    const before = getAgentLibrary(store, agentId);
    const previous = draft.id ? before.docs.find((doc) => doc.id === draft.id) : undefined;
    const nextName = safeDocName(draft.name, draft.folder);
    const root = agent ? agentDossierPath({ ...agent, dossier: agent.dossier || agentDossierPath(agent) }) : "";
    patchStore((s) => {
      const current = s.agents.find((item) => item.id === agentId);
      const lib = upsertAgentDoc(getAgentLibrary(s, agentId), draft);
      if (current) current.dossier = current.dossier || agentDossierPath(current);
      return { ...s, agentLibraries: { ...(s.agentLibraries || {}), [agentId]: lib } };
    });
    if (!agent || !root) return;
    try {
      if (previous && (previous.name !== nextName || previous.folder !== draft.folder)) {
        await removeDossierDoc(root, previous.folder, previous.name);
      }
      await writeDossierDoc(root, draft.folder, nextName, draft.text);
    } catch (err) {
      const detail = err instanceof Error ? err.message : "资料没有写入磁盘";
      onToast(`文档留在界面上了，但没有写入磁盘：${detail}`);
      throw err;
    }
  };

  const acceptPractice = async (messageId: string, agentId: string) => {
    const offer = store.practiceOffers?.[messageId];
    if (!offer || !agentId) return;
    await saveLibraryDoc(agentId, { folder: offer.folder, name: offer.name, text: offer.text });
    patchStore((s) => {
      const next = { ...(s.practiceOffers || {}) };
      delete next[messageId];
      return { ...s, practiceOffers: next };
    });
    onToast("已记下");
  };

  const dismissPractice = (messageId: string) => {
    patchStore((s) => {
      const next = { ...(s.practiceOffers || {}) };
      delete next[messageId];
      return { ...s, practiceOffers: next };
    });
  };

  const deleteLibraryDoc = (agentId: string, docId: string) => {
    patchStore((s) => {
      const agent = s.agents.find((item) => item.id === agentId);
      const before = getAgentLibrary(s, agentId);
      const previous = before.docs.find((doc) => doc.id === docId);
      const lib = removeAgentDoc(before, docId);
      if (agent && previous) {
        void removeDossierDoc(agentDossierPath(agent), previous.folder, previous.name).catch((err) => {
          onToast(`界面上已删除，磁盘上的文件还在：${err instanceof Error ? err.message : err}`);
        });
      }
      return { ...s, agentLibraries: { ...(s.agentLibraries || {}), [agentId]: lib } };
    });
  };

  /* ---------- render pieces ---------- */

  const topBar = (
    <SocialTopBar
      t={t}
      view={view}
      setView={setView}
      setInput={setInput}
      activeGroup={activeGroup}
      activeAgent={activeAgent}
      chatWorkspacePath={chatWorkspacePath || ""}
      boundWorkspace={!!boundWorkspace}
      setShareCollapsed={setShareCollapsed}
      setShareTab={setShareTab}
      onOpenSettings={onOpenSettings}
    />
  );

  if (view.kind === "editAgent") {
    const existing = view.agentId ? agentById(agents, view.agentId) : null;
    return (
      <section className={"social-shell" + (embedded ? " embedded" : "")}>
        {topBar}
        <AgentForm
          t={t}
          initial={existing ?? null}
          folders={folders}
          libraryDocs={existing ? getAgentLibrary(store, existing.id).docs : []}
          onSaveLibraryDoc={existing ? (draft) => saveLibraryDoc(existing.id, draft) : undefined}
          onDeleteLibraryDoc={existing ? (docId) => deleteLibraryDoc(existing.id, docId) : undefined}
          onCancel={() => setView({ kind: "home" })}
          onSave={saveAgent}
        />
      </section>
    );
  }

  if (view.kind === "editGroup") {
    const existing = view.groupId ? groups.find((g) => g.id === view.groupId) : null;
    return (
      <section className="social-shell">
        {topBar}
        <GroupForm
          t={t}
          agents={agents}
          initial={existing ?? null}
          onCancel={() => setView({ kind: "home" })}
          onSave={saveGroup}
        />
      </section>
    );
  }

  const importAgentFile = (file: File) => {
    void file
      .text()
      .then((text) => {
        try {
          const pack = parseAgentPack(text);
          patchStore((s) => {
            const imported = importAgentPack(s, pack);
            const agent = imported.agents[imported.agents.length - 1];
            if (agent) {
              const lib = imported.agentLibraries?.[agent.id];
              if (lib) {
                void syncDossierDocs(null, agent.dossier || agentDossierPath(agent), lib.docs, agent.persona).catch(
                  () => undefined,
                );
              }
            }
            return imported;
          });
          onToast(t("socialAgentImported", pack.card.name));
        } catch (err) {
          onToast(err instanceof Error ? err.message : t("socialAgentImportFail"));
        }
      })
      .catch(() => onToast(t("socialAgentImportFail")));
  };

  const exportAgentById = (id: string) => {
    const agent = agents.find((a) => a.id === id);
    if (!agent) return;
    const body = exportAgentPack(agent, getAgentMemory(store, id), getAgentLibrary(store, id));
    const url = URL.createObjectURL(new Blob([body], { type: "application/json" }));
    const link = document.createElement("a");
    const slug = agent.name.replace(/[^\w\u4e00-\u9fff-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "agent";
    link.href = url;
    link.download = `${slug}.agent-pack.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
    onToast(t("socialAgentExported", agent.name));
  };

  if (view.kind === "home") {
    return (
      <SocialHomeView
        topBar={topBar}
        t={t}
        homeSearch={homeSearch}
        setHomeSearch={setHomeSearch}
        createMenuOpen={createMenuOpen}
        setCreateMenuOpen={setCreateMenuOpen}
        createWizard={createWizard}
        setCreateWizard={setCreateWizard}
        homeFolderFilter={homeFolderFilter}
        setHomeFolderFilter={setHomeFolderFilter}
        foldersSorted={foldersSorted}
        deleteFolder={deleteFolder}
        folderCreateOpen={folderCreateOpen}
        setFolderCreateOpen={setFolderCreateOpen}
        folderDraft={folderDraft}
        setFolderDraft={setFolderDraft}
        createFolder={createFolder}
        conversationList={conversationList}
        pagedConversationList={pagedConversationList}
        groups={groups}
        agents={agents}
        folders={folders}
        safeListPage={safeListPage}
        listPageCount={listPageCount}
        setListPage={setListPage}
        setView={setView}
        openDm={openDm}
        configSheet={configSheet}
        setConfigSheet={setConfigSheet}
        saveAgent={saveAgent}
        saveGroup={saveGroup}
        workspaces={workspaces}
        updateAgentField={updateAgentField}
        updateGroupField={updateGroupField}
        onToast={onToast}
        clearThread={clearThread}
        deleteAgent={deleteAgent}
        deleteGroup={deleteGroup}
        removeAgentFromGroup={removeAgentFromGroup}
        onImportAgent={importAgentFile}
        onExportAgent={exportAgentById}
        libraryDocs={(id) => getAgentLibrary(store, id).docs}
        onSaveLibraryDoc={saveLibraryDoc}
        onDeleteLibraryDoc={deleteLibraryDoc}
      />
    );
  }

  // group or dm chat
  return (
    <SocialChatView
        input={input}
        setInput={setInput}
        activeAgent={activeAgent}
        activeGroup={activeGroup}
        addAnnouncement={addAnnouncement}
        addAttachments={addAttachments}
        agentActivityLabel={agentActivityLabel}
        agentById={agentById}
        agentByName={agentByName}
        agentLive={agentLive}
        agentLivePhaseLabel={agentLivePhaseLabel}
        agentPanel={agentPanel}
        agentPanelTab={agentPanelTab}
        agents={agents}
        applyQuote={applyQuote}
        attachBusy={attachBusy}
        attachInputRef={attachInputRef}
        attachments={attachments}
        bottomRef={bottomRef}
        browserCard={browserCard}
        chatWorkspacePath={chatWorkspacePath}
        clearSelectHighlight={clearSelectHighlight}
        clearThread={clearThread}
        clearTick={clearTick}
        composerRef={composerRef}
        configSheet={configSheet}
        copyBubbleText={copyBubbleText}
        ctx={ctx}
        ctxByAgent={ctxByAgent}
        deleteAgent={deleteAgent}
        deleteGroup={deleteGroup}
        dropAnnouncement={dropAnnouncement}
        folders={folders}
        foldersSorted={foldersSorted}
        formatAssistantDisplay={formatAssistantDisplay}
        formatMsgTime={formatMsgTime}
        formatSpeakerLabel={formatSpeakerLabel}
        getGroupBoard={getGroupBoard}
        groupKey={groupKey}
        groupMembers={groupMembers}
        groups={groups}
        insertMention={insertMention}
        isActiveAgentPhase={isActiveAgentPhase}
        linkedWorkbenchDm={linkedWorkbenchDm}
        mentionCandidates={mentionCandidates}
        mentionOpen={mentionOpen}
        messages={messages}
        onChatSelect={onChatSelect}
        onInputChange={onInputChange}
        onOpenBrowserUrl={onOpenBrowserUrl}
        onToast={onToast}
        openDm={openDm}
        openSocialBrowserSidebar={openSocialBrowserSidebar}
        quote={quote}
        quoteMenu={quoteMenu}
        rateReply={rateReply}
        removeAgentFromGroup={removeAgentFromGroup}
        renderCollabTool={renderCollabTool}
        scheduleRefresh={scheduleRefresh}
        send={send}
        setAgentPanel={setAgentPanel}
        setAgentPanelTab={setAgentPanelTab}
        setAttachments={setAttachments}
        setConfigSheet={setConfigSheet}
        setQuote={setQuote}
        setQuoteMenu={setQuoteMenu}
        setShareCollapsed={setShareCollapsed}
        setShareTab={setShareTab}
        setView={setView}
        shareCollapsed={shareCollapsed}
        shareTab={shareTab}
        startFreshDm={startFreshDm}
        stop={stop}
        store={store}
        stripAgentTags={stripAgentTags}
        stripToolCallMarkup={stripToolCallMarkup}
        summarizeReply={summarizeReply}
        t={t}
        threadBusy={threadBusy}
        threadKey={threadKey}
        threadScrollerRef={threadScrollerRef}
        topBar={topBar}
        updateAgentField={updateAgentField}
        updateGroupField={updateGroupField}
        view={view}
        workspaces={workspaces}
        onExportAgent={exportAgentById}
        libraryDocs={(id: string) => getAgentLibrary(store, id).docs}
        onSaveLibraryDoc={saveLibraryDoc}
        onDeleteLibraryDoc={deleteLibraryDoc}
        practiceOffers={store.practiceOffers}
        onAcceptPractice={(messageId: string, agentId: string) => {
          void acceptPractice(messageId, agentId).catch(() => undefined);
        }}
        onDismissPractice={dismissPractice}
    />
  );
}
