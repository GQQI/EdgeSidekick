import type { PluginActivityEvent } from "../pluginActivity";
import {
  json,
} from "./transport";

/** `id` is a stable hash of the resolved folder path — case/slash-insensitive,
 * so tabs/history are queried by id, never by comparing raw path strings. */
export type SessionWorkspaceRef = { path: string; name: string; id?: string };

export const createSession = (workspace?: string) =>
  json<{ id: string; demo: boolean; workspace?: SessionWorkspaceRef | null }>(
    "/api/sessions",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workspace: workspace || null }),
    },
  );

export type SessionItem = {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  messages: number;
  user_turns?: number;
  busy?: boolean;
  demo?: boolean;
  source?: string;
  workspace?: string;
  workspace_id?: string;
  workspace_name?: string;
  is_current_workspace?: boolean;
};

export type SessionsPage = {
  items: SessionItem[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
};

export type SessionDetailMessage = {
  role: string;
  content?: string;
  reasoning?: string;
  name?: string;
  call_id?: string;
  args?: unknown;
  result?: string;
  status?: string;
  agent_id?: string;
  /** Unix seconds when this turn/tool call was recorded (older history may lack it). */
  ts?: number;
  sidekick?: { kind?: string; job_id?: string; status?: string; exit_code?: number | null };
};

export type SessionDetail = {
  id: string;
  title: string;
  workspace?: SessionWorkspaceRef | null;
  messages: SessionDetailMessage[];
  tokens: number;
  limit?: number;
  demo: boolean;
  busy?: boolean;
  agent_tree?: unknown[];
  plugin_events?: PluginActivityEvent[];
  pending_plugin_interactions?: Array<{
    id: string;
    plugin_id: string;
    plugin_name?: string;
    slot?: string;
    tool?: string;
    kind?: string;
    prompt?: string;
    params?: unknown;
  }>;
  pending_approvals?: Array<{
    id: string;
    tool: string;
    args?: unknown;
    summary?: string;
  }>;
  pending_asks?: Array<{
    id: string;
    question: string;
    options?: Array<{ key: string; label: string }>;
    allow_custom?: boolean;
    custom_label?: string;
  }>;
  pending_plans?: Array<{
    id: string;
    summary?: string;
    tasks?: Array<{ id?: string; title: string; detail?: string; status?: string }>;
  }>;
  /** Plan currently being executed server-side (null when idle). */
  active_plan?: {
    plan_id: string;
    summary?: string;
    shape_contract?: Record<string, unknown>;
    tasks?: Array<{ id?: string; title: string; detail?: string; status?: string }>;
  } | null;
};

export const HISTORY_PAGE_SIZE = 20;

export const fetchSessions = (
  page = 1,
  pageSize = HISTORY_PAGE_SIZE,
  scope?: { workspaceId?: string | null; workspace?: string | null },
) => {
  let url = `/api/sessions?page=${encodeURIComponent(String(page))}&page_size=${encodeURIComponent(String(pageSize))}`;
  // Query by stable id when we have one — never fall back to comparing raw
  // path strings across two different requests (case/slash drift on Windows).
  if (scope?.workspaceId) {
    url += `&workspace_id=${encodeURIComponent(scope.workspaceId)}`;
  } else if (scope?.workspace) {
    url += `&workspace=${encodeURIComponent(scope.workspace)}`;
  }
  return json<SessionsPage>(url);
};
export const fetchSession = (id: string) => json<SessionDetail>(`/api/sessions/${id}`);
export const stopSession = (id: string) =>
  json<{ status: string }>(`/api/sessions/${id}/stop`, { method: "POST" });
export const truncateSession = (
  id: string,
  keepUserTurns: number,
  opts?: { restoreFiles?: boolean },
) =>
  json<{
    status: string;
    session_id: string;
    keep_user_turns: number;
    messages: number;
    restore_files?: boolean;
    file_undo?: {
      undone_count?: number;
      partial?: boolean;
      errors?: string[];
      undone?: { op?: string }[];
    };
  }>(`/api/sessions/${id}/truncate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      keep_user_turns: keepUserTurns,
      restore_files: Boolean(opts?.restoreFiles),
    }),
  });

/** File writes restored by edit→resend. Checkpoints are not file changes. */
export function restoredFileCount(fileUndo?: {
  undone_count?: number;
  undone?: { op?: string }[];
}): number {
  const items = fileUndo?.undone;
  if (Array.isArray(items)) {
    return items.filter((item) => item?.op && item.op !== "checkpoint").length;
  }
  return fileUndo?.undone_count ?? 0;
}
