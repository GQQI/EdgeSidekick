/** Pure helpers extracted from App to keep the shell leaner. */

import { fileRawUrl, type FilePayload, type SessionDetailMessage } from "../api";
import type { PluginActivityEvent } from "../pluginActivity";
import type { ChatMsg, DetailView, MsgAttachment, SubNode, SubTranscriptItem, ToolCard } from "../types/chat";
import { formatReadFileSummary, formatToolSummary } from "./toolSummary";
import {
  alignCanvasSlots,
  canvasGoalsMatch,
  canvasPlaceholderId,
  isEphemeralCanvasId,
  limitCanvasRoots,
  peakCanvasSlotCount,
} from "./canvasSlots";

export {
  canvasPlaceholderId,
  isEphemeralCanvasId,
  limitCanvasRoots,
  peakCanvasSlotCount,
} from "./canvasSlots";

export type GreetingKey =
  | "greetingLateNight"
  | "greetingMorning"
  | "greetingNoon"
  | "greetingAfternoon"
  | "greetingEvening";

/** Local browser time (not UTC / server). */
export function greetingKey(now = new Date()): GreetingKey {
  const h = now.getHours();
  if (h < 5) return "greetingLateNight";
  if (h < 11) return "greetingMorning";
  if (h < 14) return "greetingNoon";
  if (h < 18) return "greetingAfternoon";
  return "greetingEvening";
}

export function isSkillInjectMessage(content: string) {
  const text = (content || "").trim();
  return (
    text.includes("【Skill 已注入】") ||
    text.includes("----- SKILL START -----") ||
    text.startsWith("请立即调用函数工具")
  );
}

/** Hide Sidekick-internal user turns from the chat UI / history titles. */
export function isHiddenUserContent(content: string): boolean {
  const c = (content || "").trim();
  if (!c) return true;
  if (c.startsWith("[CONTEXT COMPACTION]")) return true;
  if (/^\[Plan step\s/i.test(c)) return true;
  if (c.startsWith("[sidekick:")) return true;
  if (c.startsWith("Iteration budget exhausted")) return true;
  return false;
}

export function buildSuggestions(
  t: (key: import("../i18n").MsgKey, ...args: string[]) => string,
) {
  return [
    { label: t("suggestSkills"), text: "/skills" },
    { label: t("suggestMemory"), text: "/memory" },
    { label: t("suggestListDir"), text: t("suggestListDirText") },
    { label: t("suggestWrite"), text: t("suggestWriteText") },
  ];
}

export function formatTime(ts: number, locale: "zh" | "en" = "zh") {
  if (!ts) return "";
  const d = new Date(ts > 1e12 ? ts : ts * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(locale === "en" ? "en-US" : "zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatArgs(args: unknown) {
  try {
    return JSON.stringify(args ?? {}, null, 2);
  } catch {
    return String(args);
  }
}

function softParseClosedString(text: string, key: string): string | undefined {
  if (!text.includes(`"${key}"`)) return undefined;
  const closed = text.match(new RegExp(`"${key}"\\s*:\\s*"((?:\\\\.|[^"\\\\])*)"`));
  if (!closed) return undefined;
  try {
    return JSON.parse(`"${closed[1]}"`);
  } catch {
    return closed[1];
  }
}

/** Pull finished objects from a truncated `"tasks": [ ...` stream fragment. */
export function softParseTasksArray(raw: string): unknown[] | null {
  const text = raw || "";
  if (!text.includes('"tasks"')) return null;
  const start = text.search(/"tasks"\s*:\s*\[/);
  if (start < 0) return null;
  const bracket = text.indexOf("[", start);
  if (bracket < 0) return null;
  const items: unknown[] = [];
  let i = bracket + 1;
  while (i < text.length) {
    while (i < text.length && /[\s,]/.test(text[i]!)) i += 1;
    if (i >= text.length || text[i] === "]") break;
    if (text[i] !== "{") break;
    let depth = 0;
    let inStr = false;
    let esc = false;
    let j = i;
    for (; j < text.length; j += 1) {
      const ch = text[j]!;
      if (inStr) {
        if (esc) {
          esc = false;
          continue;
        }
        if (ch === "\\") {
          esc = true;
          continue;
        }
        if (ch === '"') inStr = false;
        continue;
      }
      if (ch === '"') {
        inStr = true;
        continue;
      }
      if (ch === "{") depth += 1;
      else if (ch === "}") {
        depth -= 1;
        if (depth === 0) {
          j += 1;
          break;
        }
      }
    }
    if (depth !== 0) break;
    const slice = text.slice(i, j);
    try {
      items.push(JSON.parse(slice));
    } catch {
      break;
    }
    i = j;
  }
  return items.length ? items : null;
}

type ParsedArgsCacheEntry = {
  raw: string;
  parsed: Record<string, unknown>;
  nextAt: number;
};

const _parsedArgsCache = new Map<string, ParsedArgsCacheEntry>();

function decodeJsonEscapes(text: string): string {
  if (!text.includes("\\")) return text;
  return text.replace(/\\(u[0-9a-fA-F]{4}|["\\/bfnrt])/g, (_match, esc: string) => {
    if (esc[0] === "u") return String.fromCharCode(parseInt(esc.slice(1), 16));
    switch (esc) {
      case "n":
        return "\n";
      case "t":
        return "\t";
      case "r":
        return "\r";
      case "b":
        return "\b";
      case "f":
        return "\f";
      case "\\":
        return "\\";
      case '"':
        return '"';
      case "/":
        return "/";
      default:
        return esc;
    }
  });
}

/** Best-effort parse of streaming write_file / tool JSON arguments. */
export function softParseToolArgs(
  raw: string,
  cacheKey?: string,
): Record<string, unknown> {
  const text = raw || "";
  if (!text) return { _partial: true };
  const complete = text.startsWith("{") && text.endsWith("}");
  const cached = cacheKey ? _parsedArgsCache.get(cacheKey) : undefined;
  // Re-parsing the whole growing content on every streamed token is O(n^2).
  // Reuse the last parse until enough new characters accumulated (or the JSON
  // looks complete).
  if (
    cached &&
    !complete &&
    text.length >= cached.raw.length &&
    text.length < cached.nextAt &&
    text.startsWith(cached.raw)
  ) {
    return cached.parsed;
  }
  let result: Record<string, unknown> | null = null;
  if (complete) {
    try {
      const data = JSON.parse(text);
      if (data && typeof data === "object" && !Array.isArray(data)) {
        result = data as Record<string, unknown>;
      }
    } catch {
      /* partial */
    }
  }
  if (!result) {
    const out: Record<string, unknown> = { _partial: true };
    const pathMatch = text.match(/"path"\s*:\s*"((?:\\.|[^"\\])*)"/);
    if (pathMatch) {
      try {
        out.path = JSON.parse(`"${pathMatch[1]}"`);
      } catch {
        out.path = pathMatch[1];
      }
    }
    const contentKey = text.search(/"content"\s*:\s*"/);
    if (contentKey >= 0) {
      const colon = text.indexOf(":", contentKey);
      let start = colon + 1;
      while (start < text.length && /\s/.test(text[start])) start += 1;
      if (text[start] === '"') start += 1;
      let end = start;
      while (end < text.length) {
        const quote = text.indexOf('"', end);
        if (quote < 0) {
          end = text.length;
          break;
        }
        let backslashes = 0;
        for (let k = quote - 1; k >= start && text[k] === "\\"; k -= 1) backslashes += 1;
        if (backslashes % 2 === 0) {
          end = quote;
          break;
        }
        end = quote + 1;
      }
      out.content = decodeJsonEscapes(text.slice(start, end));
    }
    for (const key of ["goal", "task", "query", "prompt", "context", "why", "how", "stop"] as const) {
      const value = softParseClosedString(text, key);
      if (value != null && out[key] == null) out[key] = value;
    }
    const tasks = softParseTasksArray(text);
    if (tasks) out.tasks = tasks;
    if (Object.keys(out).length === 1 && out._partial) {
      out._raw = text;
    }
    result = out;
  }
  if (cacheKey) {
    if (_parsedArgsCache.size > 64) _parsedArgsCache.clear();
    const step = text.length > 20_000 ? 256 : 64;
    _parsedArgsCache.set(cacheKey, {
      raw: text,
      parsed: result,
      nextAt: complete ? text.length + 1 : text.length + step,
    });
  }
  return result;
}

export function writeFilePreview(args: unknown): { path: string; content: string } | null {
  if (!args || typeof args !== "object") return null;
  const obj = args as Record<string, unknown>;
  const path = typeof obj.path === "string" ? obj.path : "";
  const content = typeof obj.content === "string" ? obj.content : "";
  if (!path && !content) return null;
  return { path, content };
}

export function formatBytes(n?: number) {
  if (n == null || Number.isNaN(n)) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function normalizeFileKind(kind?: string): string {
  if (!kind) return "text";
  if (kind === "office") return "document";
  if (kind === "binary") return "unsupported";
  return kind;
}

export function fileToDetail(
  file: FilePayload,
  opts?: { highlightQuery?: string; focusLine?: number },
): Exclude<DetailView, null> {
  const kind = normalizeFileKind(file.kind);
  return {
    type: "file",
    path: file.path,
    content: file.content || "",
    dirty: false,
    kind,
    mime: file.mime,
    size: file.size,
    preview: file.preview || "",
    editable: Boolean(file.editable ?? kind === "text"),
    message: file.message || (kind === "unsupported" ? "暂不支持预览此文件" : ""),
    rawUrl: fileRawUrl(file.path, file.workspace),
    workspace: file.workspace,
    highlightQuery: opts?.highlightQuery,
    focusLine: opts?.focusLine,
    forceEdit: false,
  };
}

export function langFromPath(path: string) {
  const lower = path.toLowerCase();
  if (lower.endsWith(".py")) return "python";
  if (lower.endsWith(".ts") || lower.endsWith(".tsx")) return "typescript";
  if (lower.endsWith(".js") || lower.endsWith(".jsx")) return "javascript";
  if (lower.endsWith(".json")) return "json";
  if (lower.endsWith(".md")) return "markdown";
  if (lower.endsWith(".css")) return "css";
  if (lower.endsWith(".html") || lower.endsWith(".htm")) return "html";
  if (lower.endsWith(".sh")) return "bash";
  return "";
}

let _seq = 0;
export const uid = () => `m_${++_seq}_${Date.now()}`;

const ATTACH_MARKER = "用户上传了以下附件，请根据附件内容进行分析与回答：";

export function parseUserAttachments(content: string): {
  text: string;
  attachments: MsgAttachment[];
} {
  const raw = content || "";
  const idx = raw.indexOf(ATTACH_MARKER);
  const attachPart = idx >= 0 ? raw.slice(idx) : raw;
  const text = idx >= 0 ? raw.slice(0, idx).trim() : raw;
  const attachments: MsgAttachment[] = [];
  const re = /### 附件：([^\n]+)\n路径：`([^`]+)`/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(attachPart)) !== null) {
    attachments.push({ name: m[1].trim(), path: m[2].trim() });
  }
  if (idx < 0 && attachments.length === 0) {
    return { text: raw, attachments: [] };
  }
  return { text, attachments };
}

/** Map persisted session messages → UI chat bubbles (hides internal turns). */
/** Soften skill tool-call prompts when restoring history without display text. */
export function normalizeRestoredUserContent(content: string): string {
  const text = (content || "").trim();
  if (!text.startsWith("请立即调用函数工具")) return text;
  const tool = text.match(/`(skill_[A-Za-z0-9_]+)`/)?.[1];
  const taskMatch = text.match(/task 参数为：(.+?)(?:。|$)/);
  const task = (taskMatch?.[1] || "").trim();
  if (task && !task.includes("可省略 task")) {
    const name = (tool || "skill").replace(/^skill_/, "").replace(/_/g, "-");
    return `/skill ${name} ${task}`;
  }
  if (tool) {
    return `/skill ${tool.replace(/^skill_/, "").replace(/_/g, "-")}`;
  }
  return text;
}

export const DELEGATE_TOOL_NAMES = new Set(["delegate_task", "delegate_dialogue"]);

function parseJsonValue(raw: string): unknown {
  const text = (raw || "").trim();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function toolArgsRecord(args: unknown): Record<string, unknown> {
  if (args && typeof args === "object" && !Array.isArray(args)) {
    return args as Record<string, unknown>;
  }
  return {};
}

export function stripToolCallMarkup(text: string): string {
  if (!text) return text;
  if (
    !/<tool_call\b|<function\s*=|<invoke\s+name=|<\/function>|<parameter\b|<\/parameter/i.test(
      text,
    )
  ) {
    return text;
  }
  let s = text.replace(/<\/?(?:minimax:)?tool_call>/gi, " ");
  s = s.replace(/<function\s*=[\s\S]*?(?:<\/function>|$)/gi, " ");
  s = s.replace(/<invoke\s+name=[^>]+>[\s\S]*?(?:<\/invoke>|$)/gi, " ");
  s = s.replace(/<parameter\s*=[^>]*>[\s\S]*?<\/parameter>/gi, " ");
  s = s.replace(/<\/parameter\s*=[^>]*>[\s\S]*?<\/parameter>/gi, " ");
  s = s.replace(/<\/parameter>\s*[A-Za-z_][\w]*\s*>[\s\S]*?<\/parameter>/gi, " ");
  s = s.replace(/<\/?parameter[^>]*>/gi, " ");
  s = s.replace(/(?:^|\s)function\s*=\s*[A-Za-z0-9_.-]+/g, " ");
  s = s.replace(/<\/(?:function|invoke)>/gi, " ");
  return s.replace(/\s+/g, " ").trim();
}

/** Keep one robot per slot when history restore + live replay both emit cards. */
export function dedupeCanvasNodes(nodes: SubNode[]): SubNode[] {
  const out: SubNode[] = [];
  for (const node of nodes) {
    const hit = out.find((x) => sameSubagentSlot(x, node));
    if (!hit) {
      out.push(node);
      continue;
    }
    const hitLen = (hit.transcript || []).length;
    const nextLen = (node.transcript || []).length;
    if (nextLen > hitLen) {
      const idx = out.indexOf(hit);
      out[idx] = {
        ...hit,
        ...node,
        children: hit.children?.length ? hit.children : node.children,
        transcript: node.transcript?.length ? node.transcript : hit.transcript,
      };
    } else if (node.children?.length && !hit.children?.length) {
      hit.children = node.children;
    }
  }
  return out;
}

export function asSubagentMsg(node: SubNode, stage?: number): ChatMsg {
  return {
    id: uid(),
    role: "subagent",
    content: node.summary || node.goal,
    subagent: node,
    stage,
    agent_id: node.id,
  };
}

const GENERIC_SUBAGENT_ROLES = new Set(["leaf", "orchestrator", "task", "subagent"]);

export function isGenericSubagentRole(role?: string): boolean {
  const r = (role || "").trim().toLowerCase();
  return !r || GENERIC_SUBAGENT_ROLES.has(r);
}

/** Match a live card to its spawn event without collapsing every `leaf` into one. */
export function sameSubagentSlot(
  existing: SubNode,
  incoming: { id?: string; role?: string; goal?: string },
): boolean {
  if (incoming.id && existing.id === incoming.id) return true;
  const existingId = String(existing.id || "");
  const incomingId = String(incoming.id || "");
  // Two distinct real workers are never the same slot.
  if (
    incomingId &&
    existingId &&
    !isEphemeralCanvasId(existingId) &&
    !isEphemeralCanvasId(incomingId)
  ) {
    return false;
  }
  // Two distinct pending/queued placeholders are separate slots even when goals
  // look alike — otherwise 3 workers collapse to 1 on the canvas.
  if (
    incomingId &&
    existingId &&
    isEphemeralCanvasId(existingId) &&
    isEphemeralCanvasId(incomingId) &&
    existingId !== incomingId
  ) {
    return false;
  }
  // Ephemeral ↔ real: allow goal match so start events bind onto pending cards.
  if (canvasGoalsMatch(existing.goal, incoming.goal)) return true;
  const role = (incoming.role || "").trim();
  if (
    role &&
    !isGenericSubagentRole(role) &&
    (existing.role === role ||
      existing.goal === role ||
      existing.goal.startsWith(`${role} —`) ||
      existing.goal.startsWith(`You are ${role}`))
  ) {
    return true;
  }
  return false;
}

/** Bind tool-payload workers onto the live tree without creating extra roots. */
export function unionCanvasNodes(
  tree: SubNode[],
  expanded: SubNode[],
  declared?: number,
): SubNode[] {
  // Prefer the longer side as the slot authority so a short tool replay cannot
  // wipe already-seeded workers (that caused "finished → only 2 robots").
  const preferTree = tree.length >= expanded.length;
  const primary = preferTree ? tree : expanded;
  const secondary = preferTree ? expanded : tree;
  const aligned = alignCanvasSlots(primary, secondary);
  const cap = Math.max(
    Number(declared) > 0 ? Number(declared) : 0,
    tree.length,
    expanded.length,
    peakCanvasSlotCount(aligned),
  );
  return nestHelperAgents(dedupeCanvasNodes(limitCanvasRoots(aligned, cap)));
}

export function delegateSlotCount(name: string, args: unknown): number {
  const rec = toolArgsRecord(args);
  if (name === "delegate_task") return taskItemsFromDelegateArgs(rec).length;
  if (name === "delegate_dialogue") return speakersFromDelegateArgs(rec).length;
  return 0;
}

export function declaredDelegateSlotCount(messages: ChatMsg[], stage: number): number {
  let fromTools = 0;
  const nodes: SubNode[] = [];
  for (const message of messages) {
    if ((message.stage ?? 0) !== stage) continue;
    if (message.role === "subagent" && message.subagent) {
      nodes.push(message.subagent);
    }
    if (message.role !== "tool" || !message.tool) continue;
    if (!DELEGATE_TOOL_NAMES.has(message.tool.name)) continue;
    fromTools += delegateSlotCount(message.tool.name, message.tool.args);
  }
  // Freeze high-water mark: partial tool JSON must not report "1" while three
  // pending cards are already on the board (that flickered the canvas to 1).
  return Math.max(fromTools, peakCanvasSlotCount(nodes));
}

/** Tool-arg count only — used to refuse expanding past the delegated task list. */
export function toolDeclaredSlotCount(messages: ChatMsg[], stage: number): number {
  let total = 0;
  for (const message of messages) {
    if ((message.stage ?? 0) !== stage || message.role !== "tool" || !message.tool) continue;
    if (!DELEGATE_TOOL_NAMES.has(message.tool.name)) continue;
    total += delegateSlotCount(message.tool.name, message.tool.args);
  }
  return total;
}

/** One pass over the thread: stage → canvas roots. Avoids O(stages × n) per render. */
export function groupCanvasRootsByStage(messages: ChatMsg[]): Map<number, SubNode[]> {
  const byStage = new Map<number, SubNode[]>();
  const delegateCounts = new Map<number, number>();
  for (const message of messages) {
    const stage = message.stage ?? 0;
    if (message.role === "subagent" && message.subagent) {
      const list = byStage.get(stage);
      if (list) list.push(message.subagent);
      else byStage.set(stage, [message.subagent]);
    } else if (
      message.role === "tool" &&
      message.tool &&
      DELEGATE_TOOL_NAMES.has(message.tool.name)
    ) {
      delegateCounts.set(
        stage,
        (delegateCounts.get(stage) || 0) +
          delegateSlotCount(message.tool.name, message.tool.args),
      );
    }
  }
  const out = new Map<number, SubNode[]>();
  for (const [stage, nodes] of byStage) {
    // Cap by max(tool args, already-seeded slots) so streaming never shrinks
    // the board, while still trimming a true surplus over the delegated list.
    const fromTools = delegateCounts.get(stage) || 0;
    const declared = Math.max(fromTools, peakCanvasSlotCount(nodes));
    const rooted = nestHelperAgents(dedupeCanvasNodes(limitCanvasRoots(nodes, declared)));
    // Team view: promote nested workers to peers — stripping children used to
    // hide still-running agents after the first one finished.
    let flat =
      rooted.every((n) => !isDialogueParty(n))
        ? flattenTeamCanvasRoots(rooted)
        : rooted;
    // Never paint fewer peers than distinct subagent messages already in the
    // thread for this stage (guards against nest/dedupe mid-run collapses).
    if (
      flat.length < nodes.length &&
      nodes.every((n) => !isDialogueParty(n))
    ) {
      flat = nodes.map((n) => ({ ...n, children: [], parent_id: "" }));
    }
    out.set(stage, flat);
  }
  return out;
}

export function canvasRootsForStage(messages: ChatMsg[], stage: number): SubNode[] {
  return groupCanvasRootsByStage(messages).get(stage) || [];
}

export function isDelegateToolMsg(message: ChatMsg): boolean {
  return Boolean(
    message.role === "tool" && message.tool && DELEGATE_TOOL_NAMES.has(message.tool.name),
  );
}

/** Index after which canvas cards for `stage` belong (delegate tool, not the thread tail). */
export function canvasInsertAfterIndex(messages: ChatMsg[], stage: number): number {
  let lastDelegate = -1;
  let lastTool = -1;
  let lastOfStage = -1;
  for (let i = 0; i < messages.length; i++) {
    const message = messages[i];
    if ((message.stage ?? 0) !== stage) continue;
    if (message.role === "subagent") continue;
    lastOfStage = i;
    if (message.role === "tool" && message.tool) {
      lastTool = i;
      if (DELEGATE_TOOL_NAMES.has(message.tool.name)) lastDelegate = i;
    }
  }
  if (lastDelegate >= 0) return lastDelegate;
  if (lastTool >= 0) return lastTool;
  return lastOfStage;
}

/** Splice canvas messages into the turn that spawned them — never after later user turns. */
export function placeCanvasMessages(
  messages: ChatMsg[],
  canvasMsgs: ChatMsg[],
  stage: number,
): ChatMsg[] {
  const without = messages.filter(
    (message) => !(message.role === "subagent" && (message.stage ?? 0) === stage),
  );
  if (!canvasMsgs.length) return without;
  const after = canvasInsertAfterIndex(without, stage);
  if (after >= 0) {
    return [...without.slice(0, after + 1), ...canvasMsgs, ...without.slice(after + 1)];
  }
  const nextIdx = without.findIndex((message) => (message.stage ?? 0) > stage);
  if (nextIdx >= 0) {
    return [...without.slice(0, nextIdx), ...canvasMsgs, ...without.slice(nextIdx)];
  }
  return [...without, ...canvasMsgs];
}

function partyOwnsTask(party: SubNode, task: SubNode): boolean {
  if (task.parent_id && (task.parent_id === party.id || task.parent_id === party.role)) {
    return true;
  }
  const label = (party.role || "").trim();
  if (!label || isGenericSubagentRole(label)) return false;
  const hay = `${task.goal || ""} ${task.role || ""}`;
  return hay.includes(label);
}

function isDialogueParty(node: SubNode): boolean {
  return node.kind === "party" || node.kind === "talk";
}

function isTaskWorker(node: SubNode): boolean {
  if (isDialogueParty(node)) return false;
  return node.kind === "task" || !node.kind || node.role === "leaf";
}

/**
 * Parallel delegate_task workers must stay as peer roots. A finished agent_tree
 * often wraps them under one parent — expanding that wrapper prevents the
 * canvas from briefly showing a single robot, then popping back to N.
 */
export function expandParallelCanvasRoots(nodes: SubNode[]): SubNode[] {
  if (!nodes.length) return nodes;
  if (
    nodes.length === 1 &&
    !isDialogueParty(nodes[0]) &&
    (nodes[0].children || []).length >= 1
  ) {
    const kids = nodes[0].children || [];
    // One finished parent with nested still-running siblings was painted as a
    // single card after we stripped children — promote every task child to a peer.
    if (kids.length >= 1 && kids.every((c) => isTaskWorker(c) || isDialogueParty(c))) {
      const peers = kids.map((child) => ({
        ...child,
        children: [],
        parent_id: "",
      }));
      const parent = nodes[0];
      const parentGoal = (parent.goal || "").trim();
      // Empty-goal wrapper → children only. A finished worker that swallowed
      // still-running siblings must stay visible alongside them.
      if (!parentGoal) return peers;
      return [{ ...parent, children: [], parent_id: "" }, ...peers];
    }
  }
  return nodes;
}

/** Team canvas: never hide nested workers by clearing children. */
export function flattenTeamCanvasRoots(nodes: SubNode[]): SubNode[] {
  if (nodes.some((n) => isDialogueParty(n))) return nodes;
  const expanded = expandParallelCanvasRoots(nodes);
  const out: SubNode[] = [];
  const seen = new Set<string>();
  const push = (n: SubNode) => {
    if (!n?.id || seen.has(n.id)) return;
    seen.add(n.id);
    out.push({ ...n, children: [], parent_id: "" });
  };
  for (const n of expanded) {
    const kids = n.children || [];
    if (kids.length >= 1 && isTaskWorker(n)) {
      // Promote nested task workers; drop empty wrappers.
      if ((n.goal || "").trim() && kids.length < 2) push(n);
      for (const k of kids) push(k);
      continue;
    }
    push(n);
  }
  return out;
}

/** Dialogue cast stays the roots; nested delegate_task helpers hang off their owner. */
export function nestHelperAgents(nodes: SubNode[]): SubNode[] {
  if (nodes.length < 2) return expandParallelCanvasRoots(nodes);
  const cloned = nodes.map((n) => ({ ...n, children: [...(n.children || [])] }));
  const byId = new Map(cloned.map((n) => [n.id, n]));
  const nested = new Set<string>();
  for (const node of cloned) {
    const pid = (node.parent_id || "").trim();
    if (!pid || pid === node.id) continue;
    const host =
      byId.get(pid) ||
      cloned.find(
        (p) =>
          p.id !== node.id &&
          ((p.role && p.role === pid) || (p.goal && p.goal === pid)),
      );
    if (!host) continue;
    // Never tuck a task worker under another task — that collapses a team of
    // three into one root as soon as parent_id arrives with the final tree.
    if (isTaskWorker(host) && isTaskWorker(node)) continue;
    if (!(host.children || []).some((c) => c.id === node.id)) {
      host.children = [...(host.children || []), node];
    }
    nested.add(node.id);
  }
  const remaining = cloned.filter((n) => !nested.has(n.id));
  const parties = remaining.filter((n) => isDialogueParty(n));
  const others = remaining.filter((n) => !isDialogueParty(n));
  if (parties.length < 2 || !others.length) {
    return expandParallelCanvasRoots(remaining);
  }
  const roots = parties.map((p) => ({ ...p, children: [...(p.children || [])] }));
  for (const task of others) {
    const host = roots.find((p) => partyOwnsTask(p, task)) || roots[roots.length - 1];
    if (!(host.children || []).some((c) => c.id === task.id)) {
      host.children = [...(host.children || []), task];
    }
  }
  return roots;
}

/** DeepSeek often double-encodes tasks as a JSON string; expand it to a list. */
export function normalizeDelegateTasksField(raw: unknown): unknown[] | null {
  if (raw == null) return null;
  if (Array.isArray(raw)) {
    const out: unknown[] = [];
    for (const item of raw) {
      if (typeof item === "string" && /^[[{]/.test(item.trim())) {
        try {
          const nested = JSON.parse(item.trim());
          if (Array.isArray(nested)) {
            out.push(...nested);
            continue;
          }
          if (nested && typeof nested === "object") {
            out.push(nested);
            continue;
          }
        } catch {
          /* keep as plain goal string */
        }
      }
      out.push(item);
    }
    return out;
  }
  if (typeof raw === "string") {
    const text = raw.trim();
    if (!text) return null;
    if (/^[[{]/.test(text)) {
      try {
        const parsed = JSON.parse(text);
        if (Array.isArray(parsed)) return parsed;
        if (parsed && typeof parsed === "object") return [parsed];
      } catch {
        /* fall through */
      }
    }
    return [{ goal: text }];
  }
  if (typeof raw === "object") return [raw];
  return null;
}

export function taskItemsFromDelegateArgs(args: Record<string, unknown>): { goal: string; role: string }[] {
  const items: { goal: string; role: string }[] = [];
  const tasks = normalizeDelegateTasksField(args.tasks);
  if (tasks && tasks.length) {
    for (const raw of tasks) {
      if (typeof raw === "string") {
        const goal = raw.trim();
        if (goal) items.push({ goal, role: "leaf" });
        continue;
      }
      if (raw && typeof raw === "object" && !Array.isArray(raw)) {
        const rec = raw as Record<string, unknown>;
        const goal = String(
          rec.goal || rec.task || rec.query || rec.prompt || rec.description || "",
        ).trim();
        if (goal) items.push({ goal, role: String(rec.role || "leaf") });
      }
    }
  }
  // Never fall back to top-level goal. DeepSeek-flash streams / completes with
  // only goal (first lane) and that painted a single robot for "N agents".
  // Canvas slots come exclusively from tasks[].
  return items;
}

function speakersFromDelegateArgs(args: Record<string, unknown>): { name: string; brief: string }[] {
  const out: { name: string; brief: string }[] = [];
  const raw = args.speakers;
  if (!Array.isArray(raw)) return out;
  for (const item of raw) {
    if (typeof item === "string") {
      const name = item.trim();
      if (name) out.push({ name, brief: "" });
      continue;
    }
    if (item && typeof item === "object" && !Array.isArray(item)) {
      const rec = item as Record<string, unknown>;
      const name = String(rec.name || rec.role || rec.side || "").trim();
      if (!name) continue;
      out.push({
        name,
        brief: String(rec.brief || rec.stance || rec.goal || "").trim(),
      });
    }
  }
  return out;
}

function isRunningToolStatus(status?: string, hasResult?: boolean): boolean {
  const raw = (status || "").toLowerCase();
  if (raw === "running" || raw === "pending" || raw === "streaming") return true;
  if (raw === "done" || raw === "error") return false;
  return !hasResult;
}

/** Turn persisted delegate_task / delegate_dialogue tool rows into subagent cards. */
export function subagentMessagesFromDelegateTool(m: {
  name?: string;
  call_id?: string;
  args?: unknown;
  result?: string;
  status?: string;
  stage?: number;
}): ChatMsg[] {
  const name = m.name || "";
  if (!DELEGATE_TOOL_NAMES.has(name)) return [];
  const args = toolArgsRecord(m.args);
  const callId = m.call_id || uid();
  const parsed = parseJsonValue(m.result || "");
  const hasResult = Boolean((m.result || "").trim());
  const running = isRunningToolStatus(m.status, hasResult);

  if (name === "delegate_task") {
    let items = taskItemsFromDelegateArgs(args);
    const rows = Array.isArray(parsed) ? parsed : [];
    if (!items.length) {
      for (const row of rows) {
        if (row && typeof row === "object" && !Array.isArray(row)) {
          const rec = row as Record<string, unknown>;
          const goal = String(rec.goal || "").trim();
          if (goal) items.push({ goal, role: "leaf" });
        }
      }
    }
    return items.map((item, i) => {
      const row =
        rows.find(
          (r) =>
            r &&
            typeof r === "object" &&
            !Array.isArray(r) &&
            Number((r as Record<string, unknown>).index) === i,
        ) || rows[i];
      const rec =
        row && typeof row === "object" && !Array.isArray(row)
          ? (row as Record<string, unknown>)
          : {};
      const summary = String(rec.summary || rec.text || rec.result || "").trim();
      const err = summary.startsWith("ERROR");
      const finished = !running;
      const node: SubNode = {
        id: canvasPlaceholderId("restored", callId, i),
        goal: item.goal,
        role: item.role || "leaf",
        kind: "task",
        parent_id: String(args.parent_id || args.owner || ""),
        status: err ? "error" : finished ? "done" : "running",
        summary: summary || undefined,
        activity: finished || err ? undefined : "运行中…",
        transcript: summary
          ? [{ id: uid(), kind: "assistant", text: stripToolCallMarkup(summary), turnAt: i }]
          : [],
      };
      return asSubagentMsg(node, m.stage);
    });
  }

  let speakers = speakersFromDelegateArgs(args);
  const resultObj =
    parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  if (!speakers.length && Array.isArray(resultObj?.speakers)) {
    for (const sp of resultObj.speakers) {
      const name = String(sp || "").trim();
      if (name) speakers.push({ name, brief: "" });
    }
  }
  const turns = Array.isArray(resultObj?.turns) ? resultObj.turns : [];
  const byName = new Map<string, SubTranscriptItem[]>();
  turns.forEach((raw, idx) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return;
    const rec = raw as Record<string, unknown>;
    const speaker = String(rec.name || "").trim();
    const text = String(rec.text || "").trim();
    if (!speaker || !text) return;
    const list = byName.get(speaker) || [];
    list.push({ id: uid(), kind: "assistant", text: stripToolCallMarkup(text), turnAt: idx });
    byName.set(speaker, list);
  });
  return speakers.map((sp, i) => {
    const transcript = byName.get(sp.name) || [];
    const summary = transcript
      .map((item) => (item.kind === "assistant" ? item.text : ""))
      .filter(Boolean)
      .join("\n\n");
    const done = hasResult && !running;
    const node: SubNode = {
      id: canvasPlaceholderId("restored", callId, i),
      goal: sp.brief ? `${sp.name} — ${sp.brief}` : sp.name,
      role: sp.name,
      kind: "party",
      status: done ? "done" : "running",
      summary: summary || undefined,
      activity: done ? undefined : "运行中…",
      transcript,
    };
    return asSubagentMsg(node, m.stage);
  });
}

/** Loop max — `Math.max(...arr)` overflows the call stack on large arrays. */
function maxOf(values: number[], floor = -Infinity): number {
  let out = floor;
  for (const value of values) {
    if (value > out) out = value;
  }
  return out;
}

function latestCanvasTree(agentTree?: unknown[]): unknown[] {
  if (!Array.isArray(agentTree) || !agentTree.length) return [];
  const rows = agentTree.filter((raw) => raw && typeof raw === "object" && !Array.isArray(raw));
  const waves = rows
    .map((raw) => Number((raw as Record<string, unknown>).turn || 0))
    .filter(Number.isFinite);
  const latestTurn = maxOf(waves, 0);
  if (latestTurn > 0) {
    return rows.filter(
      (raw) => Number((raw as Record<string, unknown>).turn || 0) === latestTurn,
    );
  }
  return rows;
}

export function canvasTurnFromAgentTree(agentTree?: unknown[]): number {
  const rows = latestCanvasTree(agentTree);
  const turns = rows
    .map((raw) => Number((raw as Record<string, unknown>).turn || 0))
    .filter((n) => Number.isFinite(n) && n > 0);
  return turns.length ? maxOf(turns, 0) : 0;
}

export function nodesFromAgentTree(agentTree?: unknown[]): SubNode[] {
  return nestHelperAgents(
    latestCanvasTree(agentTree)
      .map((raw) => canvasItemToNode(raw))
      .filter((n): n is SubNode => Boolean(n?.id)),
  );
}

function stripCancelControlNotice(text: string): string {
  if (!text) return text;
  if (
    !text.includes("用户已停止本轮生成") &&
    !text.includes("上一轮生成已中断") &&
    !text.includes("请等待下一条用户指令")
  ) {
    return text;
  }
  return text
    .split("\n")
    .filter((line) => {
      const s = line.trim();
      if (!s) return true;
      if (s.includes("用户已停止本轮生成") || s.includes("上一轮生成已中断")) return false;
      return true;
    })
    .join("\n")
    .trim();
}

export function mapSessionMessages(
  messages: SessionDetailMessage[],
  agentTree?: unknown[],
): ChatMsg[] {
  const treeRoots = nodesFromAgentTree(agentTree);
  const expandedByStage = new Map<number, SubNode[]>();
  const out: ChatMsg[] = [];
  let stage = 0;
  for (const m of messages || []) {
    if (m.role === "user") {
      if (isHiddenUserContent(m.content || "")) continue;
      stage += 1;
      const parsed = parseUserAttachments(
        normalizeRestoredUserContent(m.content || ""),
      );
      out.push({
        id: uid(),
        role: "user",
        content: parsed.text,
        attachments: parsed.attachments.length ? parsed.attachments : undefined,
        stage,
        agent_id: m.agent_id,
        ts: m.ts ? m.ts * 1000 : undefined,
      });
      continue;
    }
    if (m.role === "assistant") {
      const content = stripCancelControlNotice(
        stripToolCallMarkup((m.content || "").trim()),
      );
      if (!content && !m.reasoning) continue;
      const jobMeta = m.sidekick?.kind === "shell_job_done" ? m.sidekick : null;
      const jobId = String(jobMeta?.job_id || "").trim();
      out.push({
        id: jobId ? `job-done-${jobId}` : uid(),
        role: "assistant",
        content,
        reasoning: m.reasoning || undefined,
        stage,
        agent_id: m.agent_id,
        ts: m.ts ? m.ts * 1000 : undefined,
        jobNotice: jobId
          ? {
              job_id: jobId,
              status: String(jobMeta?.status || "exited"),
              exit_code: jobMeta?.exit_code ?? null,
            }
          : undefined,
      });
      continue;
    }
    if (m.role === "tool") {
      const name = m.name || "tool";
      const expanded = subagentMessagesFromDelegateTool({
        name,
        call_id: m.call_id,
        args: m.args,
        result: m.result,
        status: m.status,
        stage,
      });
      if (expanded.length) {
        const nodes = expanded
          .map((row) => row.subagent)
          .filter((n): n is SubNode => Boolean(n));
        expandedByStage.set(
          stage,
          unionCanvasNodes(
            expandedByStage.get(stage) || [],
            nodes,
            (expandedByStage.get(stage) || []).length + nodes.length,
          ),
        );
      }
      const callId = m.call_id || uid();
      const statusRaw = (m.status || "done").toLowerCase();
      const status: ToolCard["status"] =
        statusRaw === "error"
          ? "error"
          : statusRaw === "pending"
            ? "pending"
            : statusRaw === "running" || statusRaw === "streaming"
              ? "running"
              : "done";
      const tool: ToolCard = {
        id: uid(),
        callId,
        name,
        args: m.args ?? {},
        result: m.result || "",
        status,
        summary:
          name === "read_file"
            ? formatReadFileSummary(m.args ?? {}, m.result || "")
            : formatToolSummary(name, m.args ?? {}),
      };
      out.push({
        id: tool.id,
        role: "tool",
        content: "",
        tool,
        stage,
        ts: m.ts ? m.ts * 1000 : undefined,
      });
    }
  }
  const existingStages = [...new Set(out.map((m) => m.stage ?? 0).filter((n) => n > 0))];
  const latestStage = maxOf([...existingStages, stage], 1);
  const treeTurn = canvasTurnFromAgentTree(agentTree);
  const toolStages = [...expandedByStage.keys()];
  const treeStage = existingStages.includes(treeTurn)
    ? treeTurn
    : toolStages.length
      ? maxOf(toolStages, 0)
      : latestStage;
  if (treeRoots.length) {
    const fromTools = expandedByStage.get(treeStage) || [];
    expandedByStage.set(
      treeStage,
      unionCanvasNodes(
        treeRoots,
        fromTools,
        Math.max(fromTools.length, treeRoots.length, peakCanvasSlotCount(treeRoots)),
      ),
    );
  }
  let placed = out;
  for (const [stageKey, nodes] of expandedByStage) {
    const msgs = nodes.map((n) => asSubagentMsg(n, stageKey));
    if (!msgs.length) continue;
    placed = placeCanvasMessages(placed, msgs, stageKey);
  }
  return placed;
}

/** One plugin-page activity event as an inline transcript row. */
export function pluginEventToChatMsg(event: PluginActivityEvent): ChatMsg {
  return {
    id: `plugin-${event.id}`,
    role: "plugin",
    content: String(event.summary || ""),
    plugin: {
      id: String(event.plugin_id || ""),
      name: String(event.plugin_name || event.plugin_id || ""),
      topic: String(event.topic || ""),
    },
    ts: Number(event.at || 0) * 1000,
  };
}

/** Interleave plugin activity into a loaded transcript by timestamp. */
export function mergePluginActivity(
  messages: ChatMsg[],
  events?: PluginActivityEvent[],
): ChatMsg[] {
  if (!events?.length) return messages;
  const out = [...messages];
  for (const event of events) {
    const row = pluginEventToChatMsg(event);
    if (out.some((m) => m.id === row.id)) continue;
    let at = out.findIndex((m) => (m.ts ?? 0) > (row.ts ?? 0));
    if (at < 0) at = out.length;
    out.splice(at, 0, row);
  }
  return out;
}

function canvasStatus(raw: unknown): SubNode["status"] {
  const s = String(raw || "").toLowerCase();
  if (s === "running" || s === "pending" || s === "streaming") return "running";
  if (s === "error") return "error";
  return "done";
}

function canvasItemToNode(raw: unknown, depth = 0): SubNode | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  // Defensive depth cap: a malformed/cyclic tree would otherwise recurse
  // until the JS call stack overflows during render.
  if (depth > 64) return null;
  const rec = raw as Record<string, unknown>;
  const id = String(rec.child_id || rec.id || "").trim();
  if (!id) return null;
  const kind =
    rec.kind === "party" || rec.kind === "talk" || rec.kind === "task" ? rec.kind : "task";
  const kids = Array.isArray(rec.children) ? rec.children : [];
  const transcriptRaw = Array.isArray(rec.transcript) ? rec.transcript : [];
  const transcript: SubTranscriptItem[] = transcriptRaw.flatMap((item, i): SubTranscriptItem[] => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return [];
    const row = item as Record<string, unknown>;
    if (row.kind === "tool") {
      const name = String(row.name || "tool");
      return [
        {
          id: uid(),
          kind: "tool" as const,
          tool: {
            id: uid(),
            callId: String(row.call_id || uid()),
            name,
            summary: name,
            status: "done" as const,
            result: String(row.result || ""),
          },
        },
      ];
    }
    const text = stripToolCallMarkup(String(row.text || row.content || ""));
    const reasoning = String(row.reasoning || "");
    if (!text && !reasoning) return [];
    return [
      {
        id: uid(),
        kind: "assistant" as const,
        text,
        reasoning: reasoning || undefined,
        turnAt: i,
      },
    ];
  });
  const status = canvasStatus(rec.status);
  return {
    id,
    goal: String(rec.goal || rec.label || rec.party || ""),
    role: String(rec.party || rec.role || "leaf"),
    kind,
    parent_id: String(rec.parent_id || ""),
    status,
    summary: String(rec.summary || "").trim() || undefined,
    activity: status === "running" ? String(rec.activity || "") || undefined : undefined,
    transcript,
    children: kids
      .map((c) => canvasItemToNode(c, depth + 1))
      .filter((n): n is SubNode => Boolean(n)),
  };
}

export function findSubNode(node: SubNode, id: string): SubNode | null {
  // Iterative + visited: cyclic canvas nodes must not overflow the stack.
  const stack: SubNode[] = [node];
  const seen = new Set<SubNode>();
  while (stack.length) {
    const current = stack.pop()!;
    if (!current || seen.has(current)) continue;
    seen.add(current);
    if (current.id === id) return current;
    const children = current.children || [];
    for (let i = children.length - 1; i >= 0; i -= 1) stack.push(children[i]);
  }
  return null;
}

/** Walk a forest of top-level subagent messages for an id (incl. nested children). */
export function findSubNodeInMessages(
  messages: Array<{ role?: string; subagent?: SubNode | null }>,
  id: string,
): SubNode | null {
  if (!id) return null;
  for (const m of messages) {
    if (m.role !== "subagent" || !m.subagent) continue;
    const hit = findSubNode(m.subagent, id);
    if (hit) return hit;
  }
  return null;
}

/**
 * Locate a subagent card for a live child id. Prefer exact id; if missing,
 * bind onto a running ephemeral slot that matches the same goal/role.
 */
export function locateSubagentHost(
  messages: Array<{ role?: string; subagent?: SubNode | null }>,
  childId: string,
  hint?: { goal?: string; role?: string },
): { root: SubNode; targetId: string } | null {
  if (!childId) return null;
  for (const m of messages) {
    if (m.role !== "subagent" || !m.subagent) continue;
    if (findSubNode(m.subagent, childId)) {
      return { root: m.subagent, targetId: childId };
    }
  }
  if (!hint) return null;
  for (const m of messages) {
    if (m.role !== "subagent" || !m.subagent) continue;
    let slot: SubNode | null = null;
    const stack: SubNode[] = [m.subagent];
    const seen = new Set<SubNode>();
    while (stack.length && !slot) {
      const node = stack.pop()!;
      if (!node || seen.has(node)) continue;
      seen.add(node);
      if (
        isEphemeralCanvasId(node.id) &&
        node.status === "running" &&
        sameSubagentSlot(node, { id: childId, goal: hint.goal, role: hint.role })
      ) {
        slot = node;
        break;
      }
      for (const c of node.children || []) stack.push(c);
    }
    if (slot) return { root: m.subagent, targetId: slot.id };
  }
  return null;
}

/** Short name for a spawned agent on the canvas / detail header. */
export function subagentDisplayName(node: SubNode, fallback = "Agent"): string {
  const role = (node.role || "").trim();
  if (role && role !== "leaf" && role !== "orchestrator" && !isColorSideLabel(role)) {
    return role;
  }
  const goal = (node.goal || "").trim();
  const dash = goal.split(/[—–-]/)[0]?.trim() || "";
  const fromGoal = dash || goal;
  if (fromGoal && !isColorSideLabel(fromGoal)) return fromGoal;
  return fallback;
}

/** 红方/蓝方 clash with canvas robot hues — never show them as labels. */
export function isColorSideLabel(name: string): boolean {
  const n = (name || "").trim();
  return /^(红方|蓝方|红队|蓝队|红色方|蓝色方|red(?:\s*team)?|blue(?:\s*team)?|team\s*red|team\s*blue)$/i.test(
    n,
  );
}

/** Before the first token, streaming looks like output — label it as thinking. */
export function streamPhaseSuffix(
  streaming: boolean,
  opts: { reasoningStreaming?: boolean; text?: string; reasoning?: string },
  t: (key: "thinking" | "outputting") => string,
): string {
  if (!streaming) return "";
  const hasText = Boolean((opts.text || "").trim());
  if (opts.reasoningStreaming || !hasText) return ` · ${t("thinking")}`;
  return ` · ${t("outputting")}`;
}

export function mapSubNode(
  node: SubNode,
  id: string,
  fn: (s: SubNode) => SubNode,
  depth = 0,
  seen: Set<SubNode> = new Set(),
): SubNode | null {
  if (!node || seen.has(node) || depth > 64) return null;
  seen.add(node);
  if (node.id === id) return fn(node);
  if (!node.children?.length) return null;
  let found = false;
  const children = node.children.map((child) => {
    const next = mapSubNode(child, id, fn, depth + 1, seen);
    if (next) {
      found = true;
      return next;
    }
    return child;
  });
  return found ? { ...node, children } : null;
}
