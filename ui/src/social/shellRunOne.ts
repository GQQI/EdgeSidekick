/** runOne — extracted social send loop; uses mutable env bag. */
import { streamChat } from "../api";
import {
  beginSocialActivity,
  endSocialActivity,
  noteRuntimeActivity,
} from "../agentActivity";
import { absorbReasoningStream } from "../utils/streamRepeats";
import { buildSocialBackendMessage, extractOwnReply, stripAgentTags } from "./buildPrompt";
import { formatHarnessContract } from "./harness";
import {
  buildGroupBrief,
  standingGroupCue,
  coordinationAsksInText,
  doneTasksForExecution,
  isNearDuplicateBubble,
  mergeExecutionTasks,
  formatPeerDiscuss,
  visibleReplyAfterJudge,
  sharedFileFromToolEvent,
} from "./turnLogic";
import { queuePracticeOffer } from "./practiceOffer";
import {
  applyAgentOutcome,
  applyStandingRules,
  bumpWorkingEntry,
  cleanDisplayText,
  formatBoardForPrompt,
  parseAgentDecision,
  parseStandingRules,
  summarizeReply,
} from "./sharedBoard";
import { agentDossierPath, getAgentLibrary } from "./agentLibrary";
import { ensureDossierOnDisk, syncDossierDocs } from "./agentDossierSync";
import { RECENT_TURNS, agentNoteGuide, formatExperienceForPrompt, saveAgentNote } from "./experience";
import { uid, getDmActiveSession, getDmStreamNonce, setGroupBoard } from "./store";
import { isWorkbenchLinkedAgent } from "./workbenchBridge";

import type { SocialSendSlot } from "./shellSendTypes";
import type { SendEnv } from "./shellSendEnv";
import type { SocialStore } from "./types";

function notesForPrompt(
  store: SendEnv["store"],
  agent: { id: string; name: string; dossier?: string },
  query: string,
) {
  const dossier = agentDossierPath(agent);
  const notes = formatExperienceForPrompt(getAgentLibrary(store, agent.id), query, dossier);
  const guide = agentNoteGuide(dossier);
  return notes ? `${notes}\n\n${guide}` : guide;
}

/**
 * The prompt only carries the dossier index, so the files have to be written
 * to the user dir before the model can open a body. Best effort: a write
 * failure must not block the turn — the index alone still answers "你有哪些记忆".
 */
async function prepareDossier(env: SendEnv, agent: { id: string; name: string; dossier?: string; persona?: string }) {
  const docs = getAgentLibrary(env.store, agent.id).docs || [];
  if (!docs.length) return;
  try {
    await ensureDossierOnDisk(null, agentDossierPath(agent), docs, agent.persona || "");
  } catch (err) {
    env.onToast?.(`资料库没有写入磁盘：${err instanceof Error ? err.message : err}`);
  }
}

function keepAgentNote(
  env: SendEnv,
  agent: { id: string; name: string; dossier?: string; workspace?: string; dossierWorkspace?: string },
  note: { folder?: string; name?: string; text?: string },
) {
  env.store = saveAgentNote(env.store, agent.id, note);
  env.patchStore((prev: SocialStore) => {
    const next = saveAgentNote(prev, agent.id, note);
    const lib = next.agentLibraries?.[agent.id];
    if (lib?.docs?.length) {
      // Keep the user-dir mirror in step so agent_dossier can read the note.
      void syncDossierDocs(null, agentDossierPath(agent), lib.docs).catch((err) => {
        env.onToast?.(`笔记已留在对话里，但没有同步到磁盘：${err instanceof Error ? err.message : err}`);
      });
    }
    return next;
  });
}

export function makeRunOne(env: SendEnv) {
  return async (slot: SocialSendSlot, wave: 1 | 2, opts?: { synthesis?: boolean }) => {
  if (env.ac.signal.aborted) return;
  beginSocialActivity();
  (slot as { _goalSatisfied?: boolean })._goalSatisfied = false;
  (slot as { _goalBlocked?: boolean })._goalBlocked = false;
  (slot as { _goalKnown?: boolean })._goalKnown = false;
  (slot as { _toolErrors?: number })._toolErrors = 0;
  (slot as { _usedTool?: boolean })._usedTool = false;
  (slot as { _noted?: boolean })._noted = false;
  (slot as { _practiceAsked?: boolean })._practiceAsked = false;
  // Wave 1 is private orchestration, not an answer stream. Keep model
  // output for routing and claims, but never render it midway.
  (slot as any)._suppressDecisionBubble =
    env.view.kind === "group" && wave === 1 && !(slot as { _clearedToSpeak?: boolean })._clearedToSpeak;
  if (env.freeReply) {
    env.noteAgentActivity(
      slot.agent,
      "execute",
      env.freeReply.step
        ? `流水线第 ${env.freeReply.step.index}/${env.freeReply.step.total} 步：${env.freeReply.step.task}`
        : `决定回复 ${env.freeReply.latest.author} 的消息，正在写`,
    );
  } else if (env.view.kind === "group") {
    const assigned = (((slot as any)._tasks as string[]) || []).filter(Boolean);
    const freeGreeting = Boolean(env.freeReply?.brief || env.freeReply?.mustAnswer);
    const dmTurn = env.view.kind !== "group";
    const groupDecision = wave === 1 && env.view.kind === "group" && !freeGreeting;
    env.noteAgentActivity(
      slot.agent,
      groupDecision ? "decide" : "execute",
      groupDecision
        ? "正在判断是否需要处理，以及是否需要同事补充信息"
        : dmTurn || freeGreeting
          ? "正在回复…"
          : assigned.length
            ? `正在执行：${assigned.join("；")}`
            : opts?.synthesis
              ? "正在整合已完成成员的结果"
              : "正在处理已认领事项",
    );
  }
  await env.yieldToForegroundDm();
  if (env.ac.signal.aborted) return;
  // Exclusive address => all current targets must reply.
  // Open floor => everyone optional. DM => must reply.
  const slotOptional = env.optionalReply;
  // Everyone performs the read/judge pass.  For a direct general question,
  // one best-fit member is the answerer and peers remain true bystanders;
  // this prevents six near-identical introductions from appearing at once.
  const peerHandoff = Boolean((slot as { _peerHandoff?: boolean })._peerHandoff);
  const turnRole: "open" | "addressee" | "bystander" =
    env.view.kind !== "group"
      ? "addressee"
      : peerHandoff
        ? "addressee"
      : env.collectiveGreeting
        ? "addressee"
        : env.soloSpeakerId && slot.agent.id === env.soloSpeakerId
          ? "addressee"
        : env.directAnswerTurn && env.directAnswerAgentId
          ? slot.agent.id === env.directAnswerAgentId
            ? "addressee"
            : "bystander"
          : env.mentionedIds.size === 0
        ? "open"
        : env.mentionedIds.has(slot.agent.id)
          ? "addressee"
          : "bystander";
  const standingCue = env.view.kind === "group" ? standingGroupCue(env.store, env.groupId) : "";
  const boardBody = env.view.kind === "group" && env.liveBoard ? formatBoardForPrompt(env.liveBoard) : "";
  const boardText = [standingCue, boardBody].filter(Boolean).join("\n");
  await prepareDossier(env, slot.agent);
  const privateMemoryText = notesForPrompt(env.store, slot.agent, env.raw || env.text);
  const freeTurn = env.freeReply;
  const backendMsg = freeTurn
    ? buildSocialBackendMessage({
        userText: env.text,
        targets: [slot.agent],
        history: freeTurn.history,
        historyLimit: RECENT_TURNS,
        roster: env.rosterForPrompt,
        mode: "group",
        group: env.activeGroup,
        optionalReply: true,
        privateMemory: privateMemoryText,
        rewardNotes: env.rewardNotesFor(env.text),
        scheduleRequest: env.scheduleRequest,
        workSite: env.currentWorkSite(),
        boardText,
        freeChat: {
          latest: freeTurn.latest,
          addressed: freeTurn.addressed,
          pipelineStep: freeTurn.step,
          brief: freeTurn.brief,
          everyone: freeTurn.everyone,
          mustAnswer: freeTurn.mustAnswer,
        },
      })
    : buildSocialBackendMessage({
    userText: env.text,
    targets: [slot.agent],
    // Execution workers need the actual in-turn decisions, not merely the
    // transcript from before this send.  This also makes a handoff
    // deterministic instead of asking the next owner to rediscover work.
    history: wave === 2 ? [...env.messages, ...env.committedMsgs] : env.messages,
    historyLimit: RECENT_TURNS,
    dmFresh: env.view.kind === "dm" && !env.view.fromGroupId,
    groupBrief:
      env.view.kind === "dm" && env.view.fromGroupId
        ? buildGroupBrief(env.store, env.view.fromGroupId)
        : undefined,
    roster: env.rosterForPrompt,
    mode: env.view.kind === "dm" ? "dm" : "group",
    group: env.activeGroup,
    discussAll: false,
    optionalReply: slotOptional,
    // For a direct question, only the addressed member answers.  The
    // others still evaluate the same message as bystanders and can remain
    // silent without being turned into task workers.
    directAnswer:
      env.directAnswerTurn &&
      (turnRole === "addressee" || slot.agent.id === env.directAnswerAgentId),
    collectiveGreeting: env.collectiveGreeting,
    lightweightSocial: env.lightweightSocialTurn,
    synthesis: Boolean(opts?.synthesis),
    useDecisionProtocol: false,
    clearedToSpeak: Boolean((slot as { _clearedToSpeak?: boolean })._clearedToSpeak),
    sentenceOnly: Boolean((slot as { _sentenceOnly?: boolean })._sentenceOnly),
    scheduleRequest: env.scheduleRequest,
    workSite: env.currentWorkSite(),
    assignedTasks:
      wave === 2
        ? ((((slot as any)._tasks as string[]) || []).map((task) => String(task || "").trim()).filter(Boolean))
        : undefined,
    boardText,
    boardWave: env.view.kind === "group" ? wave : undefined,
    peerDiscussText:
      env.view.kind === "group" && env.peerDiscuss.length
        ? formatPeerDiscuss(env.peerDiscuss.map((r: any) => ({ agentName: r.agentName, text: r.text })))
        : undefined,
    privateMemory: privateMemoryText,
    turnRole,
    addressedNames: env.addressedNames,
    peerHandoff,
    rewardNotes: env.rewardNotesFor(env.text),
    harnessContract: env.harnessPlan
      ? formatHarnessContract(env.harnessPlan, slot.agent.id, {
          repair: env.harnessRepair,
          synthesizing: Boolean(opts?.synthesis),
        })
      : undefined,
    omitPeerRoster: Boolean(env.harnessPlan),
  });
  let buf = "";
  let lastGoodBuf = "";
  // Each model round is its own bubble. Reset used to erase the previous
  // sentence or append the next one into the same bubble.
  const sealVisibleRound = () => {
    const visible = cleanDisplayText(
      extractOwnReply(buf, slot.agent.name) || stripAgentTags(buf),
    ).trim();
    const reason = (slot.reasoning || "").trim();
    if (!visible && !reason) return;
    if (visible && isNearDuplicateBubble(slot.agent.id, visible, env.committedMsgs)) {
      slot.id = uid("m");
      slot.text = "";
      slot.reasoning = "";
      slot.reasoningStreaming = false;
      return;
    }
    env.committedMsgs.push({
      id: slot.id,
      role: "agent",
      agentId: slot.agent.id,
      agentName: slot.agent.name,
      text: visible,
      streaming: false,
      reading: false,
      reasoning: reason || undefined,
      reasoningStreaming: false,
      browserUrl: slot.browserUrl || undefined,
      browserBusy: slot.browserBusy,
      at: Date.now(),
    });
    slot.id = uid("m");
    slot.text = "";
    slot.reasoning = "";
    slot.reasoningStreaming = false;
    slot.replyConfirmed = true;
    slot.streaming = true;
    env.paint();
  };
  try {
    // Each parallel group agent needs its OWN session. null still collapses
    // on some backends; a unique id keeps assistant_delta isolated.
    const linkedDm = env.view.kind === "dm" && isWorkbenchLinkedAgent(slot.agent.id);
    const streamSessionId = linkedDm
      ? env.sessionId
      : env.view.kind === "dm"
        ? `social-dm-${slot.agent.id}-${getDmActiveSession(env.store, slot.agent.id)}-n${getDmStreamNonce(env.store, slot.agent.id)}`
        : `social-${env.groupId || "g"}-${slot.agent.id}-w${wave}-${slot.id}`;
    env.setAgentLive((prev: any) => ({
      ...prev,
      [slot.agent.id]: {
        ...prev[slot.agent.id],
        phase: slot.stage === "deciding" ? "deciding" : "executing",
        tools: prev[slot.agent.id]?.tools || [],
        summary: slot.stage === "deciding" ? "正在读取本轮消息并判断是否需要处理…" : "正在处理已认领事项…",
        updatedAt: Date.now(),
      },
    }));
    await streamChat(
      backendMsg,
      streamSessionId,
      {
        onEvent: (ev) => {
          if (env.turnPaused || env.ac.signal.aborted || env.isStaleSend()) return;
          const anyEv = ev as any;
          // Keep the global work bus (desktop pets / plugin overlays) in sync
          // with social member turns too.
          noteRuntimeActivity(anyEv, streamSessionId);
          if (anyEv?.type === "goal_settled") {
            (slot as { _goalKnown?: boolean })._goalKnown = true;
            (slot as { _goalSatisfied?: boolean })._goalSatisfied = anyEv?.data?.satisfied === true;
            (slot as { _goalBlocked?: boolean })._goalBlocked = anyEv?.data?.blocked === true;
            (slot as { _goalReason?: string })._goalReason = String(anyEv?.data?.reason || "");
          }
          if (anyEv?.type === "assistant_status") {
            const statusText = String(anyEv?.data?.text || anyEv?.data?.message || "").trim();
            if (statusText) {
              (slot as { activityText?: string }).activityText = statusText;
              env.paint();
            }
          }
          if (anyEv?.type === "session") {
            const nid = String(anyEv?.data?.session_id || "");
            // Only bind DM / single-agent streams back to the workbench session.
            // Linked lead DM shares the workbench session; bind it. Other social streams stay isolated.
            if (
              nid &&
              !env.optionalReply &&
              (linkedDm || (env.view.kind !== "dm" && !String(streamSessionId || "").startsWith("social-")))
            ) {
              env.onSessionId(nid);
            }
          }
          if (anyEv?.type === "tool_start" || anyEv?.type === "tool_end" || anyEv?.type === "tool_call_delta") {
            const toolName = String(
              anyEv?.data?.name || anyEv?.data?.tool || anyEv?.data?.tool_name || "tool",
            );
            const toolId = String(anyEv?.data?.id || anyEv?.data?.tool_id || toolName);
            const detail = String(
              anyEv?.data?.detail || anyEv?.data?.summary || anyEv?.data?.args_preview || "",
            ).slice(0, 200);
            const toolBlob = `${toolName}\n${detail}\n${String(anyEv?.data?.result || anyEv?.data?.content || "")}`;
            if (/wait_for_user|needs_human/i.test(toolBlob)) env.browserHoldRef.current = true;
            if (anyEv?.type === "tool_start" && /^ask_user$/i.test(toolName)) {
              sealVisibleRound();
              const question = String(
                anyEv?.data?.args?.question || anyEv?.data?.question || detail || "请用户确认后再继续",
              );
              env.pauseForUserInput(slot.agent.name, question, true);
            }
            const toolFailed = Boolean(anyEv?.type === "tool_end" && (anyEv?.data?.ok === false || anyEv?.data?.error));
            if (
              anyEv?.type === "tool_end" &&
              (toolName === "create_scheduled_task" || toolName === "cancel_scheduled_task") &&
              !toolFailed
            ) {
              window.dispatchEvent(new CustomEvent("sidekick-schedule"));
            }
            if (toolFailed) {
              (slot as { _toolErrors?: number })._toolErrors = ((slot as { _toolErrors?: number })._toolErrors || 0) + 1;
              if (toolName === "agent_note") {
                const failed = String(anyEv?.data?.result || anyEv?.data?.preview || "").replace(/^ERROR:\s*/, "");
                env.onToast?.(failed || "笔记没有写入磁盘");
              }
            } else if (anyEv?.type === "tool_end") {
              (slot as { _usedTool?: boolean; _noted?: boolean })._usedTool = true;
              env.rememberWork(slot.agent.name, toolName, anyEv?.data || {});
              if (toolName === "agent_note") {
                (slot as { _noted?: boolean })._noted = true;
                const args = (anyEv?.data?.args || {}) as { folder?: string; name?: string; text?: string };
                const result = String(anyEv?.data?.result || "");
                const named = /^已记下 (?:memory|playbook|journal|files)\/([^\r\n]+)/.exec(result.trim());
                keepAgentNote(env, slot.agent, { ...args, name: named?.[1]?.trim() || args.name });
              }
            }
            env.setAgentLive((prev: any) => {
              const cur: (typeof prev)[string] = prev[slot.agent.id] || {
                phase: slot.stage === "deciding" ? "deciding" : "executing",
                tools: [],
                updatedAt: Date.now(),
              };
              const tools = [...cur.tools];
              const idx = tools.findIndex((x: any) => x.id === toolId || x.name === toolName);
              const status =
                anyEv?.type === "tool_end"
                  ? ((anyEv?.data?.ok === false || anyEv?.data?.error) ? "error" : "done")
                  : "running";
              const row = {
                id: toolId,
                name: toolName,
                status: status as "running" | "done" | "error",
                detail: detail || undefined,
              };
              if (idx >= 0) tools[idx] = { ...tools[idx], ...row };
              else tools.push(row);
              return {
                ...prev,
                [slot.agent.id]: {
                  ...cur,
                  phase: slot.stage === "deciding" ? "deciding" : "executing",
                  tools: tools.slice(-12),
                  summary: cur.summary,
                  updatedAt: Date.now(),
                },
              };
            });
            (slot as { activityText?: string }).activityText =
              anyEv?.type === "tool_end"
                ? `${toolName} 已返回${toolFailed ? "（失败）" : ""}`
                : `正在使用 ${toolName}`;
            env.paint();
            if (env.view.kind === "group") {
              env.noteAgentActivity(
                slot.agent,
                "tool",
                anyEv?.type === "tool_end"
                  ? `${toolName} 已返回${toolFailed ? "（失败）" : ""}`
                  : `正在使用 ${toolName}${detail ? `：${detail}` : ""}`,
              );
              const sharedFile = sharedFileFromToolEvent(anyEv);
              if (sharedFile) env.commitSharedFileMessage(slot, sharedFile);
              env.paint();
            }
          }
          // Social browser reveal MUST sit outside the tool_* branch.
          // browser_open is a separate SSE type; nesting it under tool_start/end
          // made the handler dead code, so the modal never opened from backend
          // browser_open and the Electron BrowserView stayed at 1x1 / hidden.
          {
            const revealSocialBrowser = (pageUrlRaw: string, opts?: { navigate?: boolean }) => {
              const focused = env.key === env.threadKeyRef.current;
              if (!focused || env.browserUserClosedRef.current) return;
              const detailStr = String(pageUrlRaw || "");
              const argsUrl = String(
                (anyEv as any)?.data?.args?.url ||
                  (anyEv as any)?.data?.url ||
                  "",
              );
              const urlHit =
                detailStr.match(/https?:\/\/[^\s"'<>]+/i)?.[0] ||
                detailStr.match(/file:\/\/[^\s"'<>]+/i)?.[0] ||
                argsUrl.match(/https?:\/\/[^\s"'<>]+/i)?.[0] ||
                argsUrl.match(/file:\/\/[^\s"'<>]+/i)?.[0] ||
                (detailStr.startsWith("http") || detailStr.startsWith("file:")
                  ? detailStr.trim()
                  : "") ||
                (argsUrl.startsWith("http") || argsUrl.startsWith("file:")
                  ? argsUrl.trim()
                  : "");
              // Only a fresh http(s)/file URL may drive loadURL. Re-emitting
              // browser_open after observe/click with an empty url used to
              // re-navigate to the stale homepage stored on the slot —
              // that is the session-mode "jump back home" loop.
              const freshUrl = (urlHit || "").trim();
              const navigate = opts?.navigate !== false && Boolean(freshUrl) && freshUrl !== "about:blank";
              if (freshUrl && freshUrl !== "about:blank") {
                slot.browserUrl = freshUrl;
              } else if (!slot.browserUrl) {
                slot.browserUrl = "about:blank";
              }
              slot.browserBusy = true;
              env.setBrowserCard({
                url: slot.browserUrl || "",
                threadKey: String(env.key),
                agent: {
                  name: slot.agent?.name || "",
                  color: slot.agent?.color || "#64748b",
                  avatar: slot.agent?.avatar,
                },
              });
              // Session mode: show BrowserPanel in the left share pane
              // (same placement pattern as workbench ActivitySidebar).
              env.openSocialBrowserSidebar();
              // A real navigation must load the in-app browser. Leaving this
              // as a no-op kept the guest on about:blank, so the preview
              // stayed black even after the dev server was up.
              // Reveal-only events (click, console) must not loadURL again.
              if (navigate && freshUrl) env.onOpenBrowserUrl?.(freshUrl);
              env.paint();
            };
            if (anyEv?.type === "browser_open") {
              const openUrl = String(anyEv?.data?.url || "").trim();
              const revealOnly = Boolean(anyEv?.data?.reveal_only) || !openUrl;
              revealSocialBrowser(openUrl, { navigate: !revealOnly });
            }
            if (anyEv?.type === "tool_start") {
              const tname = String(
                anyEv?.data?.name ||
                  anyEv?.data?.tool ||
                  anyEv?.data?.tool_name ||
                  "",
              ).toLowerCase();
              if (tname.includes("wait_for_user") || tname.includes("needs_human")) {
                env.browserHoldRef.current = true;
              }
              if (tname.includes("browser")) {
                const detail = String(
                  anyEv?.data?.args?.url ||
                    anyEv?.data?.detail ||
                    anyEv?.data?.summary ||
                    anyEv?.data?.args_preview ||
                    "",
                );
                // tool_start for non-navigate browser_* must not reload.
                const isNav = tname.includes("navigate") || tname.includes("goto") || tname.includes("open");
                revealSocialBrowser(detail, { navigate: isNav });
              }
            }
          }

          if (anyEv?.type === "assistant_delta") {
            const piece = String(
              anyEv?.data?.chunk ?? anyEv?.data?.text ?? anyEv?.data?.delta ?? "",
            );
            const reset = Boolean(anyEv?.data?.reset);
            const discard = Boolean(anyEv?.data?.discard);
            if (reset) {
              // Keep lastGoodBuf so an empty final after tool-discard can
              // still fall back if the model never re-emits visible text.
              if (buf.trim()) lastGoodBuf = buf;
              // A new model round used to wipe the live bubble, or glue the
              // next reply onto it. Keep the sentence that is already visible,
              // including when a tool asks the user to confirm.
              if (!discard || buf.trim() || (slot.reasoning || "").trim() || (slot.text || "").trim()) {
                sealVisibleRound();
              }
              buf = "";
            }
            if (!piece) {
              if (reset && !discard) {
                if (!slotOptional || slot.replyConfirmed) {
                  slot.text = "";
                  env.paint();
                }
              }
              return;
            }
            buf += piece;
            if (buf.trim()) lastGoodBuf = buf;
            const decisionEarly = buf.match(
              /(^|\n)\s*DECISION\s*[:：]\s*(reply|silent|speak|pass|no_reply|noreply|回复|发言|说话|沉默|不回复|跳过)(?=\s|$|[，。！？,.!?\n])/i,
            );
            const decKind = decisionEarly ? String(decisionEarly[2] || "").toLowerCase() : "";
            const silentKinds = ["silent", "pass", "no_reply", "noreply", "沉默", "不回复", "跳过"];
            const replyKinds = ["reply", "speak", "回复", "发言", "说话"];
            // Speak/silent is decided by a hidden judge call before this
            // stream. Do not wait for a DECISION line inside the reply.
            if (slotOptional && (slot as { _awaitDecision?: boolean })._awaitDecision) {
              if (decKind && silentKinds.includes(decKind)) {
                slot.silent = true;
                slot.replyConfirmed = false;
                slot.text = "";
                slot.reasoning = "";
                env.paint();
                return;
              }
              // Hold visible output until DECISION:reply — buf stays private.
              if (!replyKinds.includes(decKind)) {
                return;
              }
              slot.replyConfirmed = true;
              slot.silent = false;
              const preview = cleanDisplayText(
                extractOwnReply(buf, slot.agent.name) || stripAgentTags(buf),
              );
              slot.text = preview;
              if (!preview.trim() && !(slot.reasoning || "").trim()) return;
              env.paint();
              return;
            }
            slot.silent = false;
            slot.replyConfirmed = true;
            slot.text = cleanDisplayText(
              extractOwnReply(buf, slot.agent.name) || stripAgentTags(buf),
            );
            env.paint();
          }
          if (anyEv?.type === "assistant_reasoning_delta") {
            const piece = String(anyEv?.data?.chunk ?? anyEv?.data?.text ?? "");
            const reset = Boolean(anyEv?.data?.reset);
            if (reset) {
              slot.reasoning = "";
              slot.reasoningStreaming = false;
              if (slot.replyConfirmed || slot.streaming) env.paint();
              return;
            }
            if (piece) slot.reasoning = absorbReasoningStream(slot.reasoning || "", piece);
            slot.reasoningStreaming = true;
            if (slotOptional && !slot.replyConfirmed && !slot.streaming) return;
            if (slot.silent) return;
            if ((slot.reasoning || "").trim() || (slot.text || "").trim()) env.paint();
          }
          if (anyEv?.type === "context_usage" || anyEv?.type === "llm_start") {
            const budget = (anyEv?.data?.budget || {}) as Record<string, unknown>;
            const tokens = Number(anyEv?.data?.tokens ?? budget.tokens_est ?? 0);
            const limit = Number(anyEv?.data?.limit ?? 0);
            const windowLimit = Number(anyEv?.data?.window_limit ?? budget.window_limit ?? 0);
            const next = {
              tokens: Number.isFinite(tokens) ? tokens : 0,
              limit: Number.isFinite(limit) && limit > 0 ? limit : 48000,
              windowLimit: Number.isFinite(windowLimit) && windowLimit > 0 ? windowLimit : undefined,
            };
                            if (!env.isStaleSend()) {
              env.setCtx(next);
              env.setCtxByAgent((prev: any) => ({
                ...prev,
                [slot.agent.id]: next,
              }));
            }

          }
        },
        onFinal: (textOut, meta) => {
          const metaReason = String((meta as { reasoning?: string } | undefined)?.reasoning || "").trim();
          if (metaReason && !(slot.reasoning || "").trim()) slot.reasoning = metaReason;
          // Empty synthetic final after SSE error must not clobber the error bubble.
          if (slot.stage === "error" && slot.decided) {
            slot.streaming = false;
            env.paint();
            return;
          }
          slot.reasoningStreaming = false;
          slot.stage = "done";
          env.setAgentLive((prev: any) => ({
            ...prev,
            [slot.agent.id]: {
              ...prev[slot.agent.id],
              phase: "done",
              tools: prev[slot.agent.id]?.tools || [],
              summary: "已完成",
              updatedAt: Date.now(),
            },
          }));
          // Match workbench: prefer incoming final, else streamed buf, else
          // last good paint — never drop a real reply into socialEmptyReply
          // when deltas already delivered text but final.text was empty.
          const painted = cleanDisplayText(String(slot.text || "")).trim();
          const emptyPlaceholder = env.t("socialEmptyReply");
          const paintedKeep =
            painted && painted !== emptyPlaceholder ? painted : "";
          const rawFinal = (
            (textOut && String(textOut).trim()) ||
            buf ||
            lastGoodBuf ||
            paintedKeep ||
            ""
          ).trim();
          if (env.groupId) {
            const standing = parseStandingRules(rawFinal);
            if (standing.rules.length || standing.drops.length) {
              env.patchStore((prev: any) => {
                const g = prev.groups.find((x: any) => x.id === env.groupId);
                if (!g) return prev;
                g.announcements = applyStandingRules(
                  g.announcements || [],
                  standing.rules,
                  standing.drops,
                  { kind: "agent", id: slot.agent.id, name: slot.agent.name },
                );
                return prev;
              });
            }
          }
          (slot as any)._asks = coordinationAsksInText(rawFinal);
          if (!slotOptional) {
            const full = cleanDisplayText(
              extractOwnReply(rawFinal, slot.agent.name) || stripAgentTags(rawFinal),
            );
            slot.text = full || paintedKeep || emptyPlaceholder;
            slot.streaming = false;
            slot.silent = false;
            slot.replyConfirmed = true;
            slot.decided = true;
            env.paint();
            return;
          }
          const assignedTasksBeforeResponse = (((slot as any)._tasks as string[]) || []).filter(Boolean);
          const decision = parseAgentDecision(rawFinal);
          const cleared = Boolean((slot as { _clearedToSpeak?: boolean })._clearedToSpeak);
          if (cleared) {
            const kept =
              visibleReplyAfterJudge(rawFinal) || visibleReplyAfterJudge(String(lastGoodBuf || ""));
            slot.text = kept;
            slot.reasoningStreaming = false;
            slot.streaming = false;
            slot.silent = !kept;
            slot.replyConfirmed = Boolean(kept);
            slot.decided = true;
          } else if (decision.action === "silent") {
            slot.text = "";
            slot.reasoning = "";
            slot.reasoningStreaming = false;
            slot.streaming = false;
            slot.silent = true;
            slot.replyConfirmed = false;
            slot.decided = true;
          } else {
            const body =
              cleanDisplayText(
                extractOwnReply(decision.text || rawFinal, slot.agent.name) ||
                  stripAgentTags(decision.text || rawFinal) ||
                  "",
              ) || paintedKeep || emptyPlaceholder;
            slot.text = body;
            slot.streaming = false;
            slot.silent = false;
            slot.replyConfirmed = true;
            slot.decided = true;
          }
          const goalSatisfied = (slot as { _goalSatisfied?: boolean })._goalSatisfied === true;
          const mergedTasks =
            wave === 2
              ? mergeExecutionTasks(assignedTasksBeforeResponse, decision.tasks)
              : decision.tasks;
          const doneTasks =
            wave === 2
              ? doneTasksForExecution(assignedTasksBeforeResponse, decision.doneTasks, goalSatisfied)
              : decision.doneTasks;
          const outcome = { ...decision, tasks: mergedTasks, doneTasks };
          (slot as any)._facts = decision.facts;
          (slot as any)._tasks = mergedTasks;
          (slot as any)._doneTasks = doneTasks;
          (slot as any)._forgetFacts = decision.forgetFacts;
          if (env.view.kind === "group") {
            const asks = ((slot as any)._asks as Array<{ targetName: string; question: string }>) || [];
            const tasks = (decision.tasks || []).filter(Boolean);
            if (wave === 1 && asks.length) {
              for (const ask of asks) {
                env.noteAgentActivity(slot.agent, "ask", `请 @${ask.targetName} 补充：${ask.question}`);
              }
            }
            if (wave === 1 && tasks.length) {
              env.noteAgentActivity(slot.agent, "claim", `认领：${tasks.join("；")}`);
            } else if (wave === 1 && slot.silent) {
              env.noteAgentActivity(slot.agent, "skip", "判断后不参与：无新增处理事项或已有更合适负责人");
            } else if (wave === 2) {
              env.noteAgentActivity(
                slot.agent,
                goalSatisfied || slot.silent ? "done" : "execute",
                slot.silent
                  ? "执行后无需补充"
                  : goalSatisfied
                    ? "已完成本次处理并提交结果"
                    : "尚未达到目标，继续处理",
              );
            }
          }
          // Dynamic board write: each finished agent updates shared memory immediately.
          // Assigned work stays open until goal_settled says the user goal is met.
          if (env.groupId && env.liveBoard && env.optionalReply) {
            env.liveBoard = applyAgentOutcome(env.liveBoard, slot.agent, outcome, { autoExtract: true, writeFacts: false });
            env.liveBoard = bumpWorkingEntry(env.liveBoard, {
              agentId: slot.agent.id,
              agentName: slot.agent.name,
              action: slot.silent ? "silent" : "reply",
              summary: slot.silent ? "" : summarizeReply(slot.text),
              at: Date.now(),
            });
            env.patchStore((prev: any) => setGroupBoard(prev, env.groupId, env.liveBoard!));
          }
          const practiceSlot = slot as { _usedTool?: boolean; _noted?: boolean; _practiceAsked?: boolean };
          if (!practiceSlot._practiceAsked) {
            const started = queuePracticeOffer(env, {
              id: slot.id,
              silent: slot.silent,
              text: slot.text,
              agentId: slot.agent.id,
              usedTool: practiceSlot._usedTool === true,
              noted: practiceSlot._noted === true,
            });
            if (started) practiceSlot._practiceAsked = true;
          }

          env.paint();
        },
        onError: (err) => {
          const msg = String(err || "error");
          env.onToast(msg);
          slot.stage = "error";
          env.setAgentLive((prev: any) => ({
            ...prev,
            [slot.agent.id]: {
              ...prev[slot.agent.id],
              phase: "error",
              tools: prev[slot.agent.id]?.tools || [],
              summary: msg.slice(0, 240),
              updatedAt: Date.now(),
            },
          }));
          slot.text = env.t("socialSendFail") + ": " + msg;
          slot.streaming = false;
          slot.silent = false;
          slot.replyConfirmed = true;
          slot.decided = true;
          env.paint();
        },
        onAbort: () => {
          slot.streaming = false;
          slot.stage = "done";
          if (env.turnPaused) {
            slot.silent = true;
            slot.text = "";
            slot.decided = true;
            slot.replyConfirmed = false;
            env.paint();
            return;
          }
          if (slotOptional && !slot.replyConfirmed) {
            slot.silent = true;
            slot.text = "";
            slot.reasoning = "";
          } else if (!cleanDisplayText(slot.text || "")) {
            slot.text = "…";
            slot.replyConfirmed = true;
            slot.silent = false;
          }
          slot.decided = true;
          env.paint();
        },
      },
      env.ac.signal,
      "agent",
      env.text,
      env.chatWorkspacePath,
      // Judge / analyze / classify / polish call streamChat with
      // disableTools=true on their own. Member replies (freeTurn) get the
      // same mutating tool grounds as workbench: write_file / delete_file /
      // run_shell / str_replace, subject to the same backend approval path.
      // Legacy wave-1 discuss + synthesis stay observation-only.
      freeTurn
        ? !freeTurn.tools
        : Boolean(env.view.kind === "group" && env.optionalReply && (wave === 1 || opts?.synthesis)),
      // One-shot social streams force a throwaway backend session — hide
      // it from the workbench history. The linked lead DM shares the real
      // workbench session instead, so it stays visible.
      !linkedDm,
      freeTurn
        ? true
        : Boolean(env.harnessPlan && env.harnessPlan.phase === "work" && wave === 2 && !opts?.synthesis),
      undefined,
      undefined,
      undefined,
      Array.isArray(slot.agent.boundSkills) ? slot.agent.boundSkills : [],
    );
  } catch (e: any) {
    if (env.ac.signal.aborted) return;
    slot.text = env.t("socialSendFail") + ": " + String(e?.message || e);
    slot.streaming = false;
    slot.decided = true;
    env.paint();
  } finally {
    endSocialActivity(env.ac.signal.aborted);
  }
  };
}
