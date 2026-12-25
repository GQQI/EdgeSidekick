/**
 * Social group/DM send + multi-agent turn loops.
 * Extracted from SocialShell to keep the shell as an orchestrator.
 */
import { streamChat } from "../api";
import { absorbReasoningStream } from "../utils/streamRepeats";
import { loadLocale } from "../i18n";
import { buildSocialBackendMessage, extractOwnReply, stripAgentTags } from "./buildPrompt";
import {
  applyHarnessOutcome,
  diagnoseHarness,
  formatHarnessContract,
  formatHarnessNotice,
  isDiscussionRequest,
  planCollaboration,
  type CollaborationPlan,
} from "./harness";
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
import { analyzeGroupIntent } from "./groupIntent";
import {
  buildGroupBrief,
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
  extractNominees,
  agentsConfirmedUserTaskDone,
  agentAsksForUserInput,
  msgFingerprint,
  isNearDuplicateBubble,
  findHandoffAgentIds,
  findPendingDiscussIds,
  discussHasOwner,
  resolveExecSlots,
  coordinationAsksInText,
  formatGroupDiscussionMessage,
  sharedFileFromToolEvent,
} from "./turnLogic";
import {
  applyAgentOutcome,
  emptyBoard,
  commitConsensusFacts,
  autoExtractFacts,
  beginWorkingRound,
  bumpWorkingEntry,
  commitRound,
  applyStandingRules,
  formatBoardForPrompt,
  parseAgentDecision,
  parseStandingRules,
  summarizeReply,
  cleanDisplayText,
} from "./sharedBoard";
import { appendRlTransition, applyOutcome, abstractWorkflow, classifySituation, ensureStrategy } from "./strategy";
import {
  appendAgentMemory,
  formatAgentMemoryForPrompt,
  saveSocialStore,
  uid,
  getGroupBoard,
  setGroupBoard,
  getDmActiveSession,
  getDmStreamNonce,
  parseMentions,
  resolveGroupTurn,
  dmMemoryContext,
} from "./store";
import { isWorkbenchLinkedAgent } from "./workbenchBridge";
import { isActiveAgentPhase } from "./agentLive";
import type { SocialChatMsg } from "./types";
import type { SocialSendHost } from "./shellSendTypes";
import type { SendEnv } from "./shellSendEnv";
import { makeRunOne } from "./shellRunOne";
import { makeRunFreeGroupLoop } from "./shellFreeLoop";
import { makeRunDiscussTurn } from "./shellDiscuss";
import { runDiscussExecuteFlow } from "./shellSendDiscussFlow";
import {
  applyPauseForUserInput,
  commitBoardFromWaveSlots,
  commitGroupMessageInto,
  commitSharedFileInto,
  confirmationTextFor,
  diagnoseCurrentHarness,
  finalizeSocialSendTurn,
  flushSlotsToCommitted as flushSlotsHelper,
  makeJudgeWhetherToSpeak,
  makeNoteAgentActivity,
  makeRememberWork,
  makeWriteThreadMessages,
  runPaint,
  yieldToForegroundDmTurn,
} from "./shellSendHelpers";
export type { SocialSendHost } from "./shellSendTypes";

export function createSocialSend(host: SocialSendHost): () => Promise<void> {
  return async function send() {
    const {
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
    } = host;

  const env = {} as SendEnv;


  const raw = input.trim();
  if ((!raw && attachments.length === 0) || !threadKey) return;
  if (view.kind !== "group" && view.kind !== "dm") return;
  // Group chat: a new user message interrupts the running round (the old
  // round is aborted below and can no longer write). DMs keep waiting.
  if (threadBusy && view.kind !== "group") return;

  const quoteText = quote;
  const pendingAttachments = attachments;
  const text = buildTextWithAttachments(
    (quoteText ? `【引用】\n${quoteText}\n【/引用】\n\n` : "") + (raw || t("socialAttach")),
  );
  const userMsg: SocialChatMsg = {
    id: uid("m"),
    role: "user",
    text: raw || pendingAttachments.map((a) => a.name).join(", "),
    quote: quoteText || undefined,
    attachments: pendingAttachments.map((a) => ({ name: a.name, path: a.path, kind: a.kind })),
    at: Date.now(),
  };
  setQuote(null);
  // Coordination cards are transient status/audit UI, never conversational
  // history for the next model turn.
  const hist = [
    ...messages
      .filter((m) => !m.readingStatus)
      .map((m) =>
        m.streaming || m.reasoningStreaming || m.reading
          ? { ...m, streaming: false, reasoningStreaming: false, reading: false }
          : m,
      ),
    userMsg,
  ];
  // The same transcript the free loop uses, without UI-only status rows.
  const intentHistory: ChatLine[] = hist
    .filter(
      (m) =>
        (m.role === "user" || m.role === "agent") &&
        String(m.text || "").trim(),
    )
    .map((m) => ({
      id: m.id,
      role: m.role === "user" ? "user" : "agent",
      agentId: m.agentId,
      agentName: m.agentName,
      text: m.role === "user" && m.id === userMsg.id ? text : String(m.text || ""),
    }));
  setThreadMessages(threadKey, hist);
  setInput("");
  setAttachments([]);
  setMentionOpen(false);
  const key = threadKey;
  const currentWorkSite = () => (workLogsRef.current[key] || []).slice(-6).join("\n");
  const rememberWork = makeRememberWork({
    key,
    workLogsRef,
    patchStore,
  });
  browserUserClosedRef.current = false;
  browserHoldRef.current = false;
  setBusyThreads((prev) => ({ ...prev, [key]: true }));

  const rosterForPrompt =
    view.kind === "group" && activeGroup ? groupMembers(activeGroup) : agents;
  // Chat: every member reads each new message and may answer.
  // A work order still stays with one operator.
  const groupId = view.kind === "group" ? view.groupId : null;
  const turn =
    view.kind === "group"
      ? resolveGroupTurn(raw || text, rosterForPrompt)
      : null;
  const mentioned = turn?.addressed || parseMentions(raw || text, rosterForPrompt);
  const mentionedIds = new Set(mentioned.map((a) => a.id));
  // 「继续执行」没有新的点名时，还是交给刚才说话的那个人，不要换人。
  if (mentionedIds.size === 0 && !turn?.everyone && isContinuationRequest(raw || text)) {
    const lastSpeakerId = [...messages]
      .reverse()
      .find((row) => row.role === "agent" && row.agentId && !row.readingStatus)?.agentId;
    if (lastSpeakerId && rosterForPrompt.some((agent) => agent.id === lastSpeakerId)) {
      mentionedIds.add(lastSpeakerId);
    }
  }
  // 「谁写的谁来改」指向已经做过这件事的人，不要按职责再挑一个调试或审查。
  if (view.kind === "group" && mentionedIds.size === 0 && !turn?.everyone && isAuthorCallback(raw || text)) {
    const authorId = resolveAuthorId(
      rosterForPrompt,
      groupId ? getGroupBoard(store, groupId).tasks : [],
      workLogsRef.current[key] || [],
      messages,
    );
    if (authorId) mentionedIds.add(authorId);
  }
  const executionRequested = view.kind === "group" && isExecutionRequested(raw || text);
  const directAnswerTurn =
    view.kind === "group" && isDirectAnswerTurn(raw || text, mentioned.length) && !turn?.everyone;
  const lightweightSocialTurn =
    view.kind === "group" && isLightweightSocialTurn(raw || text) && !turn?.everyone;
  const collectiveGreeting = view.kind === "group" && isCollectiveGreeting(raw || text);
  const multiVoice =
    view.kind === "group" &&
    (collectiveGreeting ||
      Boolean(turn?.everyone) ||
      isDiscussionRequest(raw || text) ||
      /大家都|各位都|每个人|所有人|分别说|各自|一起说|都回复|都回答/.test(raw || text));
  const scheduleRequest = isScheduleRequest(raw || text);
  const targets =
    view.kind === "dm"
      ? activeAgent
        ? [activeAgent]
        : []
      : turn
        ? turn.targets
        : rosterForPrompt;
  // Group: @ names a lead. Every member still sees the message and may stay silent.
  const optionalReply = view.kind === "group" ? Boolean(turn?.optionalReply) : false;
  const turnExclusive = Boolean(turn?.exclusive);
  const addressedNames = (turn?.addressed || mentioned).map((a) => a.name);

  if (!targets.length) {
    setBusyThreads((prev) => {
      const n = { ...prev };
      delete n[key];
      return n;
    });
    onToast(t("socialEmptyReply"));
    return;
  }

  type Slot = {
    id: string;
    agent: (typeof targets)[number];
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
  const slots: Slot[] = targets.map((agent) => ({
    id: uid("m"),
    agent,
    text: "",
    // Group members start idle.  The decision pass wakes one at a time so
    // the status row describes the member currently evaluating the message,
    // rather than incorrectly claiming the whole group is executing.
    streaming: view.kind !== "group",
    silent: view.kind === "group",
    decided: false,
    replyConfirmed: false,
    reasoning: "",
    reasoningStreaming: false,
    stage: view.kind === "group" ? "reading" : "executing",
  }));
  const noteAgentActivity = makeNoteAgentActivity({
    isGroup: () => view.kind === "group",
    setAgentLive,
  });
  // Work assignments keep one owner. Conversation asks the whole roster.
  // Greetings and ordinary chat are a shared floor. One speaker is only
  // for a work order, where a second mouth would repeat the same job.
  const reactionFloor = view.kind === "group" && !executionRequested;
  const directAnswerAgentId =
    directAnswerTurn && mentionedIds.size === 0 && !reactionFloor
      ? pickSoloSpeaker(slots.map((slot) => slot.agent), raw || text)?.id
      : undefined;
  const singleVoice = view.kind === "group" && !multiVoice && mentionedIds.size === 0 && !reactionFloor;
  const soloSpeakerId = singleVoice
    ? directAnswerAgentId || pickSoloSpeaker(slots.map((slot) => slot.agent), raw || text)?.id
    : undefined;
  if (view.kind === "group") {
    setAgentLive((prev) => {
      const next = { ...prev };
      for (const slot of slots) {
        next[slot.agent.id] = {
          phase: "reading",
          tools: [],
          activity: [{ id: uid("activity"), kind: "read", detail: "已收到消息，各自判断要不要回复", at: Date.now() }],
          summary: "正在读取本轮消息…",
          updatedAt: Date.now(),
        };
      }
      return next;
    });
  }

  // Per-thread controllers so a group turn and a DM can run together;
  // starting one must not steal / null the other's AbortController.
  try {
    abortByThreadRef.current[key]?.abort();
  } catch {}
  const ac = new AbortController();
  abortByThreadRef.current[key] = ac;
  /** Set when we pause for the human — late stream deltas must not revive「思考中」. */
  let turnPaused = false;
  const pauseForUserInput = (agentName: string, text: string, force = false): boolean =>
    applyPauseForUserInput({
      ac,
      getTurnPaused: () => turnPaused,
      setTurnPaused: (v) => {
        turnPaused = v;
      },
      force,
      text,
      agentName,
      slots,
      setAgentLive,
      committedMsgs,
      paint,
    });
  const confirmationText = (agentId: string, spoken: string) =>
    confirmationTextFor(agentId, spoken, committedMsgs);

  const sendEpoch = clearEpochRef.current[key] || 0;
  const { isSuperseded, isStaleSend, writeThreadMessages } = makeWriteThreadMessages({
    key,
    sendEpoch,
    clearEpochRef,
    abortByThreadRef,
    ac,
    setStore,
    saveSocialStore,
  });

  // Plan-wave bubbles stay visible while execute wave runs with new slot ids.
  let committedMsgs: Array<{
    id: string;
    role: "agent";
    agentId: string;
    agentName: string;
    text: string;
    streaming: boolean;
    reading: boolean;
    attachments?: Array<{ name: string; path: string; kind?: string }>;
    reasoning?: string;
    reasoningStreaming?: boolean;
    browserUrl?: string;
    browserBusy?: boolean;
    at: number;
  }> = [];
  const harnessNotices: Array<{ id: string; role: "system"; text: string; at: number; collaboration: true }> = [];
  // The model's structured TurnIntent decides work vs. chat. No phrase lists.
  let preplannedHarness: CollaborationPlan | null = null;
  let workThroughHarness = false;
  let freeGroupMode: boolean = view.kind === "group";
  let freeStatus = freeGroupMode ? `${targets.length} 位成员已看到消息…` : "";
  /** Set while one member writes its reply inside the free-form loop. */
  let freeReply: null | {
    history: SocialChatMsg[];
    latest: { author: string; isUser: boolean; text: string };
    addressed: boolean;
    step?: { index: number; total: number; task: string; nextName?: string };
    brief?: boolean;
    everyone?: boolean;
    mustAnswer?: boolean;
    tools: boolean;
  } = null;
  let harnessPlan: CollaborationPlan | null = null;
  let harnessRepair = "";
  let harnessRepaired = false;
  let harnessPrior: ReturnType<typeof diagnoseHarness> | null = null;
  const sharedFileKeys = new Set<string>();
  const commitGroupMessage = (slot: Slot, message: string) =>
    commitGroupMessageInto(committedMsgs as any, slot, message);
  const commitSharedFileMessage = (slot: Slot, path: string) => {
    if (view.kind !== "group") return false;
    const result = commitSharedFileInto(committedMsgs as any, sharedFileKeys, slot, path);
    if (result.ok && result.cleanPath) {
      noteAgentActivity(slot.agent, "tool", `已共享文件：${result.cleanPath}`);
    }
    return result.ok;
  };
  const flushSlotsToCommitted = () => flushSlotsHelper(slots, committedMsgs as any);
  const readingStatusId = `reading-${key}`;
  const paint = () =>
    runPaint({
      isStaleSend,
      slots,
      committedMsgs: committedMsgs as any,
      optionalReply,
      freeGroupMode,
      freeStatus,
      turnPaused,
      harnessNotices,
      hist,
      readingStatusId,
      writeThreadMessages,
      threadScrollerRef,
    });
  paint(); // one shared reading status line — no per-agent bubbles yet


  let liveBoard = groupId ? getGroupBoard(store, groupId) : null;
  if (groupId && liveBoard && optionalReply) {
    liveBoard = beginWorkingRound(liveBoard, raw || text, targets);
    patchStore((prev) => setGroupBoard(prev, groupId, liveBoard!));
  }

  let peerDiscuss: Array<{ agentId: string; agentName: string; text: string }> = [];
  const yieldToForegroundDm = async () =>
    yieldToForegroundDmTurn({
      key,
      ac,
      threadKeyRef,
      busyThreadsRef,
    });

  env.ac = ac;
  env.activeGroup = activeGroup;
  env.addressedNames = addressedNames;
  env.browserHoldRef = browserHoldRef;
  env.browserUserClosedRef = browserUserClosedRef;
  env.chatWorkspacePath = chatWorkspacePath;
  env.collectiveGreeting = collectiveGreeting;
  env.commitSharedFileMessage = commitSharedFileMessage;
  env.committedMsgs = committedMsgs;
  env.currentWorkSite = currentWorkSite;
  env.directAnswerAgentId = directAnswerAgentId;
  env.directAnswerTurn = directAnswerTurn;
  Object.defineProperty(env, 'freeReply', {
    get() { return freeReply; },
    set(v) { freeReply = v; },
    enumerable: true,
    configurable: true,
  });
  env.groupId = groupId;
  env.groups = groups;
  Object.defineProperty(env, 'harnessPlan', {
    get() { return harnessPlan; },
    set(v) { harnessPlan = v; },
    enumerable: true,
    configurable: true,
  });
  Object.defineProperty(env, 'harnessRepair', {
    get() { return harnessRepair; },
    set(v) { harnessRepair = v; },
    enumerable: true,
    configurable: true,
  });
  env.isStaleSend = isStaleSend;
  env.key = key;
  env.lightweightSocialTurn = lightweightSocialTurn;
  Object.defineProperty(env, 'liveBoard', {
    get() { return liveBoard; },
    set(v) { liveBoard = v; },
    enumerable: true,
    configurable: true,
  });
  env.mentionedIds = mentionedIds;
  env.messages = messages;
  env.noteAgentActivity = noteAgentActivity;
  env.onOpenBrowserUrl = onOpenBrowserUrl;
  env.onSessionId = onSessionId;
  env.onToast = onToast;
  env.openSocialBrowserSidebar = openSocialBrowserSidebar;
  env.optionalReply = optionalReply;
  env.paint = paint;
  env.patchStore = patchStore;
  env.pauseForUserInput = pauseForUserInput;
  env.peerDiscuss = peerDiscuss;
  env.raw = raw;
  env.rememberWork = rememberWork;
  env.rewardNotesFor = rewardNotesFor;
  env.rosterForPrompt = rosterForPrompt;
  env.scheduleRequest = scheduleRequest;
  env.sessionId = sessionId;
  env.setAgentLive = setAgentLive;
  env.setBrowserCard = setBrowserCard;
  env.setCtx = setCtx;
  env.setCtxByAgent = setCtxByAgent;
  env.soloSpeakerId = soloSpeakerId;
  env.store = store;
  env.t = t;
  env.targets = targets;
  env.text = text;
  env.threadKey = threadKey;
  env.threadKeyRef = threadKeyRef;
  env.turn = turn;
  Object.defineProperty(env, 'turnPaused', {
    get() { return turnPaused; },
    set(v) { turnPaused = v; },
    enumerable: true,
    configurable: true,
  });
  env.view = view;
  env.yieldToForegroundDm = yieldToForegroundDm;
  const runOne = makeRunOne(env);
  env.runOne = runOne;

  const commitBoardFromSlots = (waveSlots: Slot[]) => {
    const board = commitBoardFromWaveSlots({
      groupId,
      liveBoard,
      waveSlots,
      targetsLen: targets.length,
      rawOrText: raw || text,
      patchStore,
    });
    if (board) liveBoard = board;
  };

  /**
   * Free-form group chat: every new message (user or member) → every other
   * member decides reply / silent with the full history → one reply at a
   * time → repeat until a message gets no volunteer, a cap, or an abort.
   */
  env.ac = ac;
  env.chatWorkspacePath = chatWorkspacePath;
  env.commitGroupMessage = commitGroupMessage;
  env.committedMsgs = committedMsgs;
  env.confirmationText = confirmationText;
  env.currentWorkSite = currentWorkSite;
  Object.defineProperty(env, 'freeReply', {
    get() { return freeReply; },
    set(v) { freeReply = v; },
    enumerable: true,
    configurable: true,
  });
  Object.defineProperty(env, 'freeStatus', {
    get() { return freeStatus; },
    set(v) { freeStatus = v; },
    enumerable: true,
    configurable: true,
  });
  env.groupId = groupId;
  env.harnessNotices = harnessNotices;
  env.hist = hist;
  env.isStaleSend = isStaleSend;
  Object.defineProperty(env, 'liveBoard', {
    get() { return liveBoard; },
    set(v) { liveBoard = v; },
    enumerable: true,
    configurable: true,
  });
  env.messages = messages;
  env.noteAgentActivity = noteAgentActivity;
  env.paint = paint;
  env.patchStore = patchStore;
  env.pauseForUserInput = pauseForUserInput;
  env.raw = raw;
  env.rosterForPrompt = rosterForPrompt;
  env.setAgentLive = setAgentLive;
  env.slots = slots;
  env.t = t;
  env.text = text;
  env.turn = turn;
  Object.defineProperty(env, 'turnPaused', {
    get() { return turnPaused; },
    set(v) { turnPaused = v; },
    enumerable: true,
    configurable: true,
  });
  env.userMsg = userMsg;
  const runFreeGroupLoop = makeRunFreeGroupLoop(env);

  const currentHarnessDiagnosis = () =>
    diagnoseCurrentHarness({
      harnessPlan,
      liveBoard,
      slots,
      committedMsgs: committedMsgs as any,
    });

  try {
    // The model reads every group message once. Its action/pipeline fields
    // decide the work harness; everything else stays in the free chat loop.
    // No executionRequested / reactionFloor guard: those are legacy heuristics
    // and must not bypass the model decision.
    if (view.kind === "group") {
      freeStatus = "正在理解你的消息…";
      paint();
      const groupIntent = await analyzeGroupIntent({
        roster: rosterForPrompt,
        history: intentHistory,
        userText: text,
        groupId: groupId || "",
        workspacePath: chatWorkspacePath || undefined,
        signal: ac.signal,
        isStale: isStaleSend,
        onStatus: (status) => {
          freeStatus = status;
          paint();
        },
      });
      if (isStaleSend() || ac.signal.aborted) return;
      env.precomputedTurnIntent = groupIntent;
      workThroughHarness = Boolean(groupIntent.action || groupIntent.pipeline);
      if (workThroughHarness) {
        // The model may name the audience in prose without @; use both.
        const workMemberIds = new Set([...mentionedIds, ...(groupIntent.memberIds || [])]);
        preplannedHarness = planCollaboration(text, rosterForPrompt, {
          playbook: store.harness,
          mentionedIds: workMemberIds,
          collab: activeGroup?.collabMode !== false,
          work: true,
          leadId: groupIntent.leadId,
          pipeline: groupIntent.pipeline,
        });
        harnessPlan = preplannedHarness;
      }
      freeGroupMode = view.kind === "group" && !workThroughHarness;
      freeStatus = workThroughHarness ? "" : "已理解这条消息，正在请成员判断…";
      paint();
    }
    if (freeGroupMode) {
      await runFreeGroupLoop();
    } else {
    // Wave 1 DISCUSS (open floor): tools off — agents talk / hand off / claim TASKs.
    // Multi-round sequential discuss: first full pass, then follow-ups for
    // @确认 / nominees until someone accepts or we hit the round cap.
    peerDiscuss = [];
    const discussRoster = rosterForPrompt.map((a) => ({ id: a.id, name: a.name }));
    const judgeWhetherToSpeak = makeJudgeWhetherToSpeak({
      getPeerDiscuss: () => peerDiscuss,
      messages,
      collectiveGreeting,
      rawOrText: raw || text,
      mentionedIds,
      turn,
      noteAgentActivity,
      currentWorkSite,
      groupId,
      ac,
      isStaleSend,
      chatWorkspacePath,
      streamChat,
      buildSpeakJudgePrompt,
      isLightweightSocialTurn,
      isCapabilityQuestion,
      parseSpeakVerdict,
    });
  env.ac = ac;
  env.commitGroupMessage = commitGroupMessage;
  env.committedMsgs = committedMsgs;
  env.confirmationText = confirmationText;
  env.judgeWhetherToSpeak = judgeWhetherToSpeak;
  env.noteAgentActivity = noteAgentActivity;
  env.paint = paint;
  env.peerDiscuss = peerDiscuss;
  env.setAgentLive = setAgentLive;
  env.slots = slots;
  env.t = t;
  env.text = text;
  env.turn = turn;
  Object.defineProperty(env, 'turnPaused', {
    get() { return turnPaused; },
    set(v) { turnPaused = v; },
    enumerable: true,
    configurable: true,
  });
  const runDiscussTurn = makeRunDiscussTurn(env);

    await runDiscussExecuteFlow({
      get harnessPlan() { return harnessPlan; },
      set harnessPlan(v) { harnessPlan = v; },
      get harnessRepair() { return harnessRepair; },
      set harnessRepair(v) { harnessRepair = v; },
      get harnessRepaired() { return harnessRepaired; },
      set harnessRepaired(v) { harnessRepaired = v; },
      get harnessPrior() { return harnessPrior; },
      set harnessPrior(v) { harnessPrior = v; },
      get turnPaused() { return turnPaused; },
      set turnPaused(v) { turnPaused = v; },
      get peerDiscuss() { return peerDiscuss; },
      set peerDiscuss(v) { peerDiscuss = v; },
      get liveBoard() { return liveBoard; },
      set liveBoard(v) { liveBoard = v; },
      // Reuse the plan that already chose the harness path; null/undefined
      // leaves the flow's own DM/legacy planning untouched.
      presetHarnessPlan: workThroughHarness ? preplannedHarness : undefined,
      view, raw, text, slots, ac, paint, pauseForUserInput, confirmationText,
      discussRoster,
      harnessNotices, rosterForPrompt, store, mentionedIds, messages, activeGroup,
      executionRequested, lightweightSocialTurn, collectiveGreeting, directAnswerTurn,
      scheduleRequest, multiVoice, reactionFloor, optionalReply, turnExclusive, turn,
      soloSpeakerId, targets, groups, groupId, addressedNames,
      runDiscussTurn, runOne, commitBoardFromSlots, flushSlotsToCommitted, commitGroupMessage,
      noteAgentActivity, setAgentLive, currentHarnessDiagnosis, committedMsgs,
      uid, formatHarnessNotice, loadLocale,
      isCapabilityQuestion, isDiscussionRequest, isGroupGreeting, isAuthorCallback, resolveAuthorId,
      agentAsksForUserInput, agentsConfirmedUserTaskDone, hasUnfinishedActionCommitment,
      canRunTasksInParallel, dutyScore, maxReactionTurns, planReactionOrder,
      extractNominees, findHandoffAgentIds, findPendingDiscussIds, discussHasOwner,
      resolveExecSlots, tasksClaimedInText, cleanDisplayText, isNearDuplicateBubble, msgFingerprint,
      isActiveAgentPhase, isStaleSend, yieldToForegroundDm, chatWorkspacePath, sessionId, onSessionId,
      key, hist, userMsg, directAnswerAgentId,
    });
    } // end DM / legacy path
  } finally {
    finalizeSocialSendTurn({
      isStaleSend,
      isSuperseded,
      setBusyThreads,
      key,
      ac,
      abortByThreadRef,
      threadKeyRef,
      slots,
      committedMsgs: committedMsgs as any,
      browserHoldRef,
      setBrowserCard,
      harnessPlan,
      turnPaused,
      currentHarnessDiagnosis,
      patchStore,
      harnessRepaired,
      harnessPrior,
      applyHarnessOutcome,
      executionRequested,
      rawOrText: raw || text,
      classifySituation,
      abstractWorkflow,
      applyOutcome,
      ensureStrategy,
      appendRlTransition,
      uid,
      paint,
      optionalReply,
      writeThreadMessages,
      hist,
      harnessNotices,
      t,
    });
  }
  };
}
