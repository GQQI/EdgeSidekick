import {
  json,
} from "./transport";

export type McpServer = {
  id: string;
  name: string;
  transport?: string;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  env_keys?: string[];
  url?: string;
  headers?: Record<string, string>;
  header_keys?: string[];
  enabled: boolean;
  source?: string;
  /** Populated by GET /api/mcp from runtime health. */
  ok?: boolean;
  error?: string | null;
  health?: string;
};

export type McpSetup = {
  version: number;
  servers: McpServer[];
  mcpServers?: Record<string, Record<string, unknown>>;
};

export const fetchMcp = () => json<McpSetup>("/api/mcp");

export const saveMcp = (setup: McpSetup) =>
  json<McpSetup & { status?: string }>("/api/mcp", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(setup),
  });

export const testMcpServer = (server: McpServer) =>
  json<{ ok: boolean; error?: string; tool_count?: number; tools?: unknown[] }>(
    "/api/mcp/test",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(server),
    },
  );


export type McpToolInfo = {
  server_id: string;
  server_name: string;
  name: string;
  qualified: string;
  description: string;
  input_schema?: Record<string, unknown>;
};

export const fetchMcpTools = () =>
  json<{ tools: McpToolInfo[]; count: number }>("/api/mcp/tools");


export type McpCatalogEntry = {
  id: string;
  name: string;
  description: string;
  author: string;
  license: string;
  homepage: string;
  category: string;
  tags: string[];
  offline_capable: boolean;
  requires_api_key: boolean;
  requires_network: boolean;
  transport: string;
  command: string;
  args: string[];
  env_placeholders: string[];
  install_hint: string;
  package: string;
  installed: boolean;
};

export type McpCatalog = {
  items: McpCatalogEntry[];
  categories: string[];
};

export const fetchMcpCatalog = () => json<McpCatalog>("/api/mcp/catalog");

export const installMcpCatalog = (body: { id: string; args?: string[]; env?: Record<string, string> }) =>
  json<McpSetup & { status?: string; id?: string; catalog?: McpCatalog }>("/api/mcp/catalog/install", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const uninstallMcpCatalog = (id: string) =>
  json<McpSetup & { status?: string; id?: string; catalog?: McpCatalog }>("/api/mcp/catalog/uninstall", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });

/* ---- Plugins (插件应用): marketplace, installed plugins, credentials, OAuth ---- */
