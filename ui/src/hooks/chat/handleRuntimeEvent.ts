import type { RuntimeEvent } from "../../api";
import type { PlanTask, PlanTaskStatus } from "../../components/TaskPlanPanel";
import type { ActivePlan } from "../../components/TaskPlanPanel";
import {
  FS_MUTATING_TOOLS,
  type ApprovalPrompt,
  type AskOption,
  type AskPrompt,
  type ChatMsg,
  type DetailView,
  type LiveLine,
  type SubNode,
  type SubTool,
  type SubTranscriptItem,
  type ToolCard,
} from "../../types/chat";
import { markPlanStopped, type PlanConfirmState, type ShapeContract } from "../../types/plan";
import { formatReadFileSummary, formatToolSummary } from "../../utils/toolSummary";
import { isFileMutatingTool } from "../../utils/diffPreview";
import {
  declaredDelegateSlotCount,
  findSubNode,
  isEphemeralCanvasId,
  sameSubagentSlot,
  softParseToolArgs,
  toolDeclaredSlotCount,
  uid,
} from "../../utils/chatHelpers";
import { canvasGoalsMatch } from "../../utils/canvasSlots";
import type { MsgKey } from "../../i18n";
import {
  beginAgentWork,
  bindAgentSession,
  cancelAgentWork,
  currentAgentActivity,
  failAgentWork,
  finishAgentWork,
  noteSubagentEnd,
  noteSubagentStart,
  toolActivityFor,
  updateAgentActivity,
  type AgentActivity,
} from "../../agentActivity";
import { upsertToolDelta, upsertToolEnd, upsertToolStart, type ToolUpsertCtx } from "./toolUpserts";
import { applyCanvasTree, replaceStageSubagents } from "./canvasSync"
import { setAskEdges, upsertAskEdge } from "../../state/askEdgesStore";
import {
  PLUGIN_INTERACTION_DONE_EVENT,
  PLUGIN_INTERACTION_EVENT,
  forgetPluginInteraction,
  rememberPluginInteraction,
  type PluginInteractionRequest,
} from "../../pluginInteractions";

function argsLookEmpty(args: unknown): boolean {
  if (args == null) return true;
  if (typeof args !== "object" || Array.isArray(args)) return false;
  const rec = args as Record<string, unknown>;
  return Object.keys(rec).every((k) => k.startsWith("_"));
}

/** Prefer human-readable status/judge text over the raw event type name. */
function liveEventLabel(type: string, data: Record<string, unknown> | undefined): string {
  const d = data || {};
  const text = String(d.text || d.message || "").trim();
  if (type === "assistant_status" && text) return text;
  if (type === "goal_judge") {
    const state = String(d.state || "?").trim();
    const reason = String(d.reason || "").trim();
    const ev = d.evidence_present === true ? "有证据" : d.evidence_present === false ? "无证据" : "";
    const bits = [`判定 ${state}`, ev, reason].filter(Boolean);
    return bits.join(" · ");
  }
  if (type === "goal_settled") {
    if (text) return text;
    if (d.stalled) return "未完成且无新进展，已停止";
    if (d.blocked) return "等待你的决定";
    if (d.satisfied === true) return "目标已完成";
    if (d.satisfied === false) return "目标未完成";
    const reason = String(d.reason || "").trim();
    return reason ? `目标结算 · ${reason}` : "目标结算";
  }
  if (text) return text;
  return `${type}${d.name ? " " + d.name : ""}`;
}

function sealStreamingTools(transcript: SubTranscriptItem[]): SubTranscriptItem[] {
  return transcript.map((item) => {
    if (item.kind !== "tool") return item;
    const st = item.tool.status;
    if (st !== "streaming" && st !== "running" && st !== "pending") return item;
    return {
      ...item,
      tool: {
        ...item.tool,
        status: argsLookEmpty(item.tool.args) && !item.tool.result ? "error" : "done",
      },
    };
  });
}

export type RuntimeEventHandlerCtx = ToolUpsertCtx & {
  t: (key: MsgKey, ...args: string[]) => string;
  locale: string;
  sessionId: string | null;
  sessionIdRef: React.MutableRefObject<string | null>;
  setPlanConfirm: React.Dispatch<React.SetStateAction<PlanConfirmState | null>>;
  setActivePlan: React.Dispatch<React.SetStateAction<ActivePlan | null>>;
  planPendingRef: React.MutableRefObject<boolean>;
  executingPlanIdRef: React.MutableRefObject<string | null>;
  patchSubagent: (childId: string, fn: (s: SubNode) => SubNode, immediate?: boolean) => void;
  sealSubassistant: (transcript: SubTranscriptItem[]) => SubTranscriptItem[];
  setLive: React.Dispatch<React.SetStateAction<LiveLine[]>>;
  setSessionId: React.Dispatch<React.SetStateAction<string | null>>;
  setCtx: React.Dispatch<React.SetStateAction<{ tokens: number; limit: number }>>;
  setCompressState: React.Dispatch<
    React.SetStateAction<{
      active: boolean;
      message: string;
      attempt: number;
      maxAttempts: number;
      before: number;
      after?: number;
    } | null>
  >;
  appendStreamChunk: (
    chunk: string,
    reset?: boolean,
    discard?: boolean,
    dropText?: boolean,
  ) => void;
  appendReasoningChunk: (chunk: string, reset?: boolean) => void;
  setApproval: React.Dispatch<React.SetStateAction<ApprovalPrompt | null>>;
  findToolMsg: (opts: {
    callId?: string;
    name?: string;
    statuses?: ToolCard["status"][];
  }) => ChatMsg | undefined;
  updateMsg: (id: string, patch: Partial<ChatMsg>, immediate?: boolean) => void;
  syncToolPanel: (tool: ToolCard, prevCallId?: string, immediate?: boolean) => void;
  setDetail: React.Dispatch<React.SetStateAction<DetailView>>;
  stripDuplicateAskBubble: (question: string) => void;
  askPendingRef: React.MutableRefObject<boolean>;
  setAskChoice: React.Dispatch<React.SetStateAction<string>>;
  setAskOtherText: React.Dispatch<React.SetStateAction<string>>;
  setAskPrompt: React.Dispatch<React.SetStateAction<AskPrompt | null>>;
  setFsRefresh: React.Dispatch<React.SetStateAction<number>>;
  setSubs: React.Dispatch<React.SetStateAction<SubNode[]>>;
  appendMsg: (msg: ChatMsg) => void;
  commit: (next: ChatMsg[], immediate?: boolean) => void;
  bumpStage: () => void;
};

function clipGoal(goal: string) {
  const text = (goal || "").replace(/\s+/g, " ").trim();
  return text.length > 24 ? `${text.slice(0, 23)}…` : text;
}

function pickPendingCanvasHost(messages: ChatMsg[], goal: string): ChatMsg | undefined {
  const pending = messages.filter(
    (m) => m.role === "subagent" && m.subagent && isEphemeralCanvasId(m.subagent.id),
  );
  if (!pending.length) return undefined;
  return (
    pending.find((m) => canvasGoalsMatch(m.subagent?.goal, goal)) || pending[0]
  );
}

function bindOntoCanvasHost(
  ctx: RuntimeEventHandlerCtx,
  hostId: string,
  node: SubNode,
) {
  const nextId =
    node.id && !isEphemeralCanvasId(node.id) ? node.id : hostId;
  ctx.patchSubagent(hostId, (s) => ({
    ...s,
    ...node,
    id: nextId,
    children: s.children,
    transcript:
      s.transcript?.length && !node.transcript.length ? s.transcript : node.transcript,
  }));
}

function appendTopLevelSubagent(
  ctx: RuntimeEventHandlerCtx,
  node: SubNode,
  replay: boolean,
) {
  void replay;
  // Exact id first — never let a goal match steal another worker's card.
  const byId = ctx.transcriptRef.current.find(
    (m) => m.role === "subagent" && m.subagent && m.subagent.id === node.id,
  );
  if (byId?.subagent) {
    bindOntoCanvasHost(ctx, byId.subagent.id, node);
    return;
  }
  const pendingHost = pickPendingCanvasHost(ctx.transcriptRef.current, node.goal);
  if (pendingHost?.subagent) {
    bindOntoCanvasHost(ctx, pendingHost.subagent.id, node);
    return;
  }
  const existing = ctx.transcriptRef.current.find(
    (m) =>
      m.role === "subagent" &&
      m.subagent &&
      sameSubagentSlot(m.subagent, node),
  );
  if (existing?.subagent) {
    bindOntoCanvasHost(ctx, existing.subagent.id, node);
    return;
  }
  const isHelper = node.kind === "task" || (!node.kind && node.role === "leaf");
  if (isHelper) {
    const parties = ctx.transcriptRef.current.filter(
      (m) =>
        m.role === "subagent" &&
        m.subagent &&
        (m.subagent.kind === "party" || m.subagent.kind === "talk"),
    );
    if (parties.length >= 2) {
      const host =
        parties.find((m) => {
          const p = m.subagent!;
          const label = (p.role || "").trim();
          return Boolean(label) && (node.goal || "").includes(label);
        }) || parties[parties.length - 1];
      if (host.subagent) {
        ctx.patchSubagent(host.subagent.id, (s) => ({
          ...s,
          children: [...(s.children || []), { ...node, parent_id: s.id }],
        }));
        return;
      }
    }
  }
  const stage = ctx.stageRef.current;
  const toolDeclared = toolDeclaredSlotCount(ctx.transcriptRef.current, stage);
  const frozen = declaredDelegateSlotCount(ctx.transcriptRef.current, stage);
  const current = ctx.transcriptRef.current.filter(
    (m) => m.role === "subagent" && (m.stage ?? 0) === stage && m.subagent,
  );
  // Never grow past the delegated task list (tool args), and never invent a
  // 4th root when the board already has frozen slots with no vacant pending.
  const cap = toolDeclared > 0 ? toolDeclared : frozen;
  if (cap > 0 && current.length >= cap) {
    const host = pickPendingCanvasHost(ctx.transcriptRef.current, node.goal);
    if (host?.subagent) bindOntoCanvasHost(ctx, host.subagent.id, node);
    return;
  }
  if (cap <= 0 && current.length > 0) {
    // No tool count yet but cards already exist — bind, don't append orphans.
    const host =
      pickPendingCanvasHost(ctx.transcriptRef.current, node.goal) || current[0];
    if (host?.subagent) bindOntoCanvasHost(ctx, host.subagent.id, node);
    return;
  }
  const existingNodes = current
    .map((m) => m.subagent)
    .filter((n): n is SubNode => Boolean(n));
  replaceStageSubagents(ctx, [...existingNodes, node], stage);
  // Do not auto-open detail — user clicks a canvas card to inspect that agent.
}

const PLAN_STATUSES = new Set([
  "pending",
  "running",
  "done",
  "skipped",
  "error",
  "cancelled",
]);

function normalizePlanStatus(raw: unknown): PlanTaskStatus {
  const s = String(raw || "pending").trim().toLowerCase();
  return (PLAN_STATUSES.has(s) ? s : "pending") as PlanTaskStatus;
}

function parsePlanTasks(raw: unknown): PlanTask[] {
  if (typeof raw === "string") {
    const s = raw.trim();
    if (!s) return [];
    try {
      raw = JSON.parse(s);
    } catch {
      return [];
    }
  }
  if (!Array.isArray(raw)) return [];
  const out: PlanTask[] = [];
  raw.forEach((item, i) => {
    if (typeof item === "string") {
      const title = item.trim();
      if (!title) return;
      out.push({ id: `task_${i}`, title, status: "pending" });
      return;
    }
    const o = item as Record<string, unknown>;
    const title = String(o.title || o.name || "").trim();
    if (!title) return;
    out.push({
      id: String(o.id || `task_${i}`),
      title,
      detail: String(o.detail || o.description || "").trim() || undefined,
      status: normalizePlanStatus(o.status),
    });
  });
  return out;
}

function planIsExecuting(plan: ActivePlan | null): boolean {
  if (!plan || plan.awaitingConfirm) return false;
  return plan.mode === "agent" && plan.tasks.length > 0;
}

function applyPlanStep(
  prev: ActivePlan | null,
  data: Record<string, unknown>,
  fallbackTitle: string,
): ActivePlan {
  const snapshot = parsePlanTasks(data.tasks);
  const taskId = String(data.task_id || "");
  const status = String(data.status || "running") as PlanTaskStatus;
  const index = Number(data.index);
  const title = String(data.title || "");
  const planId = String(data.plan_id || prev?.planId || "");
  const summary = String(data.summary || prev?.summary || title || fallbackTitle);

  // Backend snapshot is authoritative (ids + statuses). Prefer it so the
  // panel cannot drift from the step the agent is actually running.
  let tasks: PlanTask[] = snapshot.length
    ? snapshot.map((t) => ({ ...t }))
    : [...(prev?.tasks || [])];

  if (!snapshot.length) {
    let hitIdx = taskId ? tasks.findIndex((t) => t.id === taskId) : -1;
    if (hitIdx < 0 && Number.isFinite(index)) hitIdx = index;
    if (hitIdx >= 0 && hitIdx < tasks.length) {
      tasks = tasks.map((t, i) =>
        i === hitIdx ? { ...t, status, title: title || t.title } : t,
      );
    } else if (title || taskId) {
      tasks = [
        ...tasks,
        {
          id: taskId || `task_${tasks.length}`,
          title: title || `步骤 ${tasks.length + 1}`,
          status,
        },
      ];
    }
  }

  if (status === "running" && Number.isFinite(index) && index > 0) {
    tasks = tasks.map((t, i) =>
      i < index && (t.status === "pending" || t.status === "running")
        ? { ...t, status: "done" as const }
        : t,
    );
  }

  return {
    planId,
    summary,
    mode: "agent",
    awaitingConfirm: false,
    shapeContract: prev?.shapeContract || null,
    tasks,
  };
}

function parseShapeContract(raw: unknown): ShapeContract | null {
  if (!raw || typeof raw !== "object") return null;
  const o = raw as Record<string, unknown>;
  const out: ShapeContract = {};
  for (const key of [
    "reuse",
    "create_only_if",
    "config_placement",
    "control_flow",
    "why_not_smaller",
    "verify_command",
  ] as const) {
    const v = String(o[key] || "").trim();
    if (v) out[key] = v;
  }
  return Object.keys(out).length ? out : null;
}

export function handleRuntimeEvent(ev: RuntimeEvent, ctx: RuntimeEventHandlerCtx): void {
  const type = ev.type;
  const activitySid = String(ev.data?.session_id || ctx.sessionIdRef.current || ctx.sessionId || "");

  // ── plugin UI coordination (does not touch the transcript) ─────────────
  if (type === "plugin_open") {
    const id = String(ev.data?.plugin_id || "");
    if (id) {
      window.dispatchEvent(
        new CustomEvent("sidekick-open-plugin", {
          detail: { id, slot: String(ev.data?.slot || "") },
        }),
      );
    }
    return;
  }
  if (type === "plugin_request") {
    const request: PluginInteractionRequest = {
      request_id: String(ev.data?.request_id || ""),
      session_id: String(ev.data?.session_id || ctx.sessionIdRef.current || ""),
      plugin_id: String(ev.data?.plugin_id || ""),
      plugin_name: String(ev.data?.plugin_name || ""),
      slot: String(ev.data?.slot || ""),
      tool: String(ev.data?.tool || ""),
      kind: String(ev.data?.kind || ""),
      prompt: String(ev.data?.prompt || ""),
      params: ev.data?.params,
      replay: Boolean(ev.data?.replay),
    };
    if (request.request_id && request.plugin_id) {
      rememberPluginInteraction(request);
      window.dispatchEvent(
        new CustomEvent("sidekick-open-plugin", {
          detail: { id: request.plugin_id, slot: request.slot },
        }),
      );
      window.dispatchEvent(new CustomEvent(PLUGIN_INTERACTION_EVENT, { detail: request }));
      updateAgentActivity({
        phase: "waiting",
        label: "等待插件确认",
        detail: request.plugin_name || request.plugin_id,
        tool: request.tool || "",
        sessionId: activitySid || currentAgentActivity().sessionId,
      });
    }
    return;
  }
  if (type === "plugin_resolved") {
    const requestId = String(ev.data?.request_id || "");
    forgetPluginInteraction(requestId);
    window.dispatchEvent(
      new CustomEvent(PLUGIN_INTERACTION_DONE_EVENT, { detail: { request_id: requestId } }),
    );
    return;
  }

  // ── desktop-pet activity bus (UI-only; no model text) ──────────────────
  // Root events drive the pet's work pose. Gate events from a child also
  // matter because the whole team is blocked on the user's decision.
  const activityGate = new Set([
    "approval_request",
    "approval_resolved",
    "ask_request",
    "ask_resolved",
    "plan_confirm_request",
    "plan_confirm_resolved",
  ]);
  if (!ev.parent_id || activityGate.has(type)) {
    const toolName = String(ev.data?.name || "");
    const toolSummary =
      String(ev.data?.summary || "") ||
      (toolName ? formatToolSummary(toolName, ev.data?.args) : "");
    const history = currentAgentActivity();
    const emit = (patch: Partial<AgentActivity> & { phase: AgentActivity["phase"] }) =>
      updateAgentActivity({ ...patch, sessionId: activitySid || history.sessionId });

    if (type === "session") {
      if (activitySid) {
        bindAgentSession(activitySid);
        if (!currentAgentActivity().active) {
          beginAgentWork({ sessionId: activitySid, label: "开始新的工作", startedBy: "user" });
        }
      }
    } else if (type === "assistant_status") {
      emit({ phase: "thinking", label: String(ev.data?.text || "正在思考"), detail: "" });
    } else if (type === "assistant_delta") {
      emit({ phase: "writing", label: "正在组织回复", detail: "" });
    } else if (type === "assistant_reasoning_delta") {
      emit({ phase: "thinking", label: "正在思考", detail: "" });
    } else if (type === "llm_start") {
      emit({ phase: "thinking", label: "模型开始思考", detail: "" });
    } else if (type === "tool_start") {
      emit(toolActivityFor(toolName || "tool", toolSummary, activitySid));
    } else if (type === "tool_end") {
      const ok = ev.data?.ok !== false;
      emit({
        phase: "thinking",
        label: ok ? "一个步骤完成，继续想" : "一个步骤卡住了，正在想办法",
        detail: toolSummary,
        tool: toolName,
        sessionId: activitySid,
      });
    } else if (type === "approval_request") {
      const label = toolSummary || toolName || "一个操作";
      emit({ phase: "waiting", label: `等你确认：${label}`, detail: toolSummary, tool: toolName });
    } else if (type === "approval_resolved") {
      emit({ phase: "running", label: "继续执行", detail: "" });
    } else if (type === "ask_request") {
      emit({
        phase: "waiting",
        label: "有问题想问你",
        detail: String(ev.data?.question || ev.data?.summary || "").slice(0, 120),
      });
    } else if (type === "ask_resolved") {
      emit({ phase: "thinking", label: "收到答复，继续处理", detail: "" });
    } else if (type === "plan_created" || type === "plan_confirm_request") {
      const tasks = parsePlanTasks(ev.data?.tasks);
      const done = Number(ev.data?.done_count || 0);
      const awaiting =
        type === "plan_confirm_request" ||
        Boolean(ev.data?.awaiting_confirm) ||
        ev.data?.mode === "plan";
      emit({
        phase: awaiting ? "waiting" : "planning",
        label: awaiting ? "方案等你确认" : "排好了计划",
        detail: String(ev.data?.summary || "").slice(0, 120),
        plan: {
          done,
          total: tasks.length,
          summary: String(ev.data?.summary || ""),
          title: "",
        },
      });
    } else if (type === "plan_confirm_resolved") {
      if (ev.data?.approved) emit({ phase: "running", label: "按计划开始", detail: "" });
      else emit({ phase: "cancelled", label: "计划取消了", detail: "" });
    } else if (type === "plan_step") {
      const done = Number(ev.data?.done_count || 0);
      const total = Number(ev.data?.total_count || 0);
      const title = String(ev.data?.title || "");
      emit({
        phase: "running",
        label: `方案 ${done}/${total}${title ? " · " + title : ""}`,
        detail: String(ev.data?.summary || "").slice(0, 120),
        plan: { done, total, summary: String(ev.data?.summary || ""), title },
      });
    } else if (type === "plan_done") {
      const cancelled = Boolean(ev.data?.cancelled);
      const plan = currentAgentActivity().plan;
      emit({
        phase: cancelled ? "cancelled" : "running",
        label: cancelled ? "方案取消了" : "方案完成，整理结果",
        detail: "",
        plan: plan ? { ...plan, done: plan.total } : plan,
      });
    } else if (type === "subagent_start") {
      noteSubagentStart(
        String(ev.data?.child_id || ""),
        String(ev.data?.label || ev.data?.party || "").trim(),
        String(ev.data?.goal || ""),
      );
    } else if (type === "subagent_end") {
      noteSubagentEnd(String(ev.data?.child_id || ""));
    } else if (type === "parallel_batch") {
      emit({ phase: "delegating", label: "并行处理几个小任务", detail: "" });
    } else if (type === "browser_open") {
      emit({ phase: "browsing", label: "打开了浏览器", detail: String(ev.data?.url || "").slice(0, 80) });
    } else if (type === "compress_start" || type === "compress_progress" || type === "compress") {
      emit({ phase: "thinking", label: "整理上下文", detail: String(ev.data?.message || "") });
    } else if (type === "goal_judge" || type === "goal_settled") {
      emit({ phase: "thinking", label: liveEventLabel(type, ev.data), detail: "" });
    } else if (type === "review") {
      emit({ phase: "thinking", label: "复核结果", detail: "" });
    } else if (type === "schedule_trigger") {
      if (!currentAgentActivity().active) {
        beginAgentWork({
          sessionId: activitySid,
          label: "定时任务开始了",
          startedBy: "schedule",
        });
      } else {
        emit({ phase: "thinking", label: "定时任务触发了", detail: "" });
      }
    } else if (type === "shell_job" && currentAgentActivity().active) {
      emit({
        phase: "running",
        label: "后台命令有了结果",
        detail: String(ev.data?.status || ""),
      });
    } else if (type === "max_iterations") {
      failAgentWork("到达迭代上限");
    } else if (type === "error") {
      failAgentWork(String(ev.data?.message || ev.data?.error || "任务出错"));
    } else if (type === "cancelled") {
      cancelAgentWork();
    } else if (type === "final") {
      finishAgentWork({ cancelled: Boolean(ev.data?.cancelled) });
    }
  }

  if (type === "browser_open") {
    const url = String(ev.data?.url || "").trim();
    const revealOnly = Boolean(ev.data?.reveal_only) || !url;
    const evSid = String(ev.data?.session_id || "");
    const activeSid = String(ctx.sessionIdRef.current || ctx.sessionId || "");
    // Ignore browser pops from a background session the user is not viewing.
    if (evSid && activeSid && evSid !== activeSid) {
      return;
    }
    if (typeof window !== "undefined") {
      // Empty / reveal_only: open the panel host only — never re-loadURL a
      // stale homepage after the guest has already moved deeper.
      window.dispatchEvent(
        new CustomEvent("sidekick-browser-open", {
          detail: { url: revealOnly ? "" : url, revealOnly },
        }),
      );
    }
  }

  if (type === "schedule_trigger") {
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("sidekick-schedule", { detail: ev.data || {} }));
    }
  }

  if (type === "shell_job") {
    // Refresh Jobs panel only — do not inject completion bubbles into the chat.
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("sidekick-shell-job", { detail: ev.data || {} }));
    }
  }

  // The pinned plan panel belongs to the root agent only. A subagent's plan
  // (parent_id set) must not overwrite or clear it; those still flow into the
  // subagent transcript below.
  const isRootPlanEvent = !ev.parent_id;

  if (type === "plan_created" && isRootPlanEvent) {
    const tasks = parsePlanTasks(ev.data.tasks);
    const summary = String(ev.data.summary || "");
    const planId = String(ev.data.plan_id || "");
    const shapeContract = parseShapeContract(ev.data.shape_contract);
    const awaiting =
      Boolean(ev.data.awaiting_confirm) || ev.data.mode === "plan";
    if (awaiting) {
      if (ctx.executingPlanIdRef.current && ctx.executingPlanIdRef.current === planId) {
        return;
      }
      const planSid = String(
        ev.data.session_id || ctx.sessionIdRef.current || ctx.sessionId || "",
      );
      ctx.planPendingRef.current = true;
      ctx.setPlanConfirm({
        planId,
        sessionId: planSid,
        summary,
        tasks,
        shapeContract,
      });
      ctx.setActivePlan((prev) =>
        planIsExecuting(prev)
          ? prev
          : {
              planId,
              summary,
              mode: "plan",
              awaitingConfirm: true,
              shapeContract: shapeContract || null,
              tasks,
            },
      );
    } else if (tasks.length) {
      ctx.executingPlanIdRef.current = planId || ctx.executingPlanIdRef.current;
      ctx.setActivePlan((prev) => {
        // Only carry statuses over when this is the same plan being re-announced
        // (e.g. after confirm). A different plan id replaces the panel outright,
        // otherwise a stale plan's ticks bleed into the new one.
        const samePlan = Boolean(prev && planId && prev.planId === planId);
        const byId = new Map(
          samePlan ? (prev?.tasks || []).map((t) => [t.id, t.status]) : [],
        );
        return {
          planId,
          summary: summary || (samePlan ? prev?.summary : "") || "",
          mode: "agent",
          awaitingConfirm: false,
          shapeContract: shapeContract || (samePlan ? prev?.shapeContract : null) || null,
          tasks: tasks.map((t, i) => ({
            ...t,
            status:
              byId.get(t.id) ??
              (samePlan ? prev?.tasks[i]?.status : undefined) ??
              t.status ??
              "pending",
          })),
        };
      });
    }
  }
  if (type === "plan_confirm_request" && isRootPlanEvent) {
    const planId = String(ev.data.plan_id || "");
    if (ctx.executingPlanIdRef.current && ctx.executingPlanIdRef.current === planId) {
      return;
    }
    const tasks = parsePlanTasks(ev.data.tasks);
    const summary = String(ev.data.summary || "");
    const shapeContract = parseShapeContract(ev.data.shape_contract);
    const planSid = String(
      ev.data.session_id || ctx.sessionIdRef.current || ctx.sessionId || "",
    );
    ctx.planPendingRef.current = true;
    ctx.setPlanConfirm({
      planId,
      sessionId: planSid,
      summary,
      tasks,
      shapeContract,
    });
    ctx.setActivePlan((prev) =>
      planIsExecuting(prev)
        ? prev
        : {
            planId,
            summary,
            mode: "plan",
            awaitingConfirm: true,
            shapeContract: shapeContract || null,
            tasks,
          },
    );
  }
  if (type === "plan_confirm_resolved" && isRootPlanEvent) {
    ctx.planPendingRef.current = false;
    ctx.setPlanConfirm((cur) =>
      cur && cur.planId === String(ev.data.plan_id || "") ? null : cur,
    );
    if (ev.data.approved) {
      ctx.executingPlanIdRef.current = String(ev.data.plan_id || "") || ctx.executingPlanIdRef.current;
    } else {
      ctx.executingPlanIdRef.current = null;
      // Rejecting keeps the plan visible as cancelled; it is not a delete.
      ctx.setActivePlan(markPlanStopped);
    }
  }
  // Accept plan_step for the pinned executing plan even if parent_id is
  // unexpectedly set — otherwise the composer checklist never strikethroughs.
  if (type === "plan_step") {
    const planId = String(ev.data.plan_id || "");
    const pinned = String(ctx.executingPlanIdRef.current || "");
    const forPinned = Boolean(planId && pinned && planId === pinned);
    if (isRootPlanEvent || forPinned) {
      if (planId) ctx.executingPlanIdRef.current = planId;
      ctx.setPlanConfirm(null);
      ctx.setActivePlan((prev) => {
        const base = prev && planId && prev.planId && prev.planId !== planId ? null : prev;
        return applyPlanStep(base, ev.data, ctx.t("taskPlanTitle"));
      });
    }
  }
  if (type === "plan_done" && isRootPlanEvent) {
    ctx.planPendingRef.current = false;
    ctx.executingPlanIdRef.current = null;
    ctx.setPlanConfirm(null);
    const cancelled = Boolean(ev.data.cancelled);
    // Keep the plan visible with final strikethroughs until the next turn.
    ctx.setActivePlan((prev) => {
      if (!prev) return null;
      return {
        ...prev,
        mode: "agent",
        awaitingConfirm: false,
        tasks: prev.tasks.map((t) => {
          if (t.status === "done" || t.status === "skipped" || t.status === "error") {
            return t;
          }
          if (t.status === "pending" || t.status === "running") {
            return {
              ...t,
              status: cancelled ? ("cancelled" as const) : ("done" as const),
            };
          }
          return t;
        }),
      };
    });
  }

  // Subagent events share the bus — accumulate into subagent transcript.
  // Gate events (approval / ask / nested spawn) must still reach the main UI;
  // otherwise a leaf that needs confirmation stays "running" forever.
  const childGateTypes = new Set([
    "approval_request",
    "approval_resolved",
    "ask_request",
    "ask_resolved",
    "plan_created",
    "plan_confirm_request",
    "plan_confirm_resolved",
    "plan_step",
    "plan_done",
    "subagent_start",
    "subagent_end",
    "canvas_sync",
    "cancelled",
    "error",
    "final",
  ]);
  if (ev.parent_id) {
    const childId = String(ev.agent_id || "");
    if (childId && type === "assistant_delta") {
      const reset = Boolean(ev.data.reset);
      const chunk = String(ev.data.chunk ?? ev.data.text ?? "");
      ctx.patchSubagent(childId, (s) => {
        let tr = [...(s.transcript || [])];
        if (reset) tr = ctx.sealSubassistant(tr);
        // Prefer the last assistant item even if a tool card sits after it
        // (models may interleave content + tool_call deltas).
        let streamIdx = -1;
        for (let i = tr.length - 1; i >= 0; i--) {
          const item = tr[i];
          if (item.kind === "tool") continue;
          if (item.kind === "assistant") {
            streamIdx = i;
            break;
          }
          break;
        }
        if (!reset && streamIdx >= 0) {
          const last = tr[streamIdx];
          if (last.kind === "assistant") {
            tr[streamIdx] = {
              ...last,
              text: last.text + chunk,
              streaming: true,
              turnAt: last.turnAt ?? Date.now(),
            };
          }
        } else if (chunk || reset) {
          tr = ctx.sealSubassistant(tr);
          tr.push({
            id: uid(),
            kind: "assistant",
            text: chunk,
            streaming: true,
            turnAt: Date.now(),
          });
        }
        return {
          ...s,
          transcript: tr,
          activity: chunk.trim() ? "正在生成…" : ctx.t("thinkingActivity"),
        };
      });
    } else if (childId && type === "assistant_reasoning_delta") {
      const chunk = String(ev.data.chunk ?? "");
      ctx.patchSubagent(childId, (s) => {
        let tr = [...(s.transcript || [])];
        const last = tr[tr.length - 1];
        if (last?.kind === "assistant" && last.streaming) {
          tr[tr.length - 1] = {
            ...last,
            reasoning: (last.reasoning || "") + chunk,
            reasoningStreaming: !last.text.trim(),
          };
        } else {
          tr = ctx.sealSubassistant(tr);
          tr.push({
            id: uid(),
            kind: "assistant",
            text: "",
            reasoning: chunk,
            streaming: true,
            reasoningStreaming: true,
            turnAt: Date.now(),
          });
        }
        return { ...s, transcript: tr, activity: ctx.t("thinkingActivity") };
      });
    } else if (childId && type === "assistant_status") {
      const text = String(ev.data.text || "");
      ctx.patchSubagent(childId, (s) => ({
        ...s,
        transcript: ctx.sealSubassistant(s.transcript || []),
        activity: text || s.activity,
      }));
    } else if (childId && type === "goal_judge") {
      const label = liveEventLabel(type, ev.data as Record<string, unknown>);
      ctx.patchSubagent(childId, (s) => ({
        ...s,
        activity: label || s.activity,
      }));
    } else if (childId && type === "tool_call_delta") {
      const callId = String(ev.data.id || `stream_${ev.data.index ?? 0}`);
      const name = String(ev.data.name || "");
      const fullArgs = typeof ev.data.arguments === "string" ? ev.data.arguments : "";
      const deltaArgs = String(ev.data.arguments_delta ?? "");
      const replaceArgs = Boolean(ev.data.replace);
      ctx.patchSubagent(childId, (s) => {
        let tr = [...(s.transcript || [])];
        const idx = tr.findIndex((x) => {
          if (x.kind !== "tool") return false;
          const live =
            x.tool.status === "streaming" ||
            x.tool.status === "running" ||
            x.tool.status === "pending";
          if (x.tool.callId === callId && live) return true;
          return live && x.tool.status === "streaming" && x.tool.name === name;
        });
        // Seal assistant only when the first tool delta of this call arrives
        if (idx < 0) tr = ctx.sealSubassistant(tr);
        const prevTool = idx >= 0 && tr[idx].kind === "tool" ? (tr[idx] as { tool: SubTool }).tool : undefined;
        const argsRaw = fullArgs
          ? fullArgs
          : replaceArgs
            ? deltaArgs
            : (prevTool?.argsRaw || "") + deltaArgs;
        const toolName = name || prevTool?.name || "tool";
        const args = softParseToolArgs(
          argsRaw,
          `sub:${childId}:${prevTool?.id || callId}:${toolName}`,
        );
        const summary = formatToolSummary(name, args);
        const tool: SubTool = {
          id: prevTool?.id || uid(),
          callId,
          name: name || prevTool?.name || "tool",
          summary,
          status: "streaming",
          args,
          argsRaw,
        };
        if (idx >= 0) tr[idx] = { id: tool.id, kind: "tool", tool };
        else tr.push({ id: tool.id, kind: "tool", tool });
        return { ...s, transcript: tr, activity: summary ? `正在 ${summary}` : ctx.t("agentCanvasWorking") };
      });
    } else if (childId && type === "tool_start") {
      const callId = String(ev.data.call_id || uid());
      const name = String(ev.data.name || "tool");
      const summary =
        String(ev.data.summary || "") ||
        formatToolSummary(name, ev.data.args);
      ctx.patchSubagent(childId, (s) => {
        let tr = ctx.sealSubassistant(s.transcript || []);
        const idx = tr.findIndex((x) => {
          if (x.kind !== "tool") return false;
          const live =
            x.tool.status === "streaming" ||
            x.tool.status === "running" ||
            x.tool.status === "pending";
          if (x.tool.callId === callId && live) return true;
          return (
            x.tool.status === "streaming" &&
            (x.tool.name === name || !x.tool.name)
          );
        });
        const tool: SubTool = {
          id: idx >= 0 && tr[idx].kind === "tool" ? tr[idx].tool.id : uid(),
          callId,
          name,
          summary,
          status: "running",
          args: ev.data.args,
        };
        if (idx >= 0) tr[idx] = { id: tool.id, kind: "tool", tool };
        else tr.push({ id: tool.id, kind: "tool", tool });
        return { ...s, transcript: tr, activity: summary ? `正在 ${summary}` : ctx.t("agentCanvasWorking") };
      });
    } else if (childId && type === "tool_end") {
      const callId = String(ev.data.call_id || "");
      const name = String(ev.data.name || "tool");
      const ok = Boolean(ev.data.ok !== false);
      const result = String(ev.data.result ?? ev.data.preview ?? "");
      const summary =
        name === "read_file"
          ? formatReadFileSummary(ev.data.args, result)
          : String(ev.data.summary || "") || formatToolSummary(name, ev.data.args);
      ctx.patchSubagent(childId, (s) => {
        const tr = [...(s.transcript || [])];
        const idx = tr.findIndex((x) => {
          if (x.kind !== "tool") return false;
          if (x.tool.callId === callId) {
            return (
              x.tool.status === "running" ||
              x.tool.status === "streaming" ||
              x.tool.status === "pending"
            );
          }
          return (
            x.tool.name === name &&
            (x.tool.status === "running" || x.tool.status === "streaming")
          );
        });
        const prevArgs =
          idx >= 0 && tr[idx].kind === "tool" ? tr[idx].tool.args : undefined;
        const nextArgs = argsLookEmpty(ev.data.args) ? prevArgs : ev.data.args;
        const tool: SubTool = {
          id: idx >= 0 && tr[idx].kind === "tool" ? tr[idx].tool.id : uid(),
          callId: callId || uid(),
          name,
          summary,
          status: ok ? "done" : "error",
          args: nextArgs,
          result,
        };
        if (idx >= 0) tr[idx] = { id: tool.id, kind: "tool", tool };
        else tr.push({ id: tool.id, kind: "tool", tool });
        for (let i = 0; i < tr.length; i++) {
          const row = tr[i];
          if (row.kind !== "tool" || row.tool.id === tool.id) continue;
          if (row.tool.name !== name) continue;
          if (row.tool.status !== "streaming" && row.tool.status !== "running") continue;
          tr[i] = {
            ...row,
            tool: { ...row.tool, status: ok ? "done" : "error", result: row.tool.result || result },
          };
        }
        return {
          ...s,
          transcript: tr,
          activity: ok ? `${name} 完成` : `${name} 失败`,
        };
      }, true);
      if (FS_MUTATING_TOOLS.has(name)) {
        ctx.setFsRefresh((n) => n + 1);
      }
    }
    if (!childGateTypes.has(type)) {
      if (
        type !== "assistant_delta" &&
        type !== "assistant_reasoning_delta" &&
        type !== "tool_call_delta" &&
        type !== "context_usage" &&
        type !== "llm_start"
      ) {
        const label = liveEventLabel(type, ev.data);
        ctx.setLive((prev) =>
          [...prev, { id: uid(), text: `[子] ${label}`, kind: type }].slice(-120),
        );
      }
      return;
    }
  }

  if (type === "session") {
    const sid = String(ev.data.session_id || "");
    if (sid) {
      ctx.sessionIdRef.current = sid;
      ctx.setSessionId(sid);
    }
  }

  if (type === "context_usage" || type === "llm_start") {
    const evSid = String(ev.data.session_id || "");
    const activeSid = String(ctx.sessionIdRef.current || ctx.sessionId || "");
    // Ignore usage from a background / previous chat after the user switched.
    if (evSid && activeSid && evSid !== activeSid) {
      return;
    }
    const budget = (ev.data.budget || {}) as Record<string, unknown>;
    ctx.setCtx((c) => {
      const tokens = Number(ev.data.tokens ?? budget.tokens_est ?? c.tokens);
      const limit = Number(ev.data.limit ?? c.limit);
      return {
        tokens: Number.isFinite(tokens) ? tokens : c.tokens,
        limit: Number.isFinite(limit) && limit > 0 ? limit : c.limit,
      };
    });
  }

  if (type === "compress_start" || type === "compress_progress") {
    const evSid = String(ev.data.session_id || "");
    const activeSid = String(ctx.sessionIdRef.current || ctx.sessionId || "");
    if (evSid && activeSid && evSid !== activeSid) {
      return;
    }
    const blocking = ev.data.blocking !== false && ev.data.background !== true;
    if (blocking) {
      ctx.setCompressState({
        active: true,
        message: String(ev.data.message || "正在快速压缩上下文…"),
        attempt: Number(ev.data.attempt || 0),
        maxAttempts: Number(ev.data.max_attempts || 1),
        before: Number(ev.data.before || ev.data.tokens || 0),
      });
    }
    ctx.setCtx((c) => ({
      tokens: Number(ev.data.tokens ?? c.tokens),
      limit: Number(ev.data.limit ?? c.limit),
    }));
  }

  if (type === "compress") {
    const evSid = String(ev.data.session_id || "");
    const activeSid = String(ctx.sessionIdRef.current || ctx.sessionId || "");
    if (evSid && activeSid && evSid !== activeSid) {
      return;
    }
    const after = Number(ev.data.after || 0);
    const before = Number(ev.data.before || 0);
    const blocking = ev.data.blocking !== false && ev.data.background !== true;
    if (blocking) {
      ctx.setCompressState({
        active: true,
        message: String(ev.data.message || `上下文已重置 ${before}→${after}`),
        attempt: Number((ev.data.meta as { attempts?: number } | undefined)?.attempts || 0),
        maxAttempts: Number(ev.data.max_attempts || 1),
        before,
        after,
      });
      window.setTimeout(() => ctx.setCompressState(null), 1600);
    } else {
      ctx.setCompressState(null);
    }
    ctx.setCtx((c) => ({
      tokens: after || Number(ev.data.tokens || 0),
      limit: Number(ev.data.limit || c.limit),
    }));
  }

  if (type === "live_snapshot") {
    // Re-attach to a running turn from history: restore the in-flight round
    // prefix (reasoning/text already streamed + active tool cards).
    const snapText = String(ev.data?.text || "");
    const snapReasoning = String(ev.data?.reasoning || "");
    if (snapReasoning || snapText) {
      // Discard any partial bubble created by events queued before the
      // snapshot (the snapshot already contains their effect), then rebuild
      // the authoritative in-flight prefix.
      ctx.appendStreamChunk("", true, true, true);
      if (snapReasoning) ctx.appendReasoningChunk(snapReasoning, false);
      if (snapText) ctx.appendStreamChunk(snapText, false);
    }
    const snapTools = Array.isArray(ev.data?.tools) ? ev.data.tools : [];
    for (const raw of snapTools) {
      if (!raw || typeof raw !== "object") continue;
      const t = raw as Record<string, unknown>;
      const callId = String(t.callId || t.id || uid());
      const name = String(t.name || "tool");
      let args: unknown = t.args;
      const argsRaw = typeof t.argsRaw === "string" ? t.argsRaw : "";
      if ((args == null || typeof args !== "object") && argsRaw) {
        args = softParseToolArgs(argsRaw, `tool:${callId}:${name}`);
      }
      const rawStatus = String(t.status || "running");
      const status: ToolCard["status"] =
        rawStatus === "done" ||
        rawStatus === "error" ||
        rawStatus === "pending" ||
        rawStatus === "streaming"
          ? (rawStatus as ToolCard["status"])
          : "running";
      const existing = ctx.findToolMsg({ callId });
      const tool: ToolCard = {
        id: existing?.tool?.id || String(t.id || callId),
        callId,
        name,
        args,
        argsRaw: argsRaw || undefined,
        result: String(t.result || ""),
        status,
        summary: String(t.summary || "") || formatToolSummary(name, args),
      };
      if (existing) {
        ctx.updateMsg(existing.id, { tool });
      } else {
        ctx.appendMsg({ id: tool.id, role: "tool", content: "", tool });
      }
      ctx.syncToolPanel(tool);
    }
    return;
  }

  if (type === "assistant_delta") {
    const reset = Boolean(ev.data.reset);
    const discard = Boolean(ev.data.discard);
    const dropText = Boolean(ev.data.drop_text);
    const chunk = String(ev.data.chunk ?? ev.data.text ?? "");
    ctx.appendStreamChunk(chunk, reset, discard, dropText);
    return;
  }

  if (type === "assistant_reasoning_delta") {
    const chunk = String(ev.data.chunk ?? ev.data.text ?? "");
    ctx.appendReasoningChunk(chunk, Boolean(ev.data.reset));
    return;
  }

  if (type === "assistant_status" && ev.data.stalled) {
    ctx.sealStreamBubble();
  }

  if (type === "tool_call_delta") {
    upsertToolDelta(ev, ctx);
    return;
  }

  if (type === "approval_request") {
    ctx.setApproval({
      approvalId: String(ev.data.approval_id || ""),
      callId: String(ev.data.call_id || ""),
      name: String(ev.data.name || "tool"),
      args: ev.data.args,
      summary: String(ev.data.summary || ev.data.message || ""),
    });
    const callId = String(ev.data.call_id || "");
    const hit =
      ctx.findToolMsg({ callId }) ||
      ctx.findToolMsg({
        name: String(ev.data.name || ""),
        statuses: ["streaming", "running", "pending"],
      });
    if (hit?.tool) {
      const prevCallId = hit.tool.callId;
      const tool: ToolCard = {
        ...hit.tool,
        callId: callId || hit.tool.callId,
        status: "pending",
        args: ev.data.args ?? hit.tool.args,
        summary: String(ev.data.summary || ""),
      };
      ctx.updateMsg(hit.id, { tool });
      ctx.syncToolPanel(tool, prevCallId);
      // Don't steal the detail panel if the user is inspecting another tool/file.
      if (isFileMutatingTool(tool.name)) {
        // Only refresh if this tool is already open; never re-open after dismiss.
        ctx.setDetail((d) => {
          if (d == null) return d;
          if (d.type !== "tool") return d;
          const same =
            d.tool.id === tool.id ||
            (Boolean(tool.callId) && d.tool.callId === tool.callId);
          return same ? { type: "tool", tool } : d;
        });
      }
    }
  }
  if (type === "approval_resolved") {
    ctx.setApproval((cur) =>
      cur && cur.approvalId === String(ev.data.approval_id || "") ? null : cur,
    );
  }

  if (type === "ask_request") {
    ctx.sealStreamBubble();
    if (!ev.parent_id) ctx.bumpStage();
    const rawOpts = Array.isArray(ev.data.options) ? ev.data.options : [];
    const options: AskOption[] = rawOpts
      .map((o) => {
        if (!o || typeof o !== "object") return null;
        const rec = o as Record<string, unknown>;
        const key = String(rec.key || "").trim();
        const label = String(rec.label || "").trim();
        if (!key || !label) return null;
        return { key, label };
      })
      .filter((o): o is AskOption => Boolean(o));
    const question = String(ev.data.question || "");
    const allowCustom = ev.data.allow_custom !== false;
    const customLabel = String(
      ev.data.custom_label || (ctx.locale === "en" ? "Other (type your answer)" : "其他（请补充）"),
    );
    ctx.stripDuplicateAskBubble(question);
    const askSid = String(
      ev.data.session_id || ctx.sessionIdRef.current || ctx.sessionId || "",
    );
    ctx.askPendingRef.current = true;
    ctx.setAskChoice("");
    ctx.setAskOtherText("");
    ctx.setAskPrompt({
      askId: String(ev.data.ask_id || ""),
      callId: String(ev.data.call_id || ""),
      sessionId: askSid,
      question,
      options,
      allowCustom,
      customLabel,
      summary: String(ev.data.summary || ev.data.message || ""),
    });
  }
  if (type === "ask_resolved") {
    ctx.askPendingRef.current = false;
    ctx.setAskPrompt((cur) =>
      cur && cur.askId === String(ev.data.ask_id || "") ? null : cur,
    );
    ctx.setAskChoice("");
    ctx.setAskOtherText("");
  }

  if (type === "tool_start") {
    upsertToolStart(ev, ctx);
  }
  if (type === "tool_end") {
    upsertToolEnd(ev, ctx);
    const toolName = String(ev.data.name || "");
    if (FS_MUTATING_TOOLS.has(toolName)) {
      ctx.setFsRefresh((n) => n + 1);
    }
    if (
      (toolName === "create_scheduled_task" || toolName === "cancel_scheduled_task") &&
      ev.data?.ok !== false &&
      !ev.data?.error &&
      typeof window !== "undefined"
    ) {
      window.dispatchEvent(new CustomEvent("sidekick-schedule", { detail: ev.data || {} }));
    }
  }

  if (type === "subagent_start") {
    ctx.sealStreamBubble();
    const party = String(ev.data.party || "");
    const label = String(ev.data.label || party || "").trim();
    const goal = String(ev.data.goal || label).trim();
    const replay = Boolean(ev.data.replay);
    const replayItems = Array.isArray(ev.data.transcript)
      ? (ev.data.transcript as Array<Record<string, unknown>>)
      : [];
    const transcript: SubTranscriptItem[] = replayItems.flatMap((item): SubTranscriptItem[] => {
      if (!item || typeof item !== "object") return [];
      if (item.kind === "tool") {
        const name = String(item.name || "tool");
        return [
          {
            id: uid(),
            kind: "tool" as const,
            tool: {
              id: uid(),
              callId: String(item.call_id || uid()),
              name,
              summary: name,
              status: "done" as const,
              result: String(item.result || ""),
            },
          },
        ];
      }
      const text = String(item.text || item.content || "").trim();
      const reasoning = String(item.reasoning || "").trim();
      if (!text && !reasoning) return [];
      return [
        {
          id: uid(),
          kind: "assistant" as const,
          text,
          reasoning: reasoning || undefined,
        },
      ];
    });
    const node: SubNode = {
      id: String(ev.data.child_id),
      goal,
      status: "running",
      role: party || String(ev.data.role || "leaf"),
      kind:
        ev.data.kind === "party" || ev.data.kind === "talk" || ev.data.kind === "task"
          ? ev.data.kind
          : party
            ? "party"
            : "task",
      parent_id: String(ev.parent_id || ev.data.parent_id || ""),
      activity: String(ev.data.activity || ctx.t("thinkingActivity")),
      transcript,
    };
    const spawnerId = String(ev.agent_id || "");
    const already = ctx.transcriptRef.current.find(
      (m) => m.role === "subagent" && m.subagent && findSubNode(m.subagent, node.id),
    );
    const pendingHost = !already
      ? pickPendingCanvasHost(ctx.transcriptRef.current, goal)
      : undefined;
    if (already?.subagent) {
      ctx.patchSubagent(node.id, (s) => ({
        ...s,
        ...node,
        children: s.children,
        transcript:
          s.transcript?.length && !transcript.length
            ? s.transcript
            : transcript.length
              ? transcript
              : s.transcript,
      }));
    } else if (pendingHost?.subagent) {
      const nextId =
        node.id && !isEphemeralCanvasId(node.id) ? node.id : pendingHost.subagent.id;
      ctx.patchSubagent(pendingHost.subagent.id, (s) => ({
        ...s,
        ...node,
        id: nextId,
        children: s.children,
        transcript:
          s.transcript?.length && !transcript.length
            ? s.transcript
            : transcript.length
              ? transcript
              : s.transcript,
      }));
    } else if (ev.parent_id && spawnerId) {
      const host =
        ctx.transcriptRef.current.find(
          (m) =>
            m.role === "subagent" &&
            m.subagent &&
            findSubNode(m.subagent, spawnerId),
        ) ||
        ctx.transcriptRef.current.find(
          (m) =>
            m.role === "subagent" &&
            m.subagent &&
            findSubNode(m.subagent, String(ev.parent_id)),
        );
      const attachId = host?.subagent
        ? findSubNode(host.subagent, spawnerId)
          ? spawnerId
          : String(ev.parent_id)
        : "";
      if (host?.subagent && attachId) {
        ctx.patchSubagent(attachId, (s) => {
          const kids = [...(s.children || [])];
          const idx = kids.findIndex((k) => k.id === node.id);
          if (idx >= 0) {
            const prev = kids[idx];
            kids[idx] = {
              ...prev,
              ...node,
              children: prev.children,
              transcript:
                prev.transcript?.length && !node.transcript.length
                  ? prev.transcript
                  : node.transcript.length
                    ? node.transcript
                    : prev.transcript,
            };
          } else {
            kids.push(node);
          }
          return {
            ...s,
            children: kids,
            activity: s.status === "running" ? `正在调度 · ${clipGoal(node.goal)}` : s.activity,
          };
        });
      } else {
        appendTopLevelSubagent(ctx, node, replay);
      }
    } else {
      appendTopLevelSubagent(ctx, node, replay);
    }
  }
  if (type === "canvas_sync") {
    const turn = Number(ev.data.turn);
    applyCanvasTree(ctx, ev.data.tree, Number.isFinite(turn) && turn > 0 ? turn : undefined);
    const asks = (ev.data as { asks?: unknown }).asks;
    if (Array.isArray(asks)) {
      setAskEdges(
        asks
          .filter((x): x is Record<string, unknown> => !!x && typeof x === "object")
          .map((x) => ({
            id: String(x.id || ""),
            from_id: String(x.from_id || ""),
            to_id: String(x.to_id || ""),
            kind: String(x.kind || "consult"),
            what: x.what ? String(x.what) : undefined,
            how: x.how ? String(x.how) : undefined,
            who: x.who ? String(x.who) : undefined,
            when: x.when ? String(x.when) : undefined,
            why: x.why ? String(x.why) : undefined,
            need: x.need ? String(x.need) : undefined,
            goal_slice: x.goal_slice ? String(x.goal_slice) : undefined,
            visibility:
              x.visibility && typeof x.visibility === "object"
                ? (x.visibility as { share?: string[]; redact?: string[]; quote_policy?: string; relation?: string })
                : undefined,
            status: x.status ? String(x.status) : undefined,
            summary: x.summary ? String(x.summary) : undefined,
          }))
          .filter((e) => e.id || e.need || e.to_id),
      );
    }
    return;
  }

  if (type === "ask_edge") {
    const edge = (ev.data as { edge?: Record<string, unknown> }).edge;
    const asks = (ev.data as { asks?: unknown }).asks;
    if (Array.isArray(asks)) {
      setAskEdges(
        asks
          .filter((x): x is Record<string, unknown> => !!x && typeof x === "object")
          .map((x) => ({
            id: String(x.id || ""),
            from_id: String(x.from_id || ""),
            to_id: String(x.to_id || ""),
            kind: String(x.kind || "consult"),
            what: x.what ? String(x.what) : undefined,
            how: x.how ? String(x.how) : undefined,
            who: x.who ? String(x.who) : undefined,
            when: x.when ? String(x.when) : undefined,
            why: x.why ? String(x.why) : undefined,
            need: x.need ? String(x.need) : undefined,
            goal_slice: x.goal_slice ? String(x.goal_slice) : undefined,
            visibility:
              x.visibility && typeof x.visibility === "object"
                ? (x.visibility as { share?: string[]; redact?: string[]; quote_policy?: string; relation?: string })
                : undefined,
            status: x.status ? String(x.status) : undefined,
            summary: x.summary ? String(x.summary) : undefined,
          })),
      );
    } else if (edge && typeof edge === "object") {
      upsertAskEdge({
        id: String(edge.id || ""),
        from_id: String(edge.from_id || ""),
        to_id: String(edge.to_id || ""),
        kind: String(edge.kind || "consult"),
        what: edge.what ? String(edge.what) : undefined,
        how: edge.how ? String(edge.how) : undefined,
        who: edge.who ? String(edge.who) : undefined,
        when: edge.when ? String(edge.when) : undefined,
        why: edge.why ? String(edge.why) : undefined,
        need: edge.need ? String(edge.need) : undefined,
        goal_slice: edge.goal_slice ? String(edge.goal_slice) : undefined,
        visibility:
          edge.visibility && typeof edge.visibility === "object"
            ? (edge.visibility as { share?: string[]; redact?: string[]; quote_policy?: string; relation?: string })
            : undefined,
        status: edge.status ? String(edge.status) : undefined,
        summary: edge.summary ? String(edge.summary) : undefined,
      });
    }
    return;
  }

  if (type === "subagent_end") {
    const childId = String(ev.data.child_id);
    const summary = String(ev.data.summary || "");
    const cancelled = Boolean(ev.data.cancelled);
    const ok = !cancelled && !summary.startsWith("ERROR");
    ctx.patchSubagent(childId, (s) => ({
      ...s,
      status: ok ? "done" : "error",
      summary: cancelled ? summary || "（已停止）" : summary,
      activity: undefined,
      transcript: ctx.sealSubassistant(sealStreamingTools(s.transcript || [])),
    }), true);
  }

  if (
    type === "assistant_delta" ||
    type === "assistant_reasoning_delta" ||
    type === "tool_call_delta" ||
    type === "context_usage" ||
    type === "llm_start"
  ) {
    return;
  }

  const label = liveEventLabel(type, ev.data as Record<string, unknown>);
  ctx.setLive((prev) =>
    [...prev, { id: uid(), text: label, kind: type }].slice(-120),
  );
}
