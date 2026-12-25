/**
 * Pure / parameterized helpers for social send turn painting & commits.
 * Extracted from shellSend so createSocialSend keeps env-bag + runOne/free/discuss wiring.
 */
import { extractOwnReply, stripAgentTags } from "./buildPrompt";
import { diagnoseHarness, type CollaborationPlan } from "./harness";
import {
  agentAsksForUserInput,
  groupTurnStatusLabel,
  isNearDuplicateBubble,
  msgFingerprint,
  workNoteFromTool,
} from "./turnLogic";
import {
  applyAgentOutcome,
  autoExtractFacts,
  bumpWorkingEntry,
  cleanDisplayText,
  commitConsensusFacts,
  commitRound,
  summarizeReply,
} from "./sharedBoard";
import { setGroupBoard, uid } from "./store";
import {
  isActiveAgentPhase,
  type AgentActivityKind,
  type AgentLivePhase,
} from "./agentLive";
import type { SocialChatMsg } from "./types";

export function formatPauseNotice(agentName: string): string {
  return `${agentName || "智能体"}需要你确认或补充信息。已暂停本轮，请在输入框回复后继续。`;
}

export function confirmationTextFor(
  agentId: string,
  spoken: string,
  committedMsgs: Array<{ agentId?: string; text?: string }>,
): string {
  if (agentAsksForUserInput(spoken)) return spoken;
  for (let i = committedMsgs.length - 1; i >= 0; i -= 1) {
    const row = committedMsgs[i];
    if (row.agentId === agentId && agentAsksForUserInput(row.text || "")) return row.text || "";
  }
  return spoken;
}

export type CommitSlot = {
  id: string;
  agent: any;
  text: string;
  silent?: boolean;
  decided?: boolean;
  replyConfirmed?: boolean;
  reasoning?: string;
  reasoningStreaming?: boolean;
  streaming?: boolean;
  browserUrl?: string;
  browserBusy?: boolean;
  stage?: string;
};

export type CommittedAgentMsg = {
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
};

export function commitGroupMessageInto(
  committedMsgs: CommittedAgentMsg[],
  slot: CommitSlot,
  message: string,
): boolean {
  const text = cleanDisplayText(message).trim();
  if (!text || isNearDuplicateBubble(slot.agent.id, text, committedMsgs)) return false;
  committedMsgs.push({
    id: slot.id,
    role: "agent",
    agentId: slot.agent.id,
    agentName: slot.agent.name,
    text,
    streaming: false,
    reading: false,
    reasoning: (slot.reasoning || "").trim() || undefined,
    reasoningStreaming: false,
    at: Date.now(),
  });
  return true;
}

export function commitSharedFileInto(
  committedMsgs: CommittedAgentMsg[],
  sharedFileKeys: Set<string>,
  slot: CommitSlot,
  path: string,
): { ok: boolean; cleanPath?: string } {
  const cleanPath = String(path || "").trim();
  if (!cleanPath) return { ok: false };
  const dedupeKey = `${slot.agent.id}::${cleanPath.toLowerCase()}`;
  if (sharedFileKeys.has(dedupeKey)) return { ok: false };
  sharedFileKeys.add(dedupeKey);
  const name = cleanPath.replace(/\\/g, "/").split("/").filter(Boolean).pop() || cleanPath;
  committedMsgs.push({
    id: uid("m"),
    role: "agent",
    agentId: slot.agent.id,
    agentName: slot.agent.name,
    text: `已将文件共享到群里：${name}`,
    attachments: [{ name, path: cleanPath, kind: "file" }],
    streaming: false,
    reading: false,
    at: Date.now(),
  });
  return { ok: true, cleanPath };
}

export function flushSlotsToCommitted(
  slots: CommitSlot[],
  committedMsgs: CommittedAgentMsg[],
): void {
  const seen = new Set(committedMsgs.map((m) => msgFingerprint(String(m.agentId || ""), String(m.text || ""))));
  const tryPush = (msg: CommittedAgentMsg) => {
    const fp = msgFingerprint(String(msg.agentId || ""), String(msg.text || ""));
    if (fp.endsWith("::") || seen.has(fp)) return false;
    if (isNearDuplicateBubble(String(msg.agentId || ""), String(msg.text || ""), committedMsgs)) return false;
    seen.add(fp);
    committedMsgs.push(msg);
    return true;
  };

  for (const s of slots) {
    if (s.silent) continue;
    const rawText = cleanDisplayText(String(s.text || ""));
    const reason = (s.reasoning || "").trim();
    if (!rawText && !reason) continue;
    if (committedMsgs.some((m) => m.id === s.id || (m.agentId === s.agent.id && m.text === rawText))) {
      s.text = "";
      s.reasoning = "";
      s.streaming = false;
      s.silent = true;
      s.decided = true;
      s.browserUrl = undefined;
      s.browserBusy = undefined;
      s.replyConfirmed = false;
      continue;
    }
    tryPush({
      id: s.id,
      role: "agent",
      agentId: s.agent.id,
      agentName: s.agent.name,
      text: rawText,
      streaming: false,
      reading: false,
      reasoning: reason || undefined,
      reasoningStreaming: false,
      browserUrl: s.browserUrl || undefined,
      browserBusy: s.browserBusy,
      at: Date.now(),
    });
    s.text = "";
    s.reasoning = "";
    s.streaming = false;
    s.silent = true;
    s.decided = true;
    s.browserUrl = undefined;
    s.browserBusy = undefined;
    s.replyConfirmed = false;
  }
}

export function scrollThreadNearBottom(threadScrollerRef: { current: HTMLElement | null }): void {
  requestAnimationFrame(() => {
    const box = threadScrollerRef.current;
    if (!box) return;
    const dist = box.scrollHeight - box.scrollTop - box.clientHeight;
    if (dist > 120) return;
    box.scrollTop = box.scrollHeight;
  });
}

export type PaintArgs = {
  isStaleSend: () => boolean;
  slots: CommitSlot[];
  committedMsgs: CommittedAgentMsg[];
  optionalReply: boolean;
  freeGroupMode: boolean;
  freeStatus: string;
  turnPaused: boolean;
  harnessNotices: Array<{ id: string; role: "system"; text: string; at: number; collaboration?: true }>;
  hist: SocialChatMsg[];
  readingStatusId: string;
  writeThreadMessages: (msgs: SocialChatMsg[]) => void;
  threadScrollerRef: { current: HTMLElement | null };
};

export function runPaint(args: PaintArgs): void {
  const {
    isStaleSend,
    slots,
    committedMsgs,
    optionalReply,
    freeGroupMode,
    freeStatus,
    turnPaused,
    harnessNotices,
    hist,
    readingStatusId,
    writeThreadMessages,
    threadScrollerRef,
  } = args;
  if (isStaleSend()) return;
  const committedIds = new Set(committedMsgs.map((m) => m.id));
  const committedFingerprints = new Set(
    committedMsgs.map((m) => `${m.agentId}::${(m.text || "").trim()}`),
  );
  const replySlots = slots.filter((s) => {
    if (s.silent && !s.browserUrl) return false;
    if ((s as any)._suppressDecisionBubble) return false;
    if (committedIds.has(s.id)) return false;
    const rawPreview = cleanDisplayText(String(s.text || "")).trim();
    if (rawPreview && committedFingerprints.has(`${s.agent.id}::${rawPreview}`)) return false;
    if (optionalReply && !s.replyConfirmed && !(s.decided && !s.silent) && !s.browserUrl) return false;
    const rawText = cleanDisplayText(
      s.decided
        ? String(s.text || "")
        : String(extractOwnReply(s.text, s.agent.name) || stripAgentTags(s.text || "") || ""),
    );
    const reason = s.replyConfirmed || s.decided ? (s.reasoning || "").trim() : "";
    if (s.browserUrl) return true;
    if (s.streaming && s.replyConfirmed && !(s as any)._suppressDecisionBubble) return true;
    if (s.streaming && s.replyConfirmed && (rawText || reason || rawPreview)) return true;
    return !!(rawText || reason);
  });
  const freeSpeaker = freeGroupMode ? slots.find((s) => s.streaming && s.stage === "executing") : undefined;
  const freeActivity = freeSpeaker ? String((freeSpeaker as { activityText?: string }).activityText || "").trim() : "";
  const statusLabel = freeGroupMode
    ? freeSpeaker
      ? `${freeSpeaker.agent.name}${freeActivity ? `：${freeActivity}` : " 正在回复…"}`
      : freeStatus
    : groupTurnStatusLabel(
        slots.map((s) => ({
          name: s.agent.name,
          stage: s.stage as any,
          streaming: !!s.streaming,
          activityText: (s as { activityText?: string }).activityText,
        })),
      );
  const statusMsgs = statusLabel
    ? [{ id: readingStatusId, role: "system" as const, text: statusLabel, readingStatus: true, at: Date.now() }]
    : [];
  if (isStaleSend()) return;
  writeThreadMessages([
    ...hist,
    ...harnessNotices,
    ...committedMsgs,
    ...replySlots.map((s) => {
      const rawText = cleanDisplayText(
        s.decided
          ? String(s.text || "")
          : String(extractOwnReply(s.text, s.agent.name) || stripAgentTags(s.text || "") || ""),
      );
      const reason = s.replyConfirmed || s.decided ? (s.reasoning || "").trim() : "";
      return {
        id: s.id,
        role: "agent" as const,
        agentId: s.agent.id,
        agentName: s.agent.name,
        text: rawText,
        streaming: !!s.streaming,
        reading: false,
        reasoning: reason || undefined,
        reasoningStreaming: !turnPaused && !!s.reasoningStreaming && !!(s.replyConfirmed || s.decided),
        browserUrl: s.browserUrl || undefined,
        browserBusy: s.browserBusy,
        at: Date.now(),
      };
    }),
    ...statusMsgs,
  ] as SocialChatMsg[]);
  scrollThreadNearBottom(threadScrollerRef);
}

export function applyPauseForUserInput(opts: {
  ac: AbortController;
  getTurnPaused: () => boolean;
  setTurnPaused: (v: boolean) => void;
  force: boolean;
  text: string;
  agentName: string;
  slots: CommitSlot[];
  setAgentLive: (fn: (prev: any) => any) => void;
  committedMsgs: any[];
  paint: () => void;
}): boolean {
  const {
    ac,
    getTurnPaused,
    setTurnPaused,
    force,
    text,
    agentName,
    slots,
    setAgentLive,
    committedMsgs,
    paint,
  } = opts;
  if (ac.signal.aborted || getTurnPaused()) return true;
  if (!force && !agentAsksForUserInput(text)) return false;
  setTurnPaused(true);
  try {
    ac.abort();
  } catch {}
  for (const s of slots) {
    s.streaming = false;
    s.reasoningStreaming = false;
    if (s.stage === "reading" || s.stage === "queued" || s.stage === "deciding") s.stage = "done";
    if (!s.decided) {
      s.decided = true;
      s.silent = !String(s.text || "").trim();
    }
  }
  setAgentLive((prev: any) => {
    const next: typeof prev = { ...prev };
    for (const id of Object.keys(next)) {
      const cur = next[id];
      if (!cur) continue;
      next[id] = {
        ...cur,
        phase: isActiveAgentPhase(cur.phase) ? "done" : cur.phase,
        summary: isActiveAgentPhase(cur.phase) ? "已暂停，等待你回复" : cur.summary,
        updatedAt: Date.now(),
      };
    }
    return next;
  });
  const notice = {
    id: uid("sys"),
    role: "system" as const,
    text: formatPauseNotice(agentName),
    at: Date.now(),
  };
  try {
    committedMsgs.push(notice as any);
    paint();
  } catch {}
  return true;
}

export function commitBoardFromWaveSlots(opts: {
  groupId: string | null;
  liveBoard: any;
  waveSlots: CommitSlot[];
  targetsLen: number;
  rawOrText: string;
  patchStore: (fn: (prev: any) => any) => void;
}): any | null {
  const { groupId, liveBoard, waveSlots, targetsLen, rawOrText, patchStore } = opts;
  if (!groupId || !liveBoard) return null;
  let board = liveBoard;
  for (const s of waveSlots) {
    const tasks = ((s as any)._tasks as string[]) || [];
    const doneTasks = ((s as any)._doneTasks as string[]) || [];
    board = applyAgentOutcome(
      board,
      s.agent,
      {
        action: s.silent ? "silent" : "reply",
        text: s.text || "",
        facts: [],
        tasks,
        doneTasks,
        forgetFacts: [],
      },
      { autoExtract: false, writeFacts: false },
    );
    board = bumpWorkingEntry(board, {
      agentId: s.agent.id,
      agentName: s.agent.name,
      action: s.silent ? "silent" : "reply",
      summary: s.silent ? "" : summarizeReply(stripAgentTags(s.text)),
      at: Date.now(),
    });
  }
  const proposals = waveSlots.map((s) => {
    const explicit = ((s as any)._facts as string[]) || [];
    const extracted = !s.silent && explicit.length === 0 ? autoExtractFacts(s.text || "") : [];
    return { agent: s.agent, facts: [...explicit, ...extracted] };
  });
  board = commitConsensusFacts(board, proposals, Math.max(waveSlots.length, targetsLen));
  board = commitRound(board, rawOrText);
  patchStore((prev) => setGroupBoard(prev, groupId, board));
  return board;
}

export function diagnoseCurrentHarness(opts: {
  harnessPlan: CollaborationPlan | null;
  liveBoard: any;
  slots: CommitSlot[];
  committedMsgs: CommittedAgentMsg[];
}): ReturnType<typeof diagnoseHarness> | null {
  const { harnessPlan, liveBoard, slots, committedMsgs } = opts;
  if (!harnessPlan) return null;
  return diagnoseHarness({
    plan: harnessPlan,
    openTasks: (liveBoard?.tasks || []).filter((task: any) => task.status === "open").length,
    agentResults: slots.map((s) => ({
      agentId: s.agent.id,
      role: harnessPlan.assignments.find((item) => item.agentId === s.agent.id)?.role || "other",
      texts: [
        ...committedMsgs.filter((m) => m.agentId === s.agent.id).map((m) => String(m.text || "")),
        cleanDisplayText(String(s.text || "")),
      ]
        .map((item) => item.trim())
        .filter(Boolean),
      goalSatisfied: (s as { _goalKnown?: boolean })._goalKnown
        ? (s as { _goalSatisfied?: boolean })._goalSatisfied === true
        : null,
      goalBlocked: Boolean(
        (s as { _goalKnown?: boolean })._goalKnown && (s as { _goalBlocked?: boolean })._goalBlocked,
      ),
      toolErrors: Number((s as { _toolErrors?: number })._toolErrors || 0),
    })),
  });
}

export function makeNoteAgentActivity(opts: {
  isGroup: () => boolean;
  setAgentLive: (fn: (prev: any) => any) => void;
}) {
  const { isGroup, setAgentLive } = opts;
  return (
    agent: { id?: string; name: string },
    kind: AgentActivityKind,
    detail: string,
  ) => {
    if (!isGroup() || !agent.id) return;
    const clean = String(detail || "").replace(/\s+/g, " ").trim();
    if (!clean) return;
    setAgentLive((prev: any) => {
      const current = prev[agent.id!] || {
        phase: "reading" as AgentLivePhase,
        tools: [],
        updatedAt: Date.now(),
      };
      const activity = [...(current.activity || [])];
      const last = activity[activity.length - 1];
      if (last && last.kind === kind) {
        last.detail = clean.slice(0, 180);
        last.at = Date.now();
      } else {
        activity.push({ id: uid("activity"), kind, detail: clean.slice(0, 180), at: Date.now() });
      }
      return {
        ...prev,
        [agent.id!]: { ...current, activity: activity.slice(-24), updatedAt: Date.now() },
      };
    });
  };
}

export function makeRememberWork(opts: {
  key: string;
  workLogsRef: { current: Record<string, string[]> };
  patchStore: (fn: (prev: any) => any) => void;
}) {
  const { key, workLogsRef, patchStore } = opts;
  return (
    who: string,
    toolName: string,
    data: { args?: Record<string, unknown> | string; preview?: string; result?: string; content?: string; ok?: boolean; error?: unknown },
  ) => {
    let args = data?.args;
    if (typeof args === "string") {
      try {
        args = JSON.parse(args) as Record<string, unknown>;
      } catch {
        args = undefined;
      }
    }
    const note = workNoteFromTool(who, toolName, {
      args: args && typeof args === "object" ? args : undefined,
      preview: String(data?.preview || ""),
      result: String(data?.result || data?.content || ""),
      ok: data?.ok !== false && !data?.error,
    });
    if (!note) return;
    const prev = workLogsRef.current[key] || [];
    if (prev[prev.length - 1] === note) return;
    const next = [...prev, note].slice(-12);
    workLogsRef.current = { ...workLogsRef.current, [key]: next };
    patchStore((s: any) => ({ ...s, workLogs: { ...(s.workLogs || {}), [key]: next } }));
  };
}

export function makeWriteThreadMessages(opts: {
  key: string;
  sendEpoch: number;
  clearEpochRef: { current: Record<string, number> };
  abortByThreadRef: { current: Record<string, AbortController | undefined> };
  ac: AbortController;
  setStore: (fn: (prev: any) => any) => void;
  saveSocialStore: (next: any) => void;
}) {
  const { key, sendEpoch, clearEpochRef, abortByThreadRef, ac, setStore, saveSocialStore } = opts;
  const isSuperseded = () => {
    const current = abortByThreadRef.current[key];
    return Boolean(current && current !== ac);
  };
  const isStaleSend = () => (clearEpochRef.current[key] || 0) !== sendEpoch || isSuperseded();
  const writeThreadMessages = (msgs: SocialChatMsg[]) => {
    if (isStaleSend()) return;
    setStore((prev: any) => {
      if ((clearEpochRef.current[key] || 0) !== sendEpoch || isSuperseded()) return prev;
      const next = structuredClone(prev);
      const scoreById = new Map(
        (prev.threads[key] || []).filter((row: any) => row.score).map((row: any) => [row.id, row.score] as const),
      );
      next.threads[key] = msgs.map((row) => {
        const kept = scoreById.get(row.id);
        if (!kept || row.score) return row;
        return { ...row, score: kept };
      });
      saveSocialStore(next);
      return next;
    });
  };
  return { isSuperseded, isStaleSend, writeThreadMessages };
}


export async function yieldToForegroundDmTurn(opts: {
  key: string;
  ac: AbortController;
  threadKeyRef: { current: string | null };
  busyThreadsRef: { current: Record<string, boolean> };
}): Promise<void> {
  const { key, ac, threadKeyRef, busyThreadsRef } = opts;
  if (!String(key).startsWith("group:")) return;
  while (!ac.signal.aborted) {
    const fg = threadKeyRef.current;
    if (!fg || !String(fg).startsWith("dm:")) break;
    if (!busyThreadsRef.current[fg]) break;
    await new Promise((r) => setTimeout(r, 200));
  }
}

export function buildSpeakJudgeHistory(messages: Array<any>): Array<{ role: string; name: string; text: string }> {
  return messages
    .filter((m) => !m.readingStatus && (m.role === "user" || m.role === "agent"))
    .map((m) => ({
      role: m.role,
      name: m.role === "user" ? "用户" : m.agentName || "成员",
      text: cleanDisplayText(m.text || "").replace(/\s+/g, " ").trim().slice(0, 180),
    }))
    .filter((m) => m.text)
    .slice(-24);
}

export function makeJudgeWhetherToSpeak(opts: {
  getPeerDiscuss: () => Array<{ agentName: string; text: string }>;
  messages: Array<any>;
  collectiveGreeting: boolean;
  rawOrText: string;
  mentionedIds: Set<string>;
  turn: { everyone?: boolean } | null;
  noteAgentActivity: (agent: any, kind: any, detail: string) => void;
  currentWorkSite: () => string;
  groupId: string | null;
  ac: AbortController;
  isStaleSend: () => boolean;
  chatWorkspacePath: string | null;
  streamChat: (...args: any[]) => Promise<any>;
  buildSpeakJudgePrompt: (args: any) => any;
  isLightweightSocialTurn: (text: string) => boolean;
  isCapabilityQuestion: (text: string) => boolean;
  parseSpeakVerdict: (verdict: string, first: boolean) => boolean;
}) {
  const {
    getPeerDiscuss,
    messages,
    collectiveGreeting,
    rawOrText,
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
  } = opts;
  return async (s: CommitSlot) => {
    const peerDiscuss = getPeerDiscuss();
    const prior = peerDiscuss
      .map((row) => ({ name: row.agentName, text: cleanDisplayText(row.text) }))
      .filter((row) => row.text);
    const history = buildSpeakJudgeHistory(messages);
    const greeting = collectiveGreeting || isLightweightSocialTurn(rawOrText);
    const capability = isCapabilityQuestion(rawOrText);
    const addressed = mentionedIds.has(s.agent.id) || Boolean(turn?.everyone);
    let verdict = "";
    let failed = false;
    noteAgentActivity(s.agent, "decide", "已看到本轮消息，正在判断要不要发言");
    try {
      await streamChat(
        buildSpeakJudgePrompt({
          name: s.agent.name,
          duty: s.agent.duty || s.agent.blurb,
          userText: rawOrText,
          prior,
          history,
          addressed,
          greeting,
          capability,
          context: currentWorkSite(),
        }),
        `social-judge-${groupId || "g"}-${s.agent.id}-${s.id}`,
        {
          onEvent: () => {},
          onFinal: (out: any) => {
            verdict = String(out || "");
          },
          onError: () => {
            failed = true;
          },
        },
        ac.signal,
        "agent",
        "",
        chatWorkspacePath || "",
        true,
        true,
        true,
      );
    } catch {
      failed = true;
    }
    if (ac.signal.aborted || isStaleSend()) return false;
    if (failed && !verdict.trim()) return prior.length === 0;
    return parseSpeakVerdict(verdict, prior.length === 0);
  };
}

export function finalizeSocialSendTurn(opts: {
  isStaleSend: () => boolean;
  isSuperseded: () => boolean;
  setBusyThreads: (fn: (prev: any) => any) => void;
  key: string;
  ac: AbortController;
  abortByThreadRef: { current: Record<string, AbortController | undefined> };
  threadKeyRef: { current: string | null };
  slots: CommitSlot[];
  committedMsgs: CommittedAgentMsg[];
  browserHoldRef: { current: boolean };
  setBrowserCard: (v: any) => void;
  harnessPlan: any;
  turnPaused: boolean;
  currentHarnessDiagnosis: () => any;
  patchStore: (fn: (prev: any) => any) => void;
  harnessRepaired: boolean;
  harnessPrior: any;
  applyHarnessOutcome: (...args: any[]) => any;
  executionRequested: boolean;
  rawOrText: string;
  classifySituation: (text: string) => any;
  abstractWorkflow: (text: string) => string;
  applyOutcome: (...args: any[]) => any;
  ensureStrategy: (s: any) => any;
  appendRlTransition: (row: any) => void;
  uid: (prefix: string) => string;
  paint: () => void;
  optionalReply: boolean;
  writeThreadMessages: (msgs: any[]) => void;
  hist: any[];
  harnessNotices: any[];
  t: (...args: any[]) => string;
}): void {
  const o = opts;
  if (o.isStaleSend()) {
    if (!o.isSuperseded()) {
      o.setBusyThreads((prev) => {
        const n = { ...prev };
        delete n[o.key];
        return n;
      });
    }
    if (o.abortByThreadRef.current[o.key] === o.ac) delete o.abortByThreadRef.current[o.key];
    return;
  }
  if (o.key === o.threadKeyRef.current) {
    for (const s of o.slots) {
      s.browserUrl = undefined;
      s.browserBusy = undefined;
    }
    for (const m of o.committedMsgs) {
      m.browserUrl = undefined;
      m.browserBusy = undefined;
    }
    if (!o.browserHoldRef.current) {
      o.setBrowserCard(null);
    }
  }
  if (o.harnessPlan && !o.turnPaused && !o.ac.signal.aborted && !o.isStaleSend()) {
    const diagnosis = o.currentHarnessDiagnosis();
    if (diagnosis) {
      const plan = o.harnessPlan;
      o.patchStore((s) => {
        s.harness = o.applyHarnessOutcome(s.harness, plan, diagnosis, {
          repairedToSolo: Boolean(o.harnessRepaired && diagnosis.success),
          priorFailures: o.harnessPrior?.failures,
          attemptedSoloRepair: o.harnessRepaired,
        });
        return s;
      });
    }
  }
  if (o.executionRequested && o.key === o.threadKeyRef.current) {
    const situation = o.classifySituation(o.rawOrText);
    const reply = [...o.committedMsgs].reverse().find((m) => m.role === "agent" && String(m.text || "").trim());
    const success = Boolean(reply) && !o.browserHoldRef.current;
    const workflow = success ? o.abstractWorkflow(String(reply?.text || "")) : "";
    o.patchStore((s) => {
      s.strategy = o.applyOutcome(o.ensureStrategy(s.strategy), situation, success, undefined, workflow);
      return s;
    });
    o.appendRlTransition({
      id: o.uid("rl"),
      at: Date.now(),
      threadKey: o.key,
      agentId: reply?.agentId || "",
      agentName: reply?.agentName || "",
      situation,
      state: { userText: o.rawOrText },
      action: { reply: String(reply?.text || ""), policy: o.ensureStrategy(undefined)[situation].policy },
      reward: success ? 1 : 0,
      rewardSource: "task",
    });
  }
  for (const s of o.slots) {
    if (s.stage !== "reading" && s.stage !== "queued") continue;
    s.stage = "done";
    s.streaming = false;
    if (!s.decided) {
      s.decided = true;
      s.silent = !String(s.text || "").trim();
    }
  }
  try {
    o.paint();
    if (
      o.optionalReply &&
      o.slots.every((s) => s.decided) &&
      o.slots.every((s) => s.silent) &&
      o.committedMsgs.length === 0
    ) {
      o.writeThreadMessages([
        ...o.hist,
        ...o.harnessNotices,
        ...o.committedMsgs,
        {
          id: `noreply-${Date.now()}`,
          role: "system" as const,
          text: o.t("socialNobodyReplied"),
          at: Date.now(),
        },
      ]);
    }
  } catch {}
  o.setBusyThreads((prev) => {
    const n = { ...prev };
    delete n[o.key];
    return n;
  });
  if (o.abortByThreadRef.current[o.key] === o.ac) delete o.abortByThreadRef.current[o.key];
}
