import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { ChatMsg, SubNode } from "../../types/chat";
import {
  asSubagentMsg,
  canvasTurnFromAgentTree,
  declaredDelegateSlotCount,
  expandParallelCanvasRoots,
  findSubNode,
  flattenTeamCanvasRoots,
  isDelegateToolMsg,
  nodesFromAgentTree,
  placeCanvasMessages,
  sameSubagentSlot,
  taskItemsFromDelegateArgs,
  toolDeclaredSlotCount,
  unionCanvasNodes,
} from "../../utils/chatHelpers";
import {
  alignCanvasSlots,
  canvasGoalsMatch,
  canvasPlaceholderId,
  limitCanvasRoots,
} from "../../utils/canvasSlots";

export type CanvasSyncCtx = {
  transcriptRef: MutableRefObject<ChatMsg[]>;
  commit: (next: ChatMsg[], immediate?: boolean) => void;
  setSubs: Dispatch<SetStateAction<SubNode[]>>;
};

function mergeSubNode(
  prev: SubNode | undefined,
  next: SubNode,
  depth = 0,
  seen: Set<string> = new Set(),
): SubNode {
  if (!prev) return { ...next, children: [...(next.children || [])] };
  // A malformed/cyclic tree must not recurse past the stack limit.
  if (depth > 64 || seen.has(next.id)) {
    return { ...next, children: [] };
  }
  seen.add(next.id);
  // A new run must not inherit done/error cards' summaries or transcripts
  // (edit→resend used to revive the previous team's detail pane).
  const nextLive = next.status === "running" || next.status === "pending";
  const prevDone = prev.status === "done" || prev.status === "error";
  if (nextLive && prevDone) {
    seen.delete(next.id);
    return { ...next, children: [...(next.children || [])] };
  }
  const prevKids = prev.children || [];
  const nextKids = next.children || [];
  const kids = unionCanvasNodes(nextKids, prevKids).map((child) => {
    const older = prevKids.find((p) => p.id === child.id);
    return mergeSubNode(older, child, depth + 1, seen);
  });
  seen.delete(next.id);
  const prevLen = (prev.transcript || []).length;
  const nextLen = (next.transcript || []).length;
  return {
    ...prev,
    ...next,
    children: kids,
    transcript: nextLen >= prevLen ? next.transcript : prev.transcript,
    summary: next.summary || prev.summary,
    activity: next.status === "running" ? next.activity || prev.activity : undefined,
  };
}

function stageCanvasNodes(live: ChatMsg[], stage: number): SubNode[] {
  return live
    .filter((m) => m.role === "subagent" && (m.stage ?? 0) === stage && m.subagent)
    .map((m) => m.subagent!);
}

function capStageNodes(ctx: CanvasSyncCtx, nodes: SubNode[], stage: number): SubNode[] {
  const live = ctx.transcriptRef.current;
  const toolCap = toolDeclaredSlotCount(live, stage);
  const frozen = declaredDelegateSlotCount(live, stage);
  const liveCount = stageCanvasNodes(live, stage).length;
  // Trim a true surplus (orphan 4th root) only when the tool already declares
  // N workers and the board is already at N. Never shrink a seed that is
  // growing past a stale under-count while the board still has fewer cards.
  if (toolCap > 0 && nodes.length > toolCap && liveCount >= toolCap) {
    return limitCanvasRoots(nodes, toolCap);
  }
  return limitCanvasRoots(nodes, Math.max(toolCap, frozen, nodes.length));
}

export function replaceStageSubagents(
  ctx: CanvasSyncCtx,
  nodes: SubNode[],
  stage?: number,
  immediate = true,
) {
  if (!nodes.length) return;
  const live = ctx.transcriptRef.current;
  const inferred =
    stage ??
    maxStage([
      ...live.filter((m) => m.role === "subagent").map((m) => m.stage ?? 0),
      ...live.map((m) => m.stage ?? 0),
    ]);
  const targetStage = inferred || 1;
  const liveNodes = stageCanvasNodes(live, targetStage);
  // Hard freeze: a partial tree / short seed must never delete already-painted
  // peers (that caused "only the last agent" mid-run, then N again at the end).
  const roster =
    liveNodes.length > nodes.length
      ? alignCanvasSlots(liveNodes, nodes)
      : nodes;
  const capped = capStageNodes(ctx, roster, targetStage);
  const usedPrev = new Set<string>();
  const merged = capped.map((n) => {
    const sameStage = (m: ChatMsg) => (m.stage ?? 0) === targetStage;
    const prevMsg =
      live.find(
        (m) =>
          m.role === "subagent" &&
          sameStage(m) &&
          m.subagent &&
          !usedPrev.has(m.id) &&
          findSubNode(m.subagent, n.id),
      ) ||
      live.find(
        (m) =>
          m.role === "subagent" &&
          sameStage(m) &&
          m.subagent &&
          !usedPrev.has(m.id) &&
          sameSubagentSlot(m.subagent, n),
      );
    if (prevMsg) usedPrev.add(prevMsg.id);
    return mergeSubNode(prevMsg?.subagent, n);
  });
  const msgs = merged.map((n) => asSubagentMsg(n, targetStage));
  ctx.commit(placeCanvasMessages(live, msgs, targetStage), immediate);
}

function maxStage(values: number[], floor = 0): number {
  let out = floor;
  for (const value of values) {
    if (value > out) out = value;
  }
  return out;
}

function canvasStageFromTranscript(live: ChatMsg[], treeTurn = 0): number {
  const stages = new Set(live.map((m) => m.stage ?? 0));
  if (treeTurn > 0 && stages.has(treeTurn)) return treeTurn;
  const subStages = live.filter((m) => m.role === "subagent").map((m) => m.stage ?? 0);
  if (subStages.length) return maxStage(subStages);
  const delegateStages = live.filter(isDelegateToolMsg).map((m) => m.stage ?? 0);
  if (delegateStages.length) return maxStage(delegateStages);
  if (treeTurn > 0) return treeTurn;
  return maxStage(live.map((m) => m.stage ?? 0), 1);
}

export function applyCanvasTree(ctx: CanvasSyncCtx, tree: unknown, turn?: number) {
  const incoming = flattenTeamCanvasRoots(
    expandParallelCanvasRoots(nodesFromAgentTree(Array.isArray(tree) ? tree : [])),
  );
  if (!incoming.length) return;
  const live = ctx.transcriptRef.current;
  const treeTurn = Number(turn) || canvasTurnFromAgentTree(Array.isArray(tree) ? tree : []);
  const targetStage = canvasStageFromTranscript(live, treeTurn);
  let existing = flattenTeamCanvasRoots(stageCanvasNodes(live, targetStage));
  // Finished leftover cards on this stage (edit→resend) must not pin the
  // roster or feed old summaries into a fresh running tree.
  if (
    existing.length > 0 &&
    existing.every((n) => n.status === "done" || n.status === "error") &&
    incoming.some((n) => n.status === "running" || n.status === "pending")
  ) {
    existing = [];
  }
  // Never shrink the roster mid-run: a tree that only carries the finished
  // worker (others nested/omitted) must bind onto existing slots, not replace.
  if (existing.length > 0 && incoming.length < existing.length) {
    replaceStageSubagents(
      ctx,
      alignCanvasSlots(existing, incoming),
      targetStage,
    );
    return;
  }
  const primary = existing.length >= incoming.length ? existing : incoming;
  const secondary = existing.length >= incoming.length ? incoming : existing;
  const declared = Math.max(
    declaredDelegateSlotCount(live, targetStage),
    existing.length,
    incoming.length,
    primary.length,
  );
  replaceStageSubagents(
    ctx,
    limitCanvasRoots(alignCanvasSlots(primary, secondary), declared),
    targetStage,
  );
}

export function seedDelegateCanvas(
  ctx: CanvasSyncCtx,
  args: unknown,
  callId: string,
  result?: string,
  running = true,
) {
  const rec =
    args && typeof args === "object" && !Array.isArray(args)
      ? (args as Record<string, unknown>)
      : {};
  // Union every live delegate_task card on this stage so N separate
  // single-goal tool_calls still paint N robots (DeepSeek pattern).
  const liveForUnion = ctx.transcriptRef.current;
  const stageForUnion = maxStage(liveForUnion.map((m) => m.stage ?? 0), 0) || 1;
  const unionGoals: { goal: string; role: string }[] = [];
  const seenGoals = new Set<string>();
  const pushItems = (list: { goal: string; role: string }[]) => {
    for (const item of list) {
      const key = item.goal.trim();
      if (!key || seenGoals.has(key)) continue;
      seenGoals.add(key);
      unionGoals.push(item);
    }
  };
  pushItems(taskItemsFromDelegateArgs(rec));
  for (const message of liveForUnion) {
    if ((message.stage ?? 0) !== stageForUnion) continue;
    if (message.role !== "tool" || message.tool?.name !== "delegate_task") continue;
    pushItems(taskItemsFromDelegateArgs(
      message.tool.args && typeof message.tool.args === "object" && !Array.isArray(message.tool.args)
        ? (message.tool.args as Record<string, unknown>)
        : {},
    ));
  }
  const items = unionGoals;
  if (!items.length) return;
  const failed = !running && /^\s*ERROR\b/i.test(result || "");
  const live = liveForUnion;
  const stage = stageForUnion;
  const existingRaw = stageCanvasNodes(live, stage);
  // Edit→resend can leave finished cards on this stage; never inherit their
  // summaries/transcripts into a new delegate_task call.
  const existing =
    existingRaw.length > 0 &&
    existingRaw.every((n) => n.status === "done" || n.status === "error")
      ? []
      : existingRaw;
  // A partial stream of arguments must not wipe slots already painted.
  if (existing.length > items.length) {
    // Also covers tool-complete with a short result array — bind summaries
    // onto the frozen roster instead of collapsing to one card.
    if (!running && result) {
      if (failed) {
        const message = result.trim().slice(0, 200);
        replaceStageSubagents(
          ctx,
          existing.map((n) => ({ ...n, summary: message, status: "error", activity: undefined })),
          stage,
          true,
        );
      } else {
        const patched = existing.map((n) => ({ ...n }));
        try {
          const parsed = JSON.parse(result);
          if (Array.isArray(parsed)) {
            parsed.forEach((row, i) => {
              if (!row || typeof row !== "object" || !patched[i]) return;
              const summary = String((row as { summary?: string }).summary || "").trim();
              if (!summary) return;
              patched[i] = {
                ...patched[i],
                summary,
                status: summary.startsWith("ERROR") ? "error" : "done",
                activity: undefined,
              };
            });
          }
        } catch {
          /* ignore */
        }
        replaceStageSubagents(ctx, patched, stage, true);
      }
    }
    return;
  }
  // Same slot count: JSON is still growing character-by-character — skip
  // rebuilding the whole forest until a new task appears or the call ends.
  if (running && existing.length === items.length && existing.length > 0) return;
  const used = new Set<string>();
  const seeded: SubNode[] = items.map((item, i) => {
    const byGoal = existing.find(
      (n) => !used.has(n.id) && canvasGoalsMatch(n.goal, item.goal),
    );
    const byIndex = existing[i] && !used.has(existing[i].id) ? existing[i] : undefined;
    const hit = byGoal || byIndex;
    if (hit) {
      used.add(hit.id);
      return {
        ...hit,
        goal: item.goal || hit.goal,
        role: item.role || hit.role,
        kind: hit.kind || "task",
        activity: failed ? undefined : hit.activity,
        status: failed
          ? "error"
          : running && hit.status !== "done" && hit.status !== "error"
            ? "running"
            : hit.status,
      };
    }
    return {
      id: canvasPlaceholderId("pending", callId, i),
      goal: item.goal,
      role: item.role || "leaf",
      kind: "task",
      status: failed ? "error" : running ? "running" : "done",
      activity: failed ? undefined : running ? "运行中…" : undefined,
      transcript: [],
    };
  });
  if (failed) {
    const message = (result || "").trim().slice(0, 200);
    seeded.forEach((node) => {
      node.summary = message;
      node.status = "error";
      node.activity = undefined;
    });
  } else if (result) {
    try {
      const parsed = JSON.parse(result);
      if (Array.isArray(parsed)) {
        parsed.forEach((row, i) => {
          if (!row || typeof row !== "object" || !seeded[i]) return;
          const summary = String((row as { summary?: string }).summary || "").trim();
          if (!summary) return;
          seeded[i] = {
            ...seeded[i],
            summary,
            status: summary.startsWith("ERROR") ? "error" : "done",
            activity: undefined,
          };
        });
      }
    } catch {
      /* ignore incomplete JSON */
    }
  }
  replaceStageSubagents(ctx, seeded, stage, !running);
}
