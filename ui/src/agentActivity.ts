/**
 * A tiny, UI-only bus describing what the main agent is doing right now.
 *
 * Plugin overlays (desktop pets) subscribe to this so they
 * can react to real work: thinking, reading, editing, waiting for approval,
 * running a command, done, error. It deliberately carries no model text or
 * secrets — only a short phase/label/tool summary.
 */

export type AgentPhase =
  | "idle"
  | "thinking"
  | "planning"
  | "writing"
  | "reading"
  | "searching"
  | "editing"
  | "running"
  | "browsing"
  | "delegating"
  | "waiting"
  | "done"
  | "error"
  | "cancelled";

export type AgentPlan = {
  done: number;
  total: number;
  summary: string;
  title?: string;
};

export type AgentActivity = {
  phase: AgentPhase;
  label: string;
  detail: string;
  tool: string;
  /** Distinct tool names touched by this work session. */
  tools: string[];
  sessionId: string;
  /** epoch ms */
  startedAt: number;
  /** epoch ms */
  updatedAt: number;
  active: boolean;
  plan: AgentPlan | null;
  agents: number;
  startedBy: "user" | "schedule" | "";
};

export const AGENT_ACTIVITY_EVENT = "sidekick-agent-activity";

const IDLE: AgentActivity = {
  phase: "idle",
  label: "",
  detail: "",
  tool: "",
  tools: [],
  sessionId: "",
  startedAt: 0,
  updatedAt: 0,
  active: false,
  plan: null,
  agents: 0,
  startedBy: "",
};

const TERMINAL = new Set<AgentPhase>(["idle", "done", "error", "cancelled"]);

let current: AgentActivity = { ...IDLE };
let currentSig = "";
let idleTimer: ReturnType<typeof setTimeout> | null = null;
let subagentIds = new Set<string>();
const listeners = new Set<(activity: AgentActivity) => void>();

function activitySig(a: AgentActivity): string {
  return [
    a.phase,
    a.label,
    a.detail,
    a.tool,
    a.active ? 1 : 0,
    a.plan ? `${a.plan.done}/${a.plan.total}/${a.plan.title || ""}` : "",
    a.agents,
    a.sessionId,
    a.tools.join(","),
  ].join("|");
}

function snapshot(): AgentActivity {
  return {
    ...current,
    tools: [...current.tools],
    plan: current.plan ? { ...current.plan } : null,
  };
}

function clearIdleTimer() {
  if (idleTimer != null) {
    clearTimeout(idleTimer);
    idleTimer = null;
  }
}

function scheduleIdle() {
  clearIdleTimer();
  idleTimer = setTimeout(() => {
    idleTimer = null;
    if (!current.active) {
      current = { ...IDLE, updatedAt: Date.now() };
      currentSig = activitySig(current);
      emit();
    }
  }, 12000);
}

function emit() {
  const detail = snapshot();
  listeners.forEach((fn) => {
    try {
      fn(detail);
    } catch {
      /* a broken listener must not stall the bus */
    }
  });
  if (typeof window !== "undefined") {
    try {
      window.dispatchEvent(new CustomEvent(AGENT_ACTIVITY_EVENT, { detail }));
    } catch {
      /* ignore */
    }
  }
}

export function subscribeAgentActivity(fn: (activity: AgentActivity) => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function currentAgentActivity(): AgentActivity {
  return snapshot();
}

export function updateAgentActivity(
  patch: Partial<AgentActivity> & { phase: AgentPhase },
): AgentActivity {
  const now = Date.now();
  const phase = patch.phase;
  const starting = !TERMINAL.has(phase) && !current.active;
  const next: AgentActivity = { ...current, ...patch, updatedAt: now };

  if (patch.tools) {
    next.tools = [...new Set(patch.tools.map((x) => String(x)).filter(Boolean))].slice(-16);
  }
  if (patch.tool) {
    next.tools = [...new Set([...next.tools, patch.tool])].slice(-16);
  }
  if (phase === "idle") {
    subagentIds = new Set();
    next.active = false;
    next.startedAt = 0;
    next.tools = [];
    next.plan = null;
    next.agents = 0;
    next.label = patch.label || "";
    next.detail = "";
    next.tool = "";
  } else if (TERMINAL.has(phase)) {
    next.active = false;
    if (!next.startedAt) next.startedAt = now;
  } else {
    next.active = true;
    if (starting || !next.startedAt) next.startedAt = patch.startedAt || now;
  }

  if (patch.plan !== undefined) next.plan = patch.plan;
  if (patch.agents !== undefined) next.agents = Math.max(0, patch.agents);

  current = next;
  const sig = activitySig(next);
  const changed = sig !== currentSig;
  currentSig = sig;
  if (next.active) {
    clearIdleTimer();
  } else if (phase !== "idle") {
    scheduleIdle();
  } else {
    clearIdleTimer();
  }
  if (changed) emit();
  return snapshot();
}

/** A user turn (or a scheduled run) starts a fresh work session. */
export function beginAgentWork(opts?: {
  sessionId?: string;
  label?: string;
  startedBy?: "user" | "schedule";
}): AgentActivity {
  subagentIds = new Set();
  clearIdleTimer();
  return updateAgentActivity({
    phase: "thinking",
    label: opts?.label || "正在理解你的请求",
    detail: "",
    tool: "",
    tools: [],
    plan: null,
    agents: 0,
    sessionId: opts?.sessionId || "",
    startedAt: Date.now(),
    startedBy: opts?.startedBy || "user",
  });
}

export function bindAgentSession(sessionId: string): void {
  const sid = String(sessionId || "").trim();
  if (!sid || sid === current.sessionId) return;
  updateAgentActivity({ phase: current.phase, sessionId: sid });
}

export function finishAgentWork(opts?: {
  cancelled?: boolean;
  label?: string;
  detail?: string;
}): AgentActivity {
  return updateAgentActivity({
    phase: opts?.cancelled ? "cancelled" : "done",
    label: opts?.label || (opts?.cancelled ? "已停止" : "完成啦"),
    detail: opts?.detail || "",
    sessionId: current.sessionId,
  });
}

export function failAgentWork(message: string): AgentActivity {
  return updateAgentActivity({
    phase: "error",
    label: "出错了",
    detail: String(message || "").slice(0, 160),
    sessionId: current.sessionId,
  });
}

export function cancelAgentWork(): AgentActivity {
  return updateAgentActivity({
    phase: "cancelled",
    label: "已停止",
    detail: "",
    sessionId: current.sessionId,
  });
}

export function noteSubagentStart(childId: string, label: string, goal = ""): AgentActivity {
  const id = String(childId || "").trim();
  if (id) subagentIds.add(id);
  return updateAgentActivity({
    phase: "delegating",
    label: label ? `和 ${label} 一起工作` : "叫了帮手",
    detail: String(goal || "").slice(0, 120),
    sessionId: current.sessionId,
    agents: subagentIds.size,
  });
}

export function noteSubagentEnd(childId: string): AgentActivity {
  const id = String(childId || "").trim();
  if (id) subagentIds.delete(id);
  return updateAgentActivity({
    phase: current.phase === "waiting" ? "waiting" : "running",
    label: subagentIds.size ? "帮手完成一个，继续整理" : "帮手完成，整理结果",
    detail: "",
    sessionId: current.sessionId,
    agents: subagentIds.size,
  });
}

type ToolMeta = { phase: AgentPhase; verb: string };

const TOOL_META: Record<string, ToolMeta> = {
  read_file: { phase: "reading", verb: "读文件" },
  list_dir: { phase: "reading", verb: "看目录" },
  glob: { phase: "searching", verb: "找文件" },
  search_text: { phase: "searching", verb: "搜代码" },
  web_search: { phase: "searching", verb: "搜资料" },
  web_fetch: { phase: "reading", verb: "读网页" },
  codebase_overview: { phase: "searching", verb: "梳理项目" },
  codebase_find_similar: { phase: "searching", verb: "找相似代码" },
  codebase_impact: { phase: "searching", verb: "分析影响" },
  codebase_diagnostics: { phase: "searching", verb: "查类型诊断" },
  codebase_rename: { phase: "editing", verb: "预览重命名" },
  codebase_apply_rename: { phase: "editing", verb: "执行重命名" },
  write_file: { phase: "writing", verb: "写文件" },
  str_replace: { phase: "editing", verb: "改代码" },
  delete_file: { phase: "editing", verb: "删文件" },
  run_shell: { phase: "running", verb: "跑命令" },
  verify_run: { phase: "running", verb: "跑验证" },
  browser_navigate: { phase: "browsing", verb: "打开网页" },
  browser_click: { phase: "browsing", verb: "点网页" },
  browser_type: { phase: "browsing", verb: "填表单" },
  browser_snapshot: { phase: "browsing", verb: "看页面" },
  browser_screenshot: { phase: "browsing", verb: "截屏" },
  browser_observe: { phase: "browsing", verb: "观察页面" },
  delegate_task: { phase: "delegating", verb: "叫帮手" },
  delegate_dialogue: { phase: "delegating", verb: "开小组" },
  ask_user: { phase: "waiting", verb: "等你回答" },
  ask_agent: { phase: "delegating", verb: "问同伴" },
  memory_write: { phase: "thinking", verb: "整理记忆" },
  memory_search: { phase: "thinking", verb: "翻记忆" },
  memory_read: { phase: "thinking", verb: "读记忆" },
  memory_append: { phase: "thinking", verb: "记笔记" },
  memory_remove: { phase: "thinking", verb: "清记忆" },
  memory_list: { phase: "thinking", verb: "看记忆" },
  git_status: { phase: "running", verb: "看 Git" },
  git_diff: { phase: "running", verb: "看改动" },
  git_log: { phase: "running", verb: "看提交" },
  git_commit: { phase: "writing", verb: "提交" },
  git_branch: { phase: "writing", verb: "切分支" },
  author_begin: { phase: "writing", verb: "做插件" },
  author_write: { phase: "writing", verb: "写插件" },
  author_install: { phase: "writing", verb: "装插件" },
  skill_save: { phase: "writing", verb: "写技能" },
};

function fallbackToolMeta(name: string): ToolMeta {
  if (/^browser_/.test(name)) return { phase: "browsing", verb: "浏览网页" };
  if (/^codebase_/.test(name)) return { phase: "searching", verb: "梳理代码" };
  if (/^git_/.test(name)) return { phase: "running", verb: "处理 Git" };
  if (/^memory_/.test(name)) return { phase: "thinking", verb: "整理记忆" };
  if (/^author_/.test(name)) return { phase: "writing", verb: "制作插件" };
  if (/^mcp_/.test(name)) return { phase: "running", verb: "调用 MCP" };
  if (/^plugin_/.test(name)) return { phase: "running", verb: "调用插件" };
  if (/search|find|grep|query/i.test(name)) return { phase: "searching", verb: "搜索" };
  if (/read|list|glob|view|show/i.test(name)) return { phase: "reading", verb: "查看" };
  if (/write|save|create|append/i.test(name)) return { phase: "writing", verb: "写入" };
  if (/edit|replace|patch|delete|remove/i.test(name)) return { phase: "editing", verb: "修改" };
  if (/run|shell|exec|test|verify|build|install/i.test(name)) return { phase: "running", verb: "执行" };
  return { phase: "running", verb: "处理" };
}

export function toolActivityFor(
  name: string,
  summary = "",
  sessionId = "",
): Partial<AgentActivity> & { phase: AgentPhase } {
  const tool = String(name || "tool").trim() || "tool";
  const meta = TOOL_META[tool] || fallbackToolMeta(tool);
  const detail = String(summary || "").replace(/\s+/g, " ").trim().slice(0, 100);
  return {
    phase: meta.phase,
    label: detail ? `${meta.verb}：${detail}` : meta.verb,
    detail,
    tool,
    sessionId,
  };
}

// ── 会话版 (social) turns ────────────────────────────────────────────────
// Social streams have their own visible UI; the plugin overlay must still see
// the same global work activity. Depth keeps parallel group members from
// finishing the pet while another member is still running.
let socialDepth = 0;

export function beginSocialActivity(sessionId = ""): void {
  socialDepth += 1;
  if (socialDepth === 1 && !current.active) {
    beginAgentWork({ sessionId, label: "开始新的工作", startedBy: "user" });
  } else if (sessionId) {
    bindAgentSession(sessionId);
  }
}

export function endSocialActivity(cancelled = false): void {
  socialDepth = Math.max(0, socialDepth - 1);
  if (socialDepth === 0) {
    finishAgentWork({ cancelled });
  }
}

/** Feed one social runtime event into the shared activity bus. */
export function noteRuntimeActivity(
  ev: { type?: string; data?: Record<string, unknown>; parent_id?: string },
  fallbackSessionId = "",
): void {
  const type = String(ev?.type || "");
  const data = (ev?.data || {}) as Record<string, unknown>;
  const sid = String(data.session_id || fallbackSessionId || "");
  const toolName = String(data.name || data.tool || data.tool_name || "");
  const summary = String(
    data.summary || data.detail || data.args_preview || data.message || "",
  ).slice(0, 100);
  const emit = (patch: Partial<AgentActivity> & { phase: AgentActivity["phase"] }) =>
    updateAgentActivity({ ...patch, sessionId: sid || current.sessionId });
  if (!type) return;
  if (type === "session" || type === "turn_start") {
    if (!current.active) beginAgentWork({ sessionId: sid, label: "开始新的工作", startedBy: "user" });
    else if (sid) bindAgentSession(sid);
    return;
  }
  if (type === "assistant_status") {
    emit({ phase: "thinking", label: String(data.text || "正在思考"), detail: "" });
  } else if (type === "assistant_delta") {
    emit({ phase: "writing", label: "正在组织回复", detail: "" });
  } else if (type === "assistant_reasoning_delta" || type === "llm_start") {
    emit({ phase: "thinking", label: "正在思考", detail: "" });
  } else if (type === "tool_start") {
    updateAgentActivity(toolActivityFor(toolName || "tool", summary, sid));
  } else if (type === "tool_end") {
    emit({
      phase: "thinking",
      label: data.ok === false ? "一个步骤卡住了，正在想办法" : "一个步骤完成，继续想",
      detail: summary,
      tool: toolName,
    });
  } else if (type === "approval_request" || type === "ask_request") {
    emit({ phase: "waiting", label: "等你确认", detail: summary, tool: toolName });
  } else if (type === "approval_resolved" || type === "ask_resolved") {
    emit({ phase: "running", label: "继续执行", detail: "" });
  } else if (type === "browser_open") {
    emit({ phase: "browsing", label: "打开了浏览器", detail: String(data.url || "").slice(0, 80) });
  } else if (type === "error") {
    failAgentWork(String(data.message || data.error || "任务出错"));
  } else if (type === "cancelled") {
    cancelAgentWork();
  }
}
