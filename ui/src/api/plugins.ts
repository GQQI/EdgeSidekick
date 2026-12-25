import type { PluginActivityEvent } from "../pluginActivity";
import type { PluginStreamEvent } from "../pluginStream";
import { downloadAuthedFile } from "./files";
import {
  apiFetch,
  authHeaders,
  json,
} from "./transport";


export type PluginCredentialField = {
  name: string;
  label: string;
  type: "secret" | "text" | "select";
  required: boolean;
  default: string;
  placeholder: string;
  help: string;
  url: string;
  options: Array<{ value: string; label: string }>;
};

export type PluginToolSpec = {
  name: string;
  label: string;
  description: string;
  readonly: boolean;
};

export type PluginCredentialStatus = {
  configured: boolean;
  missing: string[];
  fields: Record<string, { set: boolean; value?: string }>;
};

export type PluginSlot = "overlay" | "activity" | "settings";

/** Stable capability ids returned by the server for every plugin. */
export type PluginSurface = "app" | "overlay" | "settings" | "tools";

export type PluginCapabilities = {
  surfaces: PluginSurface[];
  has_ui: boolean;
  has_tools: boolean;
  slots: PluginSlot[];
  tool_names: string[];
};

export type PluginValidation = {
  ok: boolean;
  path: string;
  id: string;
  name: string;
  version: string;
  errors: string[];
  warnings: string[];
  surfaces: PluginSurface[];
  capabilities: PluginCapabilities;
  implemented: string[];
};

export type PluginVersionRow = {
  version: string;
  active: boolean;
  author?: string;
  package_source?: string;
  source?: string;
  origin?: string;
  installed_at?: number;
  updated_at?: number;
};

export const PLUGIN_CHROME_PANEL = "panel" as const;
export const PLUGIN_CHROME_BARE = "bare" as const;
export type PluginChrome = typeof PLUGIN_CHROME_PANEL | typeof PLUGIN_CHROME_BARE;

export type InstalledPlugin = {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  /** Package-declared provenance (来源). */
  package_source?: string;
  category: string;
  tags: string[];
  homepage: string;
  network: string[];
  icon: string;
  credentials: PluginCredentialField[];
  tools: PluginToolSpec[];
  oauth: { scopes: string[]; label: string; token_field: string } | null;
  enabled: boolean;
  /** Install channel: upload / url / marketplace. */
  source: string;
  install_source?: string;
  origin: string;
  active_version?: string;
  versions?: PluginVersionRow[];
  version_count?: number;
  installed_at?: number;
  updated_at?: number;
  credential_status: PluginCredentialStatus;
  agent_tools: string[];
  readme?: string;
  verify?: PluginCallResult;
  offline?: boolean;
  tool_count?: number;
  capabilities?: PluginCapabilities;
  validation?: PluginValidation;
  ui?: {
    entry: string;
    slots: PluginSlot[];
    label: string;
    edge: "right" | "left";
    size: number;
    chrome?: PluginChrome;
  } | null;
};

export type MarketItem = {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  category: string;
  tags: string[];
  homepage: string;
  icon: string;
  network?: string[];
  tools: string[];
  tool_specs?: PluginToolSpec[];
  tool_count?: number;
  offline?: boolean;
  readme: string;
  source: "bundled" | "remote";
  source_name: string;
  source_url?: string;
  installed: boolean;
  installed_version: string;
  update_available: boolean;
};

export type MarketCatalog = {
  items: MarketItem[];
  categories: string[];
  sources: string[];
  errors: Array<{ source: string; error: string }>;
};

export type PluginCallResult = { ok: boolean; result?: string; error?: string };

const pluginJsonBody = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const fetchPlugins = () => json<InstalledPlugin[]>("/api/plugins");
export const fetchPlugin = (id: string) => json<InstalledPlugin>(`/api/plugins/${encodeURIComponent(id)}`);

/** Plugin HTML for a sandboxed frame. The iframe itself cannot send the login header. */
export async function fetchPluginDocument(path: string): Promise<string> {
  const headers = await authHeaders();
  const res = await apiFetch(path, { headers });
  if (!res.ok) {
    let detail = `加载插件页面失败：${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail) detail = body.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return res.text();
}
export const fetchMarketplace = (refresh = false) =>
  json<MarketCatalog>(`/api/plugins/marketplace${refresh ? "?refresh=true" : ""}`);
export const saveMarketplaceSources = (sources: string[]) =>
  json<MarketCatalog>("/api/plugins/marketplace/sources", pluginJsonBody("PUT", { sources }));
export const installPlugin = (target: { id?: string; url?: string }) =>
  json<InstalledPlugin>("/api/plugins/install", pluginJsonBody("POST", target));
export const generatePlugin = (task: string) =>
  json<InstalledPlugin & { message?: string }>("/api/plugins/generate", pluginJsonBody("POST", { task }));
export const setPluginEnabled = (id: string, enabled: boolean) =>
  json<InstalledPlugin>(`/api/plugins/${encodeURIComponent(id)}`, pluginJsonBody("PATCH", { enabled }));
export const uninstallPlugin = (id: string) =>
  json<{ status: string }>(`/api/plugins/${encodeURIComponent(id)}`, { method: "DELETE" });
export const setPluginActiveVersion = (id: string, version: string) =>
  json<InstalledPlugin>(
    `/api/plugins/${encodeURIComponent(id)}/version`,
    pluginJsonBody("PUT", { version }),
  );
export const uninstallPluginVersion = (id: string, version: string) =>
  json<{
    status: string;
    removed_plugin?: boolean;
    version?: string;
    active_version?: string;
    plugin?: InstalledPlugin;
  }>(`/api/plugins/${encodeURIComponent(id)}/versions/${encodeURIComponent(version)}`, {
    method: "DELETE",
  });
export const savePluginCredentials = (id: string, values: Record<string, string>, clear: string[] = [], verify = true) =>
  json<InstalledPlugin>(`/api/plugins/${encodeURIComponent(id)}/credentials`, pluginJsonBody("PUT", { values, clear, verify }));
export const verifyPlugin = (id: string) =>
  json<PluginCallResult>(`/api/plugins/${encodeURIComponent(id)}/verify`, { method: "POST" });
export const startPluginOAuth = (id: string) =>
  json<{ url: string; state: string; redirect_uri?: string }>(`/api/plugins/${encodeURIComponent(id)}/oauth/start`, { method: "POST" });
export const invokePluginTool = (id: string, tool: string, params: Record<string, unknown>) =>
  json<PluginCallResult>(
    `/api/plugins/${encodeURIComponent(id)}/tools/${encodeURIComponent(tool)}/invoke`,
    pluginJsonBody("POST", { params }),
  );
export const invokePluginChat = (
  id: string,
  message: string,
  history: Array<{ role?: string; content?: string }> = [],
) =>
  json<{ ok: boolean; reply?: string; error?: string }>(
    `/api/plugins/${encodeURIComponent(id)}/ui/chat`,
    pluginJsonBody("POST", { message, history }),
  );

/** Plugin page → host: append one activity event to the current chat. */
export const appendPluginEvent = (
  sessionId: string,
  event: { plugin_id: string; topic?: string; summary: string; data?: unknown },
) =>
  json<PluginActivityEvent>(
    `/api/sessions/${encodeURIComponent(sessionId)}/plugin-events`,
    pluginJsonBody("POST", event),
  );

/** Plugin page → host: resolve a blocked plugin tool interaction. */
export const answerPluginInteraction = (
  sessionId: string,
  requestId: string,
  value: unknown,
) =>
  json<{ status: string; request_id: string }>(
    `/api/sessions/${encodeURIComponent(sessionId)}/plugin-interactions/${encodeURIComponent(requestId)}`,
    pluginJsonBody("POST", { value }),
  );

/** Plugin page → session hub: live event, optionally delivered to the agent. */
export const publishPluginStream = (
  sessionId: string,
  body: {
    plugin_id: string;
    type?: string;
    summary?: string;
    data?: unknown;
    to_agent?: boolean;
    durable?: boolean;
    to_tool?: boolean;
  },
) =>
  json<PluginStreamEvent & { to_tool?: boolean; delivered?: number }>(
    `/api/sessions/${encodeURIComponent(sessionId)}/plugin-stream`,
    pluginJsonBody("POST", body),
  );

/** Long-lived SSE from the session hub. Reconnect by calling again. */
export async function subscribePluginStream(
  sessionId: string,
  onEvent: (event: PluginStreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const headers = await authHeaders({ Accept: "text/event-stream" });
  const r = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/plugin-stream`, {
    method: "GET",
    headers,
    signal,
  });
  if (!r.ok || !r.body) throw new Error(`plugin stream failed: ${r.status}`);
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const blocks = buf.split(/\r?\n\r?\n/);
    buf = blocks.pop() || "";
    for (const block of blocks) {
      let eventName = "";
      const dataLines: string[] = [];
      for (const line of block.replace(/\r/g, "").split("\n")) {
        if (!line || line.startsWith(":")) continue;
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (eventName === "ping" || !dataLines.length) continue;
      try {
        const parsed = JSON.parse(dataLines.join("\n")) as PluginStreamEvent;
        if (parsed && parsed.plugin_id) onEvent(parsed);
      } catch {
        /* ignore malformed frame */
      }
    }
  }
}


export async function fetchPluginGuide(): Promise<string> {
  const headers = await authHeaders();
  const res = await apiFetch("/api/plugins/guide", { headers });
  if (!res.ok) throw new Error(`加载开发说明失败：${res.status}`);
  return res.text();
}

export async function downloadPluginTemplate(): Promise<void> {
  await downloadAuthedFile("/api/plugins/template.zip", "hello-plugin.zip");
}

/** Download one installed plugin's active package as a re-installable zip. */
export async function exportInstalledPlugin(id: string, filename?: string): Promise<void> {
  await downloadAuthedFile(
    `/api/plugins/${encodeURIComponent(id)}/export`,
    filename || `${id}.zip`,
  );
}

export async function uploadPlugin(file: File): Promise<InstalledPlugin> {
  const fd = new FormData();
  fd.append("file", file);
  const headers = await authHeaders();
  const r = await apiFetch("/api/plugins/upload", { method: "POST", body: fd, headers });
  if (!r.ok) {
    let detail = `上传失败：${r.status}`;
    try {
      const body = (await r.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return r.json() as Promise<InstalledPlugin>;
}
