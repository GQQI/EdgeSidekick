/** runFreeGroupLoop — extracted social send loop; uses mutable env bag. */
import { streamChat } from "../api";
import { loadLocale } from "../i18n";
import { callGroupIntentModel } from "./groupIntent";
import {
  buildReplyDecisionPrompt,
  defaultMaxAgentMessages,
  formatPipelineNotice,
  parseReplyDecision,
  runGroupConversation,
} from "./groupLoop";
import { cleanDisplayText, commitRound } from "./sharedBoard";
import { setGroupBoard, uid } from "./store";
import { isActiveAgentPhase } from "./agentLive";
import { visibleReplyAfterJudge } from "./turnLogic";

import type { SocialSendSlot } from "./shellSendTypes";
import type { SocialChatMsg } from "./types";
import type { ExplicitPipeline, ChatLine, LoopEvent, JudgeInput, ReplyInput } from "./groupLoop";
import type { SendEnv } from "./shellSendEnv";

export function makeRunFreeGroupLoop(env: SendEnv) {
  return async () => {
  const locale = loadLocale() === "en" ? "en" : "zh";
  // Pipeline is still model-assigned. Tools for member replies match workbench
  // (write/delete/shell): do not gate on analyzer action/pipeline — a missed
  // reading must not leave the agent unable to edit or run commands.
  let pipeline: ExplicitPipeline | null = null;
  let loopTools = true;
  const priorMsgs = env.hist.filter(
    (m: any) => (m.role === "user" || m.role === "agent") && !m.readingStatus && String(m.text || "").trim(),
  );
  const toLine = (m: SocialChatMsg): ChatLine => ({
    id: m.id,
    role: m.role === "user" ? "user" : "agent",
    agentId: m.agentId,
    agentName: m.agentName,
    text: m.id === env.userMsg.id ? env.text : String(m.text || ""),
  });
  const toMsg = (line: ChatLine): SocialChatMsg => {
    const known = priorMsgs.find((m: any) => m.id === line.id);
    return {
      id: line.id,
      role: line.role,
      agentId: line.agentId,
      agentName: line.agentName,
      text: line.text,
      attachments: known && known.id !== env.userMsg.id ? known.attachments : undefined,
      at: known?.at || Date.now(),
    };
  };
  const slotOf = (agentId: string) => env.slots.find((s: any) => s.agent.id === agentId);
  const authorOf = (line: ChatLine) => (line.role === "user" ? "你" : line.agentName || "成员");
  const reasonText: Record<string, string> = {
    addressed: "被你点名，直接回复",
    everyone: "你请每位成员都回应",
    judge: "判断后决定回复",
    judge_failed: "判断失败",
    fallback: "无人主动回复，由最合适的成员回答",
    pipeline: "按你要求的流水线顺序发言",
    cap: "本轮发言次数已到上限",
  };
  const onLoopEvent = (event: LoopEvent) => {
    if (env.isStaleSend()) return;
    if (event.type === "intent") {
      if (event.intent.source === "fallback" && event.intent.fallbackReason !== "no_analyzer") {
        // Never silent: the model could not read the message, so only @/name
        // syntax is used and no pipeline is assumed.
        console.warn("[group-loop] turn analyzer unavailable:", event.intent.fallbackReason);
        env.freeStatus = "没能理解消息的指向，按 @ 点名 / 自由判断处理…";
      } else {
        env.freeStatus = "已理解这条消息，正在请成员判断…";
      }
      // Keep full workbench tool grounds for replies even when the analyzer
      // marks the turn as talk-only. Judge/intent calls remain tool-free.
      loopTools = true;
      if (event.intent.pipeline) {
        pipeline = event.intent.pipeline;
        env.harnessNotices.push({
          id: uid("sys"),
          role: "system",
          text: formatPipelineNotice(pipeline, env.rosterForPrompt, locale),
          at: Date.now(),
          collaboration: true,
        });
      }
      env.paint();
    } else if (event.type === "judging") {
      for (const id of event.agentIds) {
        const s = slotOf(id);
        if (s) s.stage = "deciding";
      }
      env.freeStatus = event.agentIds.length
        ? `${event.agentIds.length} 位成员正在各自判断要不要回复${authorOf(event.trigger)}的新消息…`
        : env.freeStatus;
      env.setAgentLive((prev: any) => {
        const next = { ...prev };
        for (const id of event.agentIds) {
          next[id] = {
            ...(next[id] || { tools: [] }),
            phase: "deciding",
            tools: next[id]?.tools || [],
            summary: `正在判断要不要回复${authorOf(event.trigger)}的消息…`,
            updatedAt: Date.now(),
          };
        }
        return next;
      });
      env.paint();
    } else if (event.type === "decisions") {
      for (const d of event.decisions) {
        const s = slotOf(d.agentId);
        if (s && !d.reply) s.stage = "done";
        const agent = env.rosterForPrompt.find((a: any) => a.id === d.agentId);
        if (agent) {
          env.noteAgentActivity(
            agent,
            d.reply ? "decide" : "skip",
            d.reply
              ? `${reasonText[d.reason] || "决定回复"}（${authorOf(event.trigger)}的消息）`
              : `看过${authorOf(event.trigger)}的消息后决定不回复${d.reason === "cap" ? "（发言次数已到上限）" : ""}`,
          );
        }
      }
      env.setAgentLive((prev: any) => {
        const next = { ...prev };
        for (const d of event.decisions) {
          if (d.reply) continue;
          next[d.agentId] = {
            ...(next[d.agentId] || { tools: [] }),
            phase: "done",
            tools: next[d.agentId]?.tools || [],
            summary: "决定不回复",
            updatedAt: Date.now(),
          };
        }
        return next;
      });
      const yes = event.decisions.filter((d: any) => d.reply).map((d: any) => d.agentName);
      env.freeStatus = yes.length ? `${yes.join("、")} 想回复…` : "";
      env.paint();
    }
    try {
      console.debug("[group-loop]", event.type, event);
    } catch {}
  };
  const judge = async (input: JudgeInput, signal?: AbortSignal): Promise<boolean | null> => {
    let verdict = "";
    let failed = false;
    try {
      await streamChat(
        buildReplyDecisionPrompt({ ...input, context: env.currentWorkSite() }),
        `social-judge-${env.groupId || "g"}-${input.agent.id}-${uid("j")}`,
        {
          onEvent: () => {},
          onFinal: (out) => {
            verdict = String(out || "");
          },
          onError: () => {
            failed = true;
          },
        },
        signal,
        "agent",
        "",
        env.chatWorkspacePath,
        true,
        true,
        true,
      );
    } catch {
      failed = true;
    }
    if (signal?.aborted || env.isStaleSend()) return null;
    if (failed && !verdict.trim()) return null;
    return parseReplyDecision(verdict);
  };
  /** One hidden, tool-less model call that reads the user's message (audience / lead / explicit order). */
  const analyzeTurn = async (prompt: string, _input: unknown, signal?: AbortSignal): Promise<string | null> => {
    env.freeStatus = "正在理解你的消息…";
    env.paint();
    return callGroupIntentModel(prompt, {
      groupId: env.groupId ? String(env.groupId) : "",
      workspacePath: env.chatWorkspacePath,
      signal,
      isStale: env.isStaleSend,
      onStatus: (text) => {
        env.freeStatus = text;
        env.paint();
      },
    });
  };
  const reply = async (input: ReplyInput): Promise<string[]> => {
    const s = slotOf(input.agent.id);
    if (!s || env.ac.signal.aborted || env.turnPaused) return [];
    const latest = input.trigger;
    const stepIndex = input.step && pipeline ? pipeline.steps.indexOf(input.step) : -1;
    const nextStep = stepIndex >= 0 && pipeline ? pipeline.steps[stepIndex + 1] : undefined;
    s.id = uid("m");
    s.text = "";
    s.reasoning = "";
    s.silent = false;
    s.decided = false;
    s.replyConfirmed = true;
    s.streaming = true;
    s.stage = "executing";
    (s as { activityText?: string }).activityText = "";
    (s as { _clearedToSpeak?: boolean })._clearedToSpeak = true;
    (s as { _sentenceOnly?: boolean })._sentenceOnly = false;
    (s as any)._tasks = input.step ? [input.step.task] : [];
    env.freeReply = {
      history: input.history.slice(0, -1).map(toMsg),
      latest: {
        author: latest.role === "user" ? "用户" : latest.agentName || "成员",
        isUser: latest.role === "user",
        text: latest.text,
      },
      addressed: input.addressed,
      brief: input.brief,
      everyone: input.everyone,
      mustAnswer: input.mustAnswer,
      action: input.action,
      step: input.step && pipeline
        ? {
            index: stepIndex + 1,
            total: pipeline.steps.length,
            task: input.step.task,
            nextName: nextStep ? env.rosterForPrompt.find((a: any) => a.id === nextStep.agentId)?.name : undefined,
          }
        : undefined,
      tools: loopTools,
    };
    env.setAgentLive((prev: any) => ({
      ...prev,
      [s.agent.id]: {
        ...prev[s.agent.id],
        phase: "executing",
        tools: prev[s.agent.id]?.tools || [],
        summary: "正在回复…",
        updatedAt: Date.now(),
      },
    }));
    env.paint();
    const before = env.committedMsgs.length;
    try {
      await env.runOne(s, 1);
    } finally {
      env.freeReply = null;
    }
    if (env.ac.signal.aborted || env.isStaleSend()) return [];
    const texts = env.committedMsgs
      .slice(before)
      .filter((m: any) => m.agentId === s.agent.id)
      .map((m: any) => String(m.text || "").trim())
      .filter(Boolean);
    const finalText = visibleReplyAfterJudge(cleanDisplayText(String(s.text || "")));
    if (!s.silent && finalText && finalText !== env.t("socialEmptyReply") && env.commitGroupMessage(s, finalText)) {
      texts.push(finalText);
    }
    s.text = "";
    s.reasoning = "";
    s.silent = true;
    s.decided = true;
    s.streaming = false;
    s.reasoningStreaming = false;
    s.replyConfirmed = false;
    s.stage = "done";
    s.browserUrl = undefined;
    s.browserBusy = undefined;
    env.paint();
    return texts;
  };
  env.paint();
  const result = await runGroupConversation({
    roster: env.rosterForPrompt,
    history: priorMsgs.map(toLine),
    judge,
    reply,
    signal: env.ac.signal,
    maxAgentMessages: defaultMaxAgentMessages(env.rosterForPrompt.length),
    maxRepliesPerAgent: 2,
    analyzeTurn,
    intent: env.precomputedTurnIntent ?? undefined,
    onEvent: onLoopEvent,
    shouldStop: (line) =>
      line.role === "agent" && env.pauseForUserInput(line.agentName || "", env.confirmationText(String(line.agentId || ""), line.text)),
    newId: () => uid("m"),
  });
  if (env.isStaleSend()) return;
  env.freeStatus = "";
  for (const s of env.slots) {
    s.streaming = false;
    s.reasoningStreaming = false;
    if (s.stage !== "error") s.stage = "done";
    if (!s.decided) {
      s.decided = true;
      s.silent = !String(s.text || "").trim();
    }
  }
  env.setAgentLive((prev: any) => {
    const next = { ...prev };
    for (const s of env.slots) {
      const cur = next[s.agent.id];
      if (!cur || !isActiveAgentPhase(cur.phase)) continue;
      next[s.agent.id] = { ...cur, phase: "done", updatedAt: Date.now() };
    }
    return next;
  });
  if (env.groupId && env.liveBoard) {
    env.liveBoard = commitRound(env.liveBoard, env.raw || env.text);
    const board = env.liveBoard;
    env.patchStore((prev: any) => setGroupBoard(prev, env.groupId, board));
  }
  if (result.reason === "cap" && !env.turnPaused) {
    env.harnessNotices.push({
      id: uid("sys"),
      role: "system",
      text: `本轮成员已发言 ${result.messages.length} 条，达到上限后自动停止。`,
      at: Date.now(),
      collaboration: true,
    });
  }
  env.paint();
  };
}
