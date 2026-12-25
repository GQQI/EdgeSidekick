import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  authLogin,
  authLogout,
  authRegister,
  authSetup,
  onAuthLost,
  fetchShellJobs,
  fetchSkills,
  fetchModel,
  fetchSchedules,
  subscribeScheduleLive,
  browserClose,
  fetchNetworkOnline,
  leavePresenceNow,
  pingPresence,
  savePrefs,
  truncateSession,
  type AccountProfile,
  type Health,
  type SessionItem,
  type ShellJobSnapshot,
  type ScheduleTask,
  type SkillItem,
  type WorkspaceItem,
} from "./api";
import {
  loadExplorerCollapsed,
  loadExplorerWidth,
  loadSidePanel,
} from "./layoutPersist";
import { saveActiveSessionId } from "./sessionPersist";
import { loadOpenTabs, saveOpenTabs, type ChatTabRef } from "./chatTabsPersist";
import { usePrefs } from "./prefs";
import type { ModelSetup, ModelRole } from "./types/modelSetup";
import {
  type ApprovalPrompt,
  type AskPrompt,
  type ChatMsg,
  type DetailView,
  type LiveLine,
  type PendingConfirm,
  type QueuedMsg,
  type SettingsTab,
  type SubNode,
} from "./types/chat";
import type { ActivePlan, PlanConfirmState } from "./types/plan";
import {
  chipLabelForDom,
  formatDomElementForAgent,
} from "./browser/protocol";
import { sanitizeBrowserUrl } from "./browser/urlDetect";
import { fileToDetail, uid } from "./utils/chatHelpers";
import type { FileDiffPreview } from "./utils/diffPreview";
import { ActivitySidebar } from "./components/ActivitySidebar";
import { AppHeader } from "./components/AppHeader";
import type { BrowserOpenRequest } from "./components/BrowserPanel";
import { ChatThread } from "./components/ChatThread";
import { QuestionRail } from "./components/QuestionRail";
import { PluginOverlay, PluginPage, PLUGIN_PAGE_CLOSE, PLUGIN_PAGE_OPEN } from "./components/PluginSurfaces";
import { PluginHotkeys } from "./components/PluginHotkeys";
import { ComposerBar } from "./components/ComposerBar";
import type { SessionBinding } from "./components/SessionBindingMenu";
import { ConfirmBanner } from "./components/ConfirmBanner";
import { DetailPanel } from "./components/DetailPanel";
import { EditRestoreModal } from "./components/EditRestoreModal";
import { MemoryLibraryPanel } from "./components/MemoryLibrary";
import { SandboxUrlPrompt, type SandboxUrlPromptState } from "./components/SandboxUrlPrompt";
import { SettingsModal } from "./components/SettingsModal";
import { SocialShell } from "./social/SocialShell";
import { loadUiMode, saveUiMode, type UiMode } from "./uiMode";
import { getDesktop } from "./desktopBridge";
import {
  captureWorkbenchSocialLinkFromLastView,
} from "./social/workbenchSocialLink";
import { AuthGate } from "./components/AuthGate";
import { WelcomeGate } from "./components/WelcomeGate";
import { useSessionBootstrap } from "./hooks/useSessionBootstrap";
import { useChatStream } from "./hooks/useChatStream";
import { useMessageActions } from "./hooks/useMessageActions";
import { useDialogs } from "./hooks/useDialogs";
import { useAuthBoot } from "./hooks/useAuthBoot";
import { useAppChrome } from "./hooks/useAppChrome";
import { useComposerMenus } from "./hooks/useComposerMenus";
import { useToolDiffs } from "./hooks/useToolDiffs";
import { workspaceKey, tabWorkspaceKey, sameFolder } from "./appWorkspaceKeys";
import { useBrowserSandbox } from "./hooks/useBrowserSandbox";
import { useAppChatTabs } from "./hooks/useAppChatTabs";

export function App() {
  const { t, locale, theme, density, setLocale, setTheme, setDensity } = usePrefs();
  const [health, setHealth] = useState<Health | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<
    { id: string; name: string; path: string; kind: string; text?: string; size?: number }[]
  >([]);
  const [attachBusy, setAttachBusy] = useState(false);
  const attachInputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState<LiveLine[]>([]);
  const [subs, setSubs] = useState<SubNode[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [memory, setMemory] = useState("");
  const [model, setModel] = useState<ModelSetup | null>(null);
  const [modelSaving, setModelSaving] = useState(false);
  const [modelSwitchRole, setModelSwitchRole] = useState<ModelRole>("main");
  const [workspaces, setWorkspaces] = useState<WorkspaceItem[]>([]);
  const [activeWs, setActiveWs] = useState<{ path: string; name: string; id?: string } | null>(
    null,
  );
  const [wsBusy, setWsBusy] = useState(false);
  const [bootReady, setBootReady] = useState(false);
  const [authPhase, setAuthPhase] = useState<"loading" | "setup" | "login" | "ok">("loading");
  const [authBusy, setAuthBusy] = useState(false);
  const [accountUser, setAccountUser] = useState<AccountProfile | null>(null);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [openTabs, setOpenTabs] = useState<ChatTabRef[]>(() => loadOpenTabs());
  const [sessionsPage, setSessionsPage] = useState(1);
  const [sessionsTotal, setSessionsTotal] = useState(0);
  const [sessionsTotalPages, setSessionsTotalPages] = useState(1);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [openBrowserWhenSettingsClose, setOpenBrowserWhenSettingsClose] = useState(false);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("workspace");
  const [mainView, setMainView] = useState<"chat" | "memory">("chat");
  const [pluginPageId, setPluginPageId] = useState<string | null>(null);
  useEffect(() => {
    // PluginOverlay owns the routing: it resolves each plugin's display mode
    // and only forwards the ones set to full-page display.
    const onOpen = (event: Event) => {
      const detail = (event as CustomEvent<{ id?: string; toggle?: boolean }>).detail;
      const id = detail?.id;
      if (!id) return;
      setPluginPageId((current) => (detail.toggle && current === id ? null : id));
      setMainView("chat");
      setExplorerCollapsed(true);
      // Opening from the plugin detail page would otherwise leave Settings
      // covering the page the user just asked for.
      setSettingsOpen(false);
    };
    const onClose = (event: Event) => {
      const detail = (event as CustomEvent<{ id?: string }>).detail;
      if (!detail?.id) return;
      setPluginPageId((current) => (current === detail.id ? null : current));
    };
    window.addEventListener(PLUGIN_PAGE_OPEN, onOpen);
    window.addEventListener(PLUGIN_PAGE_CLOSE, onClose);
    return () => {
      window.removeEventListener(PLUGIN_PAGE_OPEN, onOpen);
      window.removeEventListener(PLUGIN_PAGE_CLOSE, onClose);
    };
  }, []);
  const [stats, setStats] = useState({ tokens: 0, iters: 0 });
  const [ctx, setCtx] = useState({ tokens: 0, limit: 48000 });
  const [compressState, setCompressState] = useState<{
    active: boolean;
    message: string;
    attempt: number;
    maxAttempts: number;
    before: number;
    after?: number;
  } | null>(null);
  const [toast, setToast] = useState("");
  const [explorerCollapsed, setExplorerCollapsed] = useState(loadExplorerCollapsed);
  const [sidePanel, setSidePanel] = useState(loadSidePanel);
  const [sandboxUrlPrompt, setSandboxUrlPrompt] = useState<SandboxUrlPromptState | null>(null);
  const onCtrlClickUrl = useCallback((url: string, x: number, y: number) => {
    setSandboxUrlPrompt({ url: sanitizeBrowserUrl(url) || url, x, y });
  }, []);
  const [browserOpenRequest, setBrowserOpenRequest] = useState<BrowserOpenRequest | null>(null);
  const browserUrlBySessionRef = useRef<Record<string, string>>({});
  const browserLiveUrlRef = useRef("");
  const [uiMode, setUiMode] = useState<UiMode>(() => loadUiMode());
  const workbenchWsRef = useRef(activeWs);
  if (uiMode === "workbench") workbenchWsRef.current = activeWs;
  /** Single place that applies a mode change and its workbench restoration. */
  const applyUiMode = (mode: UiMode) => {
    if (mode === "social" && uiMode === "workbench") {
      workbenchWsRef.current = activeWs;
    }
    if (mode === "workbench") {
      captureWorkbenchSocialLinkFromLastView();
      const saved = workbenchWsRef.current;
      if (saved?.path) setActiveWs(saved);
      // The native browser paints above dialogs; hide it while switching.
      void getDesktop()?.browser.hide();
      if (browserOpenRequest?.url) setOpenBrowserWhenSettingsClose(true);
    }
    setUiMode(mode);
  };
  /* browser sandbox → useBrowserSandbox (wired after explorerWidth) */


  const lastBrowserOpenRef = useRef<{ url: string; at: number } | null>(null);
  useEffect(() => {
    saveUiMode(uiMode);
  }, [uiMode]);
  const [shellJobs, setShellJobs] = useState<ShellJobSnapshot[]>([]);
  const shellJobsRef = useRef<ShellJobSnapshot[]>([]);
  shellJobsRef.current = shellJobs;
  const [jobsTick, setJobsTick] = useState(0);
  const [jobsFocusId, setJobsFocusId] = useState("");
  const jobStatusRef = useRef<Record<string, string>>({});
  const [schedulesTick, setSchedulesTick] = useState(0);
  const [scheduleTasks, setScheduleTasks] = useState<ScheduleTask[]>([]);
  const scheduleLastRunRef = useRef<Record<string, number>>({});
  const [explorerWidth, setExplorerWidth] = useState(() => loadExplorerWidth(280));
  const { closeBrowserSandbox, openBrowserSandbox } = useBrowserSandbox({
    browserLiveUrlRef,
    setBrowserOpenRequest,
    setSidePanel,
    setExplorerCollapsed,
    setExplorerWidth,
    setToast,
    uiMode,
    t,
  });

  const [detailWidth, setDetailWidth] = useState(420);
  const [fsRefresh, setFsRefresh] = useState(0);
  const [detail, setDetail] = useState<DetailView>(null);
  const lastDetailWsRef = useRef(activeWs?.path || "");
  useEffect(() => {
    const path = activeWs?.path || "";
    const previous = lastDetailWsRef.current;
    lastDetailWsRef.current = path;
    if (!previous || previous === path) return;
    // Detail panes (tool/audit/verify/changes) belong to the workspace that
    // produced them. Switching projects must not keep showing the old one.
    setDetail(null);
    setDetailDiff(null);
    setDetailDiffLoading(false);
  }, [activeWs?.path]);
  const [approval, setApproval] = useState<ApprovalPrompt | null>(null);
  const [approvalDiff, setApprovalDiff] = useState<FileDiffPreview | null>(null);
  const [approvalDiffLoading, setApprovalDiffLoading] = useState(false);
  const [detailDiff, setDetailDiff] = useState<FileDiffPreview | null>(null);
  const [detailDiffLoading, setDetailDiffLoading] = useState(false);
  const [askPrompt, setAskPrompt] = useState<AskPrompt | null>(null);
  const [askChoice, setAskChoice] = useState("");
  const [askOtherText, setAskOtherText] = useState("");
  const [askSubmitting, setAskSubmitting] = useState(false);
  const [chatMode, setChatMode] = useState<"plan" | "agent">("agent");
  const [sessionBinding, setSessionBindingState] = useState<SessionBinding>({
    mcpServerIds: [],
    pluginIds: [],
  });
  const bindStorageKey = (sid: string) => "sidekick.sessionBind." + sid;
  const onSessionBindingChange = (next: SessionBinding) => {
    setSessionBindingState(next);
    chat.setSessionBinding?.(next);
    try {
      const sid = sessionId || "";
      if (sid) {
        localStorage.setItem(
          bindStorageKey(sid),
          JSON.stringify({
            mcpServerIds: next.mcpServerIds || [],
            pluginIds: next.pluginIds || [],
          }),
        );
      }
    } catch {
      /* ignore */
    }
  };
  // Restore per-conversation binding when the active session changes.
  useEffect(() => {
    const sid = sessionId || "";
    let next: SessionBinding = { mcpServerIds: [], pluginIds: [] };
    if (sid) {
      try {
        const raw = localStorage.getItem(bindStorageKey(sid));
        if (raw) {
          const parsed = JSON.parse(raw) as Partial<SessionBinding>;
          next = {
            mcpServerIds: Array.isArray(parsed.mcpServerIds)
              ? parsed.mcpServerIds.map(String)
              : [],
            pluginIds: Array.isArray(parsed.pluginIds)
              ? parsed.pluginIds.map(String)
              : [],
          };
        }
      } catch {
        /* ignore */
      }
    }
    setSessionBindingState(next);
    chat.setSessionBinding?.(next);
  }, [sessionId]);
  // Persist binding once a new chat receives its session id.
  useEffect(() => {
    const sid = sessionId || "";
    if (!sid) return;
    try {
      localStorage.setItem(
        bindStorageKey(sid),
        JSON.stringify({
          mcpServerIds: sessionBinding.mcpServerIds || [],
          pluginIds: sessionBinding.pluginIds || [],
        }),
      );
    } catch {
      /* ignore */
    }
  }, [sessionId, sessionBinding]);
  const [activePlan, setActivePlan] = useState<ActivePlan | null>(null);
  const [planConfirm, setPlanConfirm] = useState<PlanConfirmState | null>(null);
  const [planConfirmSubmitting, setPlanConfirmSubmitting] = useState(false);
  const [queued, setQueued] = useState<QueuedMsg[]>([]);
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirm | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [editRestorePrompt, setEditRestorePrompt] = useState<{
    msgId: string;
    text: string;
    keepUserTurns: number;
  } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const threadRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const stickBottomRef = useRef(true);
  const resizingRef = useRef(false);
  const resizingDetailRef = useRef(false);
  const sessionIdRef = useRef<string | null>(null);
  const desiredWsRef = useRef("");
  const askPendingRef = useRef(false);
  const planPendingRef = useRef(false);
  const executingPlanIdRef = useRef<string | null>(null);
  const refreshSessionsRef = useRef<(page?: number) => Promise<void>>(async () => {});
  const openSettingsRef = useRef<(tab?: SettingsTab) => void>(() => {});
  const newChatRef = useRef<() => Promise<void>>(async () => {});

  const chat = useChatStream({
    t,
    locale,
    sessionId,
    sessionIdRef,
    activeWs,
    chatMode,
    setMessages,
    setInput,
    setBusy,
    setLive,
    setSubs,
    setDetail,
    setCtx,
    setCompressState,
    setActivePlan,
    setPlanConfirm,
    setApproval,
    setAskPrompt,
    setAskChoice,
    setAskOtherText,
    setFsRefresh,
    setToast,
    setSessionId,
    setStats,
    setSkills,
    setMemory,
    setSettingsTab,
    setSettingsOpen,
    setQueued,
    approval,
    askPrompt,
    planConfirm,
    stickBottomRef,
    askPendingRef,
    planPendingRef,
    executingPlanIdRef,
    refreshSessionsRef,
  });

  const session = useSessionBootstrap({
    sessionsPage,
    activeWsPath: activeWs?.path || null,
    activeWorkspaceId: activeWs?.id || null,
    setHealth,
    setWorkspaces,
    setActiveWs,
    setBootReady,
    setSessionId,
    setSkills,
    setMemory,
    setModel,
    setSessions,
    setSessionsPage,
    setSessionsTotal,
    setSessionsTotalPages,
    setCtx,
    setLive,
    setSubs,
    commit: chat.commit,
    streamIdRef: chat.streamIdRef,
    streamTextRef: chat.streamTextRef,
    streamReasoningRef: chat.streamReasoningRef,
    nativeReasoningRef: chat.nativeReasoningRef,
    setSidePanel,
    setExplorerCollapsed,
    onResumeRuntime: chat.resumeFromSnapshot,
    transcriptRef: chat.transcriptRef,
    busyRef: chat.busyRef,
    onMissingSession: (id) => {
      setOpenTabs((prev) => prev.filter((tab) => tab.id !== id));
    },
  });

  refreshSessionsRef.current = session.refreshSessions;

  const dialogs = useDialogs({
    t,
    sessionId,
    sessionIdRef,
    approval,
    askPrompt,
    askSubmitting,
    planConfirm,
    planConfirmSubmitting,
    model,
    detail,
    setSettingsTab,
    setSettingsOpen,
    setModel,
    setModelSaving,
    setHealth,
    setToast,
    setApproval,
    setAskPrompt,
    setAskChoice,
    setAskOtherText,
    setAskSubmitting,
    askPendingRef,
    setPlanConfirm,
    setPlanConfirmSubmitting,
    planPendingRef,
    executingPlanIdRef,
    setActivePlan,
    setDetail,
    setPendingConfirm,
    setFsRefresh,
    onNewChat: () => newChatRef.current(),
  });

  openSettingsRef.current = dialogs.openSettings;

  const actions = useMessageActions({
    t,
    locale,
    input,
    setInput,
    attachments,
    setAttachments,
    attachBusy,
    setAttachBusy,
    attachInputRef,
    composerRef,
    busy,
    sessionId,
    sessionIdRef,
    sessionsPage,
    skills,
    setSkills,
    memory,
    setMemory,
    model,
    health,
    stats,
    ctx,
    activeWs,
    setActiveWs,
    setWorkspaces,
    setHealth,
    setModel,
    setWsBusy,
    setFsRefresh,
    setToast,
    setSessionId,
    setSessions,
    setSessionsPage,
    setSessionsTotal,
    setSessionsTotalPages,
    setSidePanel,
    setExplorerCollapsed,
    setDetail,
    setLive,
    setSubs,
    setApproval,
    setAskPrompt,
    setAskChoice,
    setAskOtherText,
    setActivePlan,
    setEditingId,
    setEditDraft,
    setEditRestorePrompt,
    editDraft,
    editRestorePrompt,
    setCopiedId,
    openSettings: (tab) => openSettingsRef.current(tab),
    openMemory: () => {
      setMainView("memory");
      setSettingsOpen(false);
    },
    openChat: () => setMainView("chat"),
    openHistoryPanel: session.openHistoryPanel,
    refreshSessions: session.refreshSessions,
    applySessionDetail: session.applySessionDetail,
    resetContextUsage: session.resetContextUsage,
    commit: chat.commit,
    appendMsg: chat.appendMsg,
    transcriptRef: chat.transcriptRef,
    busyRef: chat.busyRef,
    streamIdRef: chat.streamIdRef,
    streamTextRef: chat.streamTextRef,
    streamReasoningRef: chat.streamReasoningRef,
    nativeReasoningRef: chat.nativeReasoningRef,
    enqueueMessage: chat.enqueueMessage,
    clearQueued: chat.clearQueued,
    queuedCount: queued.length,
    sendChat: chat.sendChat,
    stopChat: chat.stopChat,
    detachListener: chat.detachListener,
    setBusy,
    setOpenTabs,
  });

  newChatRef.current = actions.newChat;

  // Stabilize callbacks so typing in the composer does not invalidate ChatThread memo.
  const actionsRef = useRef(actions);
  actionsRef.current = actions;
  const sendStable = useCallback((...args: Parameters<typeof actions.send>) => {
    return actionsRef.current.send(...args);
  }, []);
  const copyBubbleStable = useCallback(
    (...args: Parameters<typeof actions.copyBubble>) => {
      return actionsRef.current.copyBubble(...args);
    },
    [],
  );
  const startEditUserStable = useCallback(
    (...args: Parameters<typeof actions.startEditUser>) => {
      return actionsRef.current.startEditUser(...args);
    },
    [],
  );
  const cancelEditStable = useCallback(() => actionsRef.current.cancelEdit(), []);
  const requestSubmitEditStable = useCallback(
    (...args: Parameters<typeof actions.requestSubmitEdit>) => {
      return actionsRef.current.requestSubmitEdit(...args);
    },
    [],
  );
  const applySlashItemStable = useCallback(
    (...args: Parameters<typeof actions.applySlashItem>) => {
      return actionsRef.current.applySlashItem(...args);
    },
    [],
  );
  const applyAtFileStable = useCallback(
    (...args: Parameters<typeof actions.applyAtFile>) => {
      return actionsRef.current.applyAtFile(...args);
    },
    [],
  );
  const addAttachmentsStable = useCallback(
    (...args: Parameters<typeof actions.addAttachments>) => {
      return actionsRef.current.addAttachments(...args);
    },
    [],
  );
  const runningJobs = useMemo(
    () => shellJobs.filter((j) => j.status === "running"),
    [shellJobs],
  );
  const openJobsPanel = useCallback((jobId?: string) => {
    if (jobId) setJobsFocusId(jobId);
    setSidePanel("jobs");
    setExplorerCollapsed(false);
    setExplorerWidth((w) => (w < 420 ? 480 : w));
  }, []);
  const onToastStable = useCallback((msg: string) => setToast(msg), []);
  const stopChatRef = useRef(chat.stopChat);
  stopChatRef.current = chat.stopChat;
  const stopChatStable = useCallback(() => {
    void stopChatRef.current();
  }, []);
  const clearQueuedRef = useRef(chat.clearQueued);
  clearQueuedRef.current = chat.clearQueued;
  const clearQueuedStable = useCallback(() => clearQueuedRef.current(), []);
  const removeQueuedRef = useRef(chat.removeQueued);
  removeQueuedRef.current = chat.removeQueued;
  const removeQueuedStable = useCallback(
    (...args: Parameters<typeof chat.removeQueued>) => {
      removeQueuedRef.current(...args);
    },
    [],
  );

  const historySessions = sessions.map((s) => ({
    ...s,
    busy:
      chat.runningSessionIds.includes(s.id) ||
      Boolean(busy && s.id === sessionId),
  }));

  const { selectChatTab, forgetWorkspaceEverywhere, openTabWorkspaces } = useAppChatTabs({
    openTabs,
    setOpenTabs,
    activeWs,
    setActiveWs,
    desiredWsRef,
    sessionId,
    sessions,
    setSessions,
    historySessions,
    workspaces,
    chat,
    busy,
    actions,
    session,
  });

  // workspaceKey / tabWorkspaceKey / sameFolder: see ./appWorkspaceKeys

  function switchToWorkspace(path: string) {
    if (!path || sameFolder(path, activeWs?.path)) return;
    desiredWsRef.current = path;
    // Clear the composer context meter immediately so the previous chat's
    // usage cannot linger while the new session/tab finishes loading.
    session.resetContextUsage();
    setStats({ tokens: 0, iters: 0 });
    const norm = path.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
    const targetId = workspaces.find((w) => w.path === path)?.id;
    const existing = openTabs.find((t) => {
      if (targetId && t.workspaceId === targetId) return true;
      const tabPath = (t.workspace || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
      return Boolean(tabPath) && tabPath === norm;
    });
    if (existing) {
      selectChatTab(existing.id);
    } else {
      void actions.newChatInWorkspace(path);
    }
  }

  function handleUndoRestored(info?: { truncated?: boolean }) {
    setFsRefresh((n) => n + 1);
    if (info?.truncated && sessionId) {
      void actions.reloadSession(sessionId);
    }
  }


  // Poll the history list only while something is actually streaming
  // (this window's own streams are tracked in runningSessionIds). A constant
  // idle poll — e.g. just because several tabs are open — is wasted traffic.
  const historyNeedsPoll = busy || chat.runningSessionIds.length > 0;

  const reconcileRunningRef = useRef(chat.reconcileRunningSessions);
  reconcileRunningRef.current = chat.reconcileRunningSessions;

  useEffect(() => {
    reconcileRunningRef.current(sessions);
  }, [sessions, chat.runningSessionIds]);

  useEffect(() => {
    if (!historyNeedsPoll) return;
    const timer = window.setInterval(() => {
      void session.refreshSessions();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [historyNeedsPoll, session.refreshSessions]);

  const { finishAuth } = useAuthBoot({
    boot: session.boot,
    setHealth,
    setBootReady,
    setAuthPhase,
    setAccountUser,
  });

  useEffect(() => {
    return onAuthLost(() => {
      setAccountUser(null);
      setAuthPhase("login");
      setSessionId(null);
      setMessages([]);
      setActiveWs(null);
    });
  }, []);

  useAppChrome({
    sidePanel,
    explorerCollapsed,
    explorerWidth,
    setExplorerCollapsed,
    setExplorerWidth,
    setDetailWidth,
    resizingRef,
    resizingDetailRef,
    stickBottomRef,
    threadRef,
    bottomRef,
    composerRef,
    messages,
    busy,
    compressState,
    bootReady,
    contextLimit: health?.context_limit,
    hasSession: Boolean(sessionId),
    setCtx,
    toast,
    setToast,
    approval,
    askPrompt,
    planConfirm,
    settingsOpen,
    setSettingsOpen,
    detail,
    setDetail,
    input,
    setInput,
    sessionsPage,
    onNewChat: () => void actions.newChat(),
    onOpenHistory: session.openHistoryPanel,
    onOpenSettings: dialogs.openSettings,
  });

  const composerMenus = useComposerMenus(input, skills, locale, activeWs?.path);
  useToolDiffs(
    approval,
    detail,
    setApprovalDiff,
    setApprovalDiffLoading,
    setDetailDiff,
    setDetailDiffLoading,
    sessionId,
    activeWs?.path || null,
  );

  useEffect(() => {
    if (sessionId) saveActiveSessionId(sessionId, activeWs?.path || null);
  }, [sessionId, activeWs?.path]);

  // The model pane renders blank without a setup. Boot fetches it once, but a
  // failed/raced request would leave it null forever — lazily (re)load it when
  // the user actually opens the model tab.
  useEffect(() => {
    if (!settingsOpen || settingsTab !== "model" || model) return;
    let cancelled = false;
    void fetchModel()
      .then((m) => {
        if (!cancelled) setModel(m);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [settingsOpen, settingsTab, model]);

  // Settings is a page dialog. The Electron browser view is a native layer
  // above it, so keep that view parked until the dialog closes.
  useEffect(() => {
    if (settingsOpen || sandboxUrlPrompt || editRestorePrompt) {
      void getDesktop()?.browser.hide();
      return;
    }
    if (!openBrowserWhenSettingsClose || uiMode !== "workbench" || !browserOpenRequest?.url) return;
    setOpenBrowserWhenSettingsClose(false);
    setSidePanel("browser");
    setExplorerCollapsed(false);
    setExplorerWidth((w) => (w < 520 ? 640 : w));
  }, [
    settingsOpen,
    sandboxUrlPrompt,
    editRestorePrompt,
    openBrowserWhenSettingsClose,
    uiMode,
    browserOpenRequest,
  ]);

  // History (and the chat-tabs strip, filtered below) is scoped to the
  // workspace on screen — switching workspace must switch which history shows.
  useEffect(() => {
    if (!bootReady) return;
    if (activeWs?.path) desiredWsRef.current = activeWs.path;
    setSessions(session.cachedSessions(activeWs?.path, activeWs?.id) ?? []);
    void session.refreshSessions(1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bootReady, activeWs?.id, activeWs?.path]);

  useEffect(() => {
    sessionIdRef.current = sessionId;
  }, [sessionId]);

  // Workbench + social share one browser sandbox. Key state by conversation:
  // on A→B save A's URL, restore B's (or about:blank when B has none).
  // Do NOT close when sessionId goes null→id (first assignment mid-turn) —
  // that used to blank the page and make the task look like it ran twice.
  const browserScopeRef = useRef<{ ws: string; sess: string }>({ ws: "", sess: "" });
  useEffect(() => {
    const u = String(browserOpenRequest?.url || "").trim();
    if (u && u !== "about:blank") browserLiveUrlRef.current = u;
  }, [browserOpenRequest?.url, browserOpenRequest?.nonce]);
  useEffect(() => {
    const ws = String(activeWs?.id || activeWs?.path || "");
    const sess = String(sessionId || "");
    const prev = browserScopeRef.current;
    browserScopeRef.current = { ws, sess };
    if (!prev.ws && !prev.sess) return; // first paint
    if (prev.ws !== ws) {
      if (prev.sess && browserLiveUrlRef.current) {
        browserUrlBySessionRef.current[prev.sess] = browserLiveUrlRef.current;
      }
      browserLiveUrlRef.current = "";
      closeBrowserSandbox();
      return;
    }
    if (prev.sess && sess && prev.sess !== sess) {
      const live = browserLiveUrlRef.current;
      if (live && live !== "about:blank") {
        browserUrlBySessionRef.current[prev.sess] = live;
      }
      const restore = browserUrlBySessionRef.current[sess] || "";
      browserLiveUrlRef.current = restore;
      if (restore) {
        void openBrowserSandbox(restore);
      } else {
        // B has no browser state — blank the shared guest; do not leave A's page.
        try {
          const desktop = getDesktop();
          if (desktop?.browser?.navigate) {
            void desktop.browser.navigate("about:blank").catch(() => undefined);
          }
          if (desktop?.browser?.hide) void desktop.browser.hide();
        } catch {
          /* ignore */
        }
        void browserClose().catch(() => undefined);
        setBrowserOpenRequest({
          url: "about:blank",
          nonce: Date.now(),
          alreadyDriven: true,
        });
      }
    }
  }, [activeWs?.id, activeWs?.path, sessionId, closeBrowserSandbox]);

  useEffect(() => {
    const onOpen = (ev: Event) => {
      const detail = (ev as CustomEvent<{ url?: string; revealOnly?: boolean }>).detail || {};
      const url = String(detail.url || "");
      setSidePanel("browser");
      setExplorerCollapsed(false);
      setExplorerWidth((w) => (w < 520 ? 640 : w));
      if (!url || detail.revealOnly) {
        // Reveal existing live view; do not loadURL.
        void openBrowserSandbox("");
        return;
      }
      const last = lastBrowserOpenRef.current;
      if (last && last.url === url && Date.now() - last.at < 1600) return;
      lastBrowserOpenRef.current = { url, at: Date.now() };
      void openBrowserSandbox(url);
    };
    window.addEventListener("sidekick-browser-open", onOpen);
    return () => window.removeEventListener("sidekick-browser-open", onOpen);
  }, []);

  useEffect(() => {
    const onJob = (ev: Event) => {
      const d = (ev as CustomEvent<{ job_id?: string }>).detail || {};
      if (d.job_id) setJobsFocusId(String(d.job_id));
      setJobsTick((n) => n + 1);
    };
    window.addEventListener("sidekick-shell-job", onJob);
    return () => window.removeEventListener("sidekick-shell-job", onJob);
  }, []);

  useEffect(() => {
    if (!bootReady || authPhase !== "ok") return;
    let cancelled = false;
    const pull = async () => {
      try {
        const res = await fetchShellJobs(true);
        if (!cancelled) setShellJobs(res.jobs || []);
      } catch {
        /* ignore */
      }
    };
    void pull();
    // Fast poll only while a job is running (timely completion toast);
    // idle keeps a slow poll just to discover agent-started jobs.
    let ticks = 0;
    const timer = window.setInterval(() => {
      ticks += 1;
      const anyRunning = shellJobsRef.current.some((j) => j.status === "running");
      if (anyRunning || ticks % 5 === 0) void pull();
    }, 3000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [bootReady, authPhase, jobsTick]);

  useEffect(() => {
    const onSched = () => setSchedulesTick((n) => n + 1);
    window.addEventListener("sidekick-schedule", onSched);
    return () => window.removeEventListener("sidekick-schedule", onSched);
  }, []);

  // Scheduled runs happen off the chat request. This stream forwards their
  // tokens into the open session (and refreshes the list when one starts or ends).
  useEffect(() => {
    if (!bootReady || authPhase !== "ok") return;
    const ac = new AbortController();
    let stopped = false;
    const run = async () => {
      while (!stopped) {
        try {
          await subscribeScheduleLive((ev) => {
            window.dispatchEvent(new CustomEvent("sidekick-schedule-event", { detail: ev }));
            if (ev.type === "schedule_trigger" || ev.type === "final" || ev.type === "error") {
              window.dispatchEvent(new CustomEvent("sidekick-schedule", { detail: ev.data || {} }));
            }
          }, ac.signal);
        } catch {
          if (stopped || ac.signal.aborted) return;
        }
        if (stopped || ac.signal.aborted) return;
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
      }
    };
    void run();
    return () => {
      stopped = true;
      ac.abort();
    };
  }, [bootReady, authPhase]);

  // Slow poll: scheduled runs usually fire while no SSE stream is attached
  // to their session, so last_run/next_run freshness comes from here.
  useEffect(() => {
    if (!bootReady || authPhase !== "ok") return;
    let cancelled = false;
    const pull = async () => {
      try {
        const res = await fetchSchedules();
        if (!cancelled) setScheduleTasks(res.items || []);
      } catch {
        /* ignore */
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 60000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [bootReady, authPhase, schedulesTick]);

  useEffect(() => {
    const prev = jobStatusRef.current;
    const next: Record<string, string> = { ...prev };
    for (const job of shellJobs) {
      const was = prev[job.job_id];
      next[job.job_id] = job.status;
      if (was !== "running" || job.status === "running") continue;
      if (job.session_id && sessionId && job.session_id !== sessionId) continue;
      // Toast + Jobs panel only — no chat bubble.
      setToast(t("jobsDoneToast", job.command));
    }
    jobStatusRef.current = next;
  }, [shellJobs, sessionId, t]);

  // Announce scheduled runs: reload the bound session if it's open, else toast.
  useEffect(() => {
    const prev = scheduleLastRunRef.current;
    const next: Record<string, number> = { ...prev };
    let reloadId = "";
    for (const task of scheduleTasks) {
      const lastRun = task.last_run || 0;
      const was = prev[task.id];
      next[task.id] = lastRun;
      if (was === undefined || was === lastRun || !lastRun) continue;
      if (task.session_id && sessionId && task.session_id === sessionId) {
        reloadId = task.session_id;
      } else {
        setToast(t("schedulesRanToast", task.title));
      }
    }
    scheduleLastRunRef.current = next;
    if (reloadId) void actionsRef.current.reloadSession(reloadId);
  }, [scheduleTasks, sessionId, t]);

  const openDetail = useCallback((d: DetailView) => {
    stickBottomRef.current = false;
    setDetail(d);
  }, []);
  const onOpenReviewStable = useCallback(() => {
    openDetail({ type: "changes", selectedPath: null });
  }, [openDetail]);

  useEffect(() => {
    if (authPhase !== "ok") return;
    let timer = 0;
    const beat = () => {
      if (document.hidden) return;
      void pingPresence().catch(() => undefined);
    };
    const arm = () => {
      window.clearInterval(timer);
      if (document.hidden) {
        leavePresenceNow();
        return;
      }
      beat();
      timer = window.setInterval(beat, 8000);
    };
    const onHide = () => arm();
    const onPageHide = () => {
      window.clearInterval(timer);
      leavePresenceNow();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", onPageHide);
    arm();
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", onPageHide);
      leavePresenceNow();
    };
  }, [authPhase]);

  const ctxPct = Math.min(100, Math.round((ctx.tokens / Math.max(1, ctx.limit)) * 100));
  const ctxWarn = ctxPct >= 72;
  const needsWorkspace = bootReady && authPhase === "ok" && !activeWs?.path;

  return (
    <div className="shell">
      <div className="wash" aria-hidden />
      <AppHeader
        t={t}
        theme={theme}
        hasWorkspace={Boolean(activeWs?.path)}
        hideSessionActions={uiMode === "social"}
        onOpenHistory={session.openHistoryPanel}
        onNewChat={() => void actions.newChat()}
        onToggleTheme={() => setTheme(theme === "dark" ? "light" : "dark")}
      />

      <SandboxUrlPrompt
        prompt={sandboxUrlPrompt}
        onCancel={() => setSandboxUrlPrompt(null)}
        onConfirm={() => {
          if (!sandboxUrlPrompt) return;
          const target = sanitizeBrowserUrl(sandboxUrlPrompt.url) || sandboxUrlPrompt.url;
          setSandboxUrlPrompt(null);
          void openBrowserSandbox(target);
          setSidePanel("browser");
          setExplorerCollapsed(false);
          setExplorerWidth((w) => (w < 520 ? 640 : w));
          setToast(t("browserOpenConfirm"));
        }}
      />
      {toast && (
        <div className="toast" onClick={() => setToast("")}>
          {toast}
        </div>
      )}
      {pendingConfirm && (
        <ConfirmBanner
          pending={pendingConfirm}
          onCancel={() => setPendingConfirm(null)}
          onError={setToast}
        />
      )}

      <main className="workbench">
        {!bootReady || authPhase === "loading" ? (
          <section className="welcome-gate boot-gate" aria-busy="true" aria-label="Loading">
            <div className="boot-spinner" />
          </section>
        ) : authPhase === "setup" || authPhase === "login" ? (
          <AuthGate
            mode={authPhase}
            busy={authBusy}
            onSetup={async (payload) => {
              setAuthBusy(true);
              try {
                await authSetup(payload);
                await finishAuth();
              } finally {
                setAuthBusy(false);
              }
            }}
            onRegister={async (payload) => {
              setAuthBusy(true);
              try {
                await authRegister(payload);
                await finishAuth();
              } finally {
                setAuthBusy(false);
              }
            }}
            onLogin={async (payload) => {
              setAuthBusy(true);
              try {
                await authLogin(payload);
                await finishAuth();
              } finally {
                setAuthBusy(false);
              }
            }}
          />
        ) : needsWorkspace ? (
          <WelcomeGate
            title={t("welcomeTitle")}
            hint={t("welcomeHint")}
            openLabel={t("openFolder")}
            browsingLabel={t("browsing")}
            recentLabel={t("recentFolders")}
            busy={wsBusy}
            workspaces={workspaces}
            onBrowse={() => void actions.browseAndSetWorkspace()}
            onSelect={(path) => void actions.switchWorkspace(path)}
          />
        ) : uiMode === "social" ? (
          <SocialShell
            t={t}
            sessionId={sessionId}
            browserHeld={settingsOpen || Boolean(sandboxUrlPrompt) || Boolean(editRestorePrompt)}
            workspacePath={activeWs?.path || null}
            workspaces={workspaces}
            onAdoptWorkspace={(path) => void actions.adoptWorkspace(path)}
            onSessionId={setSessionId}
            onOpenSettings={() => dialogs.openSettings()}
            onToast={setToast}
            onOpenBrowserUrl={(url) => {
              void openBrowserSandbox(url);
            }}
            onCloseBrowserUrl={closeBrowserSandbox}
            browserOpenNonce={browserOpenRequest?.nonce}
            onWorkbenchReload={() => {
              if (sessionId) void actions.reloadSession(sessionId);
            }}
            onWorkbenchClear={async () => {
              if (!sessionId) return;
              try {
                await truncateSession(sessionId, 0);
              } catch {
                /* ignore */
              }
              setMessages([]);
            }}
            onOpenWorkbench={() => {
              captureWorkbenchSocialLinkFromLastView();
              setUiMode("workbench");
              if (browserOpenRequest?.url) {
                setSidePanel("browser");
                setExplorerCollapsed(false);
                setExplorerWidth((w) => (w < 520 ? 640 : w));
              }
            }}
            renderCollabTool={(kind) => (
              <ActivitySidebar
                embedded
                forcedPanel={kind}
                t={t}
                sidePanel={sidePanel}
                setSidePanel={setSidePanel}
                explorerCollapsed={explorerCollapsed}
                setExplorerCollapsed={setExplorerCollapsed}
                explorerWidth={explorerWidth}
                fsRefresh={fsRefresh}
                activeWs={activeWs}
                workspaces={workspaces}
                openTabWorkspaces={openTabWorkspaces}
                sessions={historySessions}
                sessionId={sessionId}
                sessionsPage={sessionsPage}
                sessionsTotalPages={sessionsTotalPages}
                sessionsTotal={sessionsTotal}
                navBusy={wsBusy}
                onOpenHistoryPanel={session.openHistoryPanel}
                onRefreshSessions={session.refreshSessions}
                onOpenSession={(id) => {
                  const hit = historySessions.find((s) => s.id === id);
                  void actions.openSession(id, {
                    workspacePath: hit?.workspace || activeWs?.path || "",
                  });
                }}
                onNewChat={actions.newChat}
                onSwitchWorkspace={(path) => {
                  window.dispatchEvent(
                    new CustomEvent("sidekick-social-bind-workspace", { detail: { path } }),
                  );
                  void actions.adoptWorkspace(path);
                }}
                onBrowseWorkspace={() => void actions.browseAndSetWorkspace()}
                onForgetWorkspace={forgetWorkspaceEverywhere}
                onDeleteSession={actions.removeSession}
                onOpenSettings={() => dialogs.openSettings()}
                onOpenFile={(file, opts) => openDetail(fileToDetail(file, opts))}
                activeFilePath={detail?.type === "file" ? detail.path : null}
                onFileDeleted={(path) => {
                  setDetail((d) => {
                    if (d?.type !== "file") return d;
                    if (d.path === path || d.path.startsWith(`${path}/`)) return null;
                    return d;
                  });
                  setFsRefresh((n) => n + 1);
                }}
                onResizeStart={() => {
                  resizingRef.current = true;
                  document.body.classList.add("resizing-sidebar");
                }}
                onPickDomElement={(el) => {
                  setAttachments((prev) => [
                    ...prev,
                    {
                      id: uid(),
                      name: chipLabelForDom(el),
                      path: el.xpath || el.css_path || el.url || "dom",
                      kind: "dom-element",
                      text: formatDomElementForAgent(el),
                    },
                  ]);
                  setToast(t("browserElementAdded"));
                }}
                browserOpenRequest={browserOpenRequest}
                browserSuspended={settingsOpen || Boolean(sandboxUrlPrompt) || Boolean(editRestorePrompt)}
                onWorkspaceMutated={() => setFsRefresh((n) => n + 1)}
                onUndoRestored={handleUndoRestored}
                onToast={setToast}
                mainView={mainView}
                onOpenPlugin={(id) => {
                  setPluginPageId(id);
                  setMainView("chat");
                  setExplorerCollapsed(true);
                  setSettingsOpen(false);
                }}
                onOpenMemory={() => {
                  setPluginPageId(null);
                  setMainView("memory");
                  setSettingsOpen(false);
                }}
                onOpenChat={() => {
                  setPluginPageId(null);
                  setMainView("chat");
                }}
                jobsRunning={shellJobs.filter((j) => j.status === "running").length}
                jobsFocusId={jobsFocusId}
                jobsRefreshKey={jobsTick}
              />
            )}
          />
        ) : (
          <>
            <ActivitySidebar
              t={t}
              sidePanel={sidePanel}
              setSidePanel={setSidePanel}
              explorerCollapsed={explorerCollapsed}
              setExplorerCollapsed={setExplorerCollapsed}
              explorerWidth={explorerWidth}
              fsRefresh={fsRefresh}
              activeWs={activeWs}
              workspaces={workspaces}
              openTabWorkspaces={openTabWorkspaces}
              sessions={historySessions}
              sessionId={sessionId}
              sessionsPage={sessionsPage}
              sessionsTotalPages={sessionsTotalPages}
              sessionsTotal={sessionsTotal}
              navBusy={wsBusy}
              onOpenHistoryPanel={session.openHistoryPanel}
              onRefreshSessions={session.refreshSessions}
              onOpenSession={(id) => {
                const hit = historySessions.find((s) => s.id === id);
                const wanted = desiredWsRef.current;
                if (hit?.workspace && wanted && !sameFolder(hit.workspace, wanted)) return;
                void actions.openSession(id, {
                  workspacePath: hit?.workspace || wanted || activeWs?.path || "",
                });
              }}
              onNewChat={actions.newChat}
              onSwitchWorkspace={switchToWorkspace}
              onBrowseWorkspace={() => void actions.browseAndSetWorkspace()}
              onForgetWorkspace={forgetWorkspaceEverywhere}
              onDeleteSession={actions.removeSession}
              onOpenSettings={() => dialogs.openSettings()}
              onOpenFile={(file, opts) => openDetail(fileToDetail(file, opts))}
              activeFilePath={detail?.type === "file" ? detail.path : null}
              onFileDeleted={(path) => {
                setDetail((d) => {
                  if (d?.type !== "file") return d;
                  if (d.path === path || d.path.startsWith(`${path}/`)) return null;
                  return d;
                });
                setFsRefresh((n) => n + 1);
              }}
              onResizeStart={() => {
                resizingRef.current = true;
                document.body.classList.add("resizing-sidebar");
              }}
              onPickDomElement={(el) => {
                setAttachments((prev) => [
                  ...prev,
                  {
                    id: uid(),
                    name: chipLabelForDom(el),
                    path: el.xpath || el.css_path || el.url || "dom",
                    kind: "dom-element",
                    text: formatDomElementForAgent(el),
                  },
                ]);
                setToast(t("browserElementAdded"));
              }}
              browserOpenRequest={browserOpenRequest}
              browserSuspended={settingsOpen || Boolean(sandboxUrlPrompt) || Boolean(editRestorePrompt)}
              onWorkspaceMutated={() => setFsRefresh((n) => n + 1)}
              onUndoRestored={handleUndoRestored}
              onToast={setToast}
              mainView={mainView}
              onOpenPlugin={(id) => {
                setPluginPageId(id);
                setMainView("chat");
                setExplorerCollapsed(true);
                setSettingsOpen(false);
              }}
              onOpenMemory={() => {
                setPluginPageId(null);
                setMainView("memory");
                setSettingsOpen(false);
              }}
              onOpenChat={() => {
                setPluginPageId(null);
                setMainView("chat");
              }}
              jobsRunning={shellJobs.filter((j) => j.status === "running").length}
              jobsFocusId={jobsFocusId}
              jobsRefreshKey={jobsTick}
              schedulesCount={scheduleTasks.filter((task) => task.enabled).length}
              schedulesRefreshKey={schedulesTick}
            />
            {mainView === "memory" ? (
              <MemoryLibraryPanel
                t={t}
                onToast={setToast}
                onBack={() => {
                  setPluginPageId(null);
                  setMainView("chat");
                }}
              />
            ) : pluginPageId ? (
              <PluginPage
                id={pluginPageId}
                sessionId={sessionId}
                backLabel={t("pluginUiBack")}
                noUiLabel={t("pluginNoUi")}
                onBack={() => setPluginPageId(null)}
              />
            ) : (
              <>
                <section className="chat pane">
                  <div className="chat-main">
                  <ChatThread
                    t={t}
                    messages={messages}
                    busy={busy}
                    stopping={chat.stoppingRef.current}
                    queuedCount={queued.length}
                    compressState={compressState}
                    detail={detail}
                    editingId={editingId}
                    editDraft={editDraft}
                    copiedId={copiedId}
                    threadRef={threadRef}
                    bottomRef={bottomRef}
                    onSetDetail={openDetail}
                    onSend={sendStable}
                    onStopChat={stopChatStable}
                    onCopyBubble={copyBubbleStable}
                    onStartEditUser={startEditUserStable}
                    onEditDraftChange={setEditDraft}
                    onCancelEdit={cancelEditStable}
                    onRequestSubmitEdit={requestSubmitEditStable}
                    onCtrlClickUrl={onCtrlClickUrl}
                    onToast={onToastStable}
                    askPrompt={askPrompt}
                    askChoice={askChoice}
                    askOtherText={askOtherText}
                    askSubmitting={askSubmitting}
                    onResolveAsk={dialogs.resolveAsk}
                    onAskChoice={setAskChoice}
                    onAskOtherText={setAskOtherText}
                    runningJobs={runningJobs}
                    onOpenJobs={openJobsPanel}
                  />
                  <QuestionRail messages={messages} threadRef={threadRef} />
                  </div>
                  <ComposerBar
                    t={t}
                    locale={locale}
                    input={input}
                    setInput={setInput}
                    attachments={attachments}
                    setAttachments={setAttachments}
                    attachBusy={attachBusy}
                    attachInputRef={attachInputRef}
                    composerRef={composerRef}
                    sessionBinding={sessionBinding}
                    onSessionBindingChange={onSessionBindingChange}
                    busy={busy}
                    chatMode={chatMode}
                    setChatMode={setChatMode}
                    slashOpen={composerMenus.slashOpen}
                    slashItems={composerMenus.slashItems}
                    slashIndex={composerMenus.slashIndex}
                    setSlashIndex={composerMenus.setSlashIndex}
                    atFileOpen={composerMenus.atFileOpen}
                    atFileHits={composerMenus.atFileHits}
                    atFileIndex={composerMenus.atFileIndex}
                    setAtFileIndex={composerMenus.setAtFileIndex}
                    atFileLoading={composerMenus.atFileLoading}
                    queued={queued}
                    activePlan={activePlan}
                    planConfirm={planConfirm}
                    planConfirmSubmitting={planConfirmSubmitting}
                    approval={approval}
                    approvalDiff={approvalDiff}
                    approvalDiffLoading={approvalDiffLoading}
                    ctxPct={ctxPct}
                    ctxWarn={ctxWarn}
                    ctx={ctx}
                    model={model}
                    modelSwitchRole={modelSwitchRole}
                    setModelSwitchRole={setModelSwitchRole}
                    modelSaving={modelSaving}
                    onSend={sendStable}
                    onStopChat={stopChatStable}
                    onApplySlashItem={applySlashItemStable}
                    onApplyAtFile={applyAtFileStable}
                    onAddAttachments={addAttachmentsStable}
                    onClearQueued={clearQueuedStable}
                    onRemoveQueued={removeQueuedStable}
                    onResolvePlanConfirm={dialogs.resolvePlanConfirm}
                    onResolveApproval={dialogs.resolveApproval}
                    onOpenSettings={dialogs.openSettings}
                    onSwitchModelRole={dialogs.switchModelRole}
                    gitRefreshKey={fsRefresh}
                    sessionId={sessionId}
                    workspace={activeWs?.path || null}
                    onOpenReview={onOpenReviewStable}
                  />
                </section>
                {detail && (
                  <DetailPanel
                    t={t}
                    locale={locale}
                    detail={detail}
                    detailWidth={detailWidth}
                    detailDiff={detailDiff}
                    detailDiffLoading={detailDiffLoading}
                    fsRefresh={fsRefresh}
                    sessionId={sessionId}
                    workspace={activeWs?.path || null}
                    messages={messages}
                    onResizeStart={() => {
                      resizingDetailRef.current = true;
                      document.body.classList.add("resizing-sidebar");
                    }}
                    onClose={() => chat.dismissDetail()}
                    onChange={setDetail}
                    onSaveFile={() => void dialogs.saveDetailFile()}
                    onPickUrl={(pick) => setSandboxUrlPrompt(pick)}
                  />
                )}
              </>
            )}
          </>
        )}
      </main>

      {editRestorePrompt && (
        <EditRestoreModal
          t={t}
          onClose={() => setEditRestorePrompt(null)}
          onChatOnly={() => void actions.submitEdit(editRestorePrompt.msgId, false)}
          onWithFiles={() => void actions.submitEdit(editRestorePrompt.msgId, true)}
        />
      )}
      {settingsOpen && (
        <SettingsModal
          t={t}
          locale={locale}
          theme={theme}
          density={density}
          setTheme={setTheme}
          setLocale={setLocale}
          setDensity={setDensity}
          uiMode={uiMode}
          setUiMode={applyUiMode}
          settingsTab={settingsTab}
          setSettingsTab={setSettingsTab}
          onClose={() => setSettingsOpen(false)}
          onOpenPlugin={(id) => {
            setSettingsOpen(false);
            // Plugin pages are workbench surfaces; opening one from social
            // mode would set state the social shell never renders.
            if (uiMode === "social") applyUiMode("workbench");
            setPluginPageId(id);
            setMainView("chat");
            setExplorerCollapsed(true);
          }}
          activeWs={activeWs}
          workspaces={workspaces}
          wsBusy={wsBusy}
          onBrowseWorkspace={actions.browseAndSetWorkspace}
          onSwitchWorkspace={(path) => {
            if (uiMode === "social") {
              window.dispatchEvent(
                new CustomEvent("sidekick-social-bind-workspace", { detail: { path } }),
              );
              void actions.adoptWorkspace(path);
              return;
            }
            switchToWorkspace(path);
          }}
          onForgetWorkspace={forgetWorkspaceEverywhere}
          sessions={historySessions}
          model={model}
          modelSaving={modelSaving}
          onModelChange={setModel}
          onModelSave={dialogs.applyModel}
          subs={subs}
          live={live}
          accountUser={accountUser}
          onAccountChange={setAccountUser}
          onToast={(msg) => setToast(msg)}
          autoApproveTools={Boolean(health?.auto_approve_tools)}
          autoApproveBusy={dialogs.autoApproveBusy}
          onToggleAutoApprove={(enabled) => void dialogs.toggleAutoApprove(enabled)}
          codeVerifyMode={health?.code_verify_mode || "hint"}
          codeVerifyScope={health?.code_verify_scope || "account"}
          onChangeCodeVerify={(mode, scope) => {
            void savePrefs({ code_verify_mode: mode, code_verify_scope: scope })
              .then((res) =>
                setHealth((h) =>
                  h
                    ? {
                        ...h,
                        code_verify_mode: res.code_verify_mode,
                        code_verify_scope: res.code_verify_scope,
                      }
                    : h,
                ),
              )
              .catch(() => undefined);
          }}
          onOpenSubagent={(sub) => {
            setSettingsOpen(false);
            openDetail({ type: "subagent", subagent: sub });
          }}
          onSkillsChanged={() => {
            void fetchSkills().then(setSkills).catch(() => undefined);
          }}
          onLogout={async () => {
            await authLogout();
            setAccountUser(null);
            setAuthPhase("login");
            setSessionId(null);
            setMessages([]);
            setActiveWs(null);
          }}
        />
      )}
      {bootReady && authPhase === "ok" ? <PluginHotkeys /> : null}
      {bootReady && authPhase === "ok" ? <PluginOverlay sessionId={sessionId} /> : null}
    </div>
  );
}
