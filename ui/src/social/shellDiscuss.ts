/** runDiscussTurn — extracted social send loop; uses mutable env bag. */
import {
  agentAsksForUserInput,
  formatGroupDiscussionMessage,
  greetingFallback,
  isNearDuplicateBubble,
  visibleReplyAfterJudge,
} from "./turnLogic";
import { cleanDisplayText } from "./sharedBoard";
import { uid } from "./store";

import type { SocialSendSlot } from "./shellSendTypes";
import type { SendEnv } from "./shellSendEnv";

export function makeRunDiscussTurn(env: SendEnv) {
  return async (s: SocialSendSlot, execute = false): Promise<string> => {
    // Fresh bubble id so follow-up turns don't collide with flushed ones.
    s.id = uid("m");
    s.text = "";
    s.reasoning = "";
    s.streaming = false;
    s.stage = "deciding";
    s.silent = false;
    s.decided = false;
    s.replyConfirmed = false;
    s.reasoningStreaming = false;
    env.paint();
    const forceSpeak = Boolean((s as { _forceSpeak?: boolean })._forceSpeak);
    // A DM has exactly one agent and one user; asking it to judge whether to
    // answer is both pointless and an extra model call. It always answers.
    const alwaysSpeak = env.view.kind !== "group";
    const speak = forceSpeak || alwaysSpeak || (await env.judgeWhetherToSpeak(s));
    if (!speak) {
      s.silent = true;
      s.decided = true;
      s.stage = "done";
      s.streaming = false;
      s.text = "";
      s.reasoning = "";
      env.setAgentLive((prev: any) => ({
        ...prev,
        [s.agent.id]: {
          ...prev[s.agent.id],
          phase: "done",
          tools: prev[s.agent.id]?.tools || [],
          summary: "决定不回复",
          updatedAt: Date.now(),
        },
      }));
      const seen = env.peerDiscuss.slice(-6);
      env.noteAgentActivity(
        s.agent,
        "skip",
        seen.length
          ? `看过最近${seen.length}条发言（${seen.map((row: any) => row.agentName).join("、")}）后决定不回复`
          : "看过这条消息后决定不回复",
      );
      env.paint();
      return "";
    }
    (s as { _clearedToSpeak?: boolean })._clearedToSpeak = true;
    s.replyConfirmed = true;
    s.silent = false;
    s.streaming = true;
    s.stage = execute || env.view.kind !== "group" ? "executing" : "deciding";
    env.paint();
    await env.runOne(s, execute ? 2 : 1);
    if (env.turnPaused || env.ac.signal.aborted) return env.confirmationText(s.agent.id, cleanDisplayText(String(s.text || "")));
    if ((s as { _clearedToSpeak?: boolean })._clearedToSpeak && !visibleReplyAfterJudge(String(s.text || ""))) {
      (s as { _sentenceOnly?: boolean })._sentenceOnly = true;
      s.silent = false;
      s.text = "";
      s.reasoning = "";
      s.decided = false;
      s.replyConfirmed = false;
      s.streaming = true;
      s.stage = "executing";
      await env.runOne(s, 1);
      (s as { _sentenceOnly?: boolean })._sentenceOnly = false;
    }
    const raw = cleanDisplayText(String(s.text || "")).trim();
    const asks = ((s as any)._asks as Array<{ targetName: string; question: string }>) || [];
    const claimedTasks = (((s as any)._tasks as string[]) || []).filter(Boolean);
    let publicText = formatGroupDiscussionMessage(raw, asks, claimedTasks);
    if (forceSpeak && !publicText) {
      publicText = greetingFallback(s.agent.name);
      s.text = publicText;
      s.silent = false;
      s.decided = true;
      s.replyConfirmed = true;
    }
    if (!s.silent && publicText) {
      const prior = [
        ...env.committedMsgs.map((m: any) => ({ agentId: m.agentId, text: m.text })),
        ...env.peerDiscuss.map((r: any) => ({ agentId: r.agentId, text: r.text })),
      ];
      if (isNearDuplicateBubble(s.agent.id, publicText, prior)) {
        // Paraphrased re-claim: treat as silent so discuss does not loop on the same speech.
        s.silent = true;
        s.text = "";
        s.decided = true;
        s.replyConfirmed = false;
        env.paint();
        return agentAsksForUserInput(publicText) ? publicText : "";
      }
      const coordination = [
        ...asks.map((ask) => `ASK: @${ask.targetName} | ${ask.question}`),
        ...claimedTasks.map((task) => `TASK: ${task}`),
      ];
      // Subsequent members receive targeted questions in their actual
      // coordination context, rather than merely seeing that someone
      // spoke. This creates an actionable ask → answer loop.
      env.peerDiscuss.push({
        agentId: s.agent.id,
        agentName: s.agent.name,
        text: [raw, ...coordination].filter(Boolean).join("\n"),
      });
      // A group is a shared conversation, not a hidden orchestration
      // console. Publish this member's real question/claim immediately
      // as a durable bubble, then let later members read that same turn.
      // Protocol lines remain private; formatGroupDiscussionMessage turns
      // ASK/TASK into natural group-chat language when needed.
      env.commitGroupMessage(s, publicText);
      s.text = "";
      s.reasoning = "";
      s.silent = true;
      s.decided = true;
      s.browserUrl = undefined;
      s.browserBusy = undefined;
      s.replyConfirmed = false;
      s.stage = "done";
      env.paint();
      return publicText;
    } else {
      s.streaming = false;
      s.silent = true;
      s.decided = true;
      s.stage = "done";
      return "";
    }
  };
}
