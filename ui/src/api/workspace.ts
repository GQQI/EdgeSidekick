import type { ModelSetup } from "../types/modelSetup";
import { normalizeModelSetup } from "../types/modelSetup";
import {
  json,
} from "./transport";
import type { SessionWorkspaceRef } from "./sessions";
import type {
  WorkspaceItem,
} from "./types";

export const fetchMemory = async () =>
  (await json<{ content: string }>("/api/memory")).content || "";
export const saveMemory = (content: string) =>
  json("/api/memory", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
export type MemoryItem = {
  id: string;
  title: string;
  content: string;
  tags: string[];
  enabled: boolean;
  pin?: boolean;
  updated_at?: number;
};
export type MemoryCategory = {
  id: string;
  name: string;
  memories: MemoryItem[];
};
export type MemoryLibrary = {
  version: number;
  categories: MemoryCategory[];
};

export const fetchMemoryLibrary = () => json<MemoryLibrary>("/api/memory/library");
export const saveMemoryLibrary = (library: MemoryLibrary) =>
  json<{ status: string; library: MemoryLibrary }>("/api/memory/library", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(library),
  });
export const fetchModel = async () =>
  normalizeModelSetup(await json<unknown>("/api/model"));

export const saveModel = async (patch: Partial<ModelSetup>) => {
  const res = await json<{ status: string; config: unknown; note: string }>(
    "/api/model",
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
  );
  return { ...res, config: normalizeModelSetup(res.config) };
};

export const selectModel = async (
  role: "main" | "subagent" | "compress",
  providerId: string,
  model: string,
) => {
  const res = await json<{ status: string; config: unknown; note: string }>(
    "/api/model/select",
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, provider_id: providerId, model }),
    },
  );
  return { ...res, config: normalizeModelSetup(res.config) };
};

export const fetchWorkspaces = () =>
  json<{
    configured: boolean;
    items: WorkspaceItem[];
    active: (SessionWorkspaceRef & { configured?: boolean }) | null;
  }>("/api/workspaces");
export const createWorkspace = (path: string) =>
  json<{
    status: string;
    configured: boolean;
    active: SessionWorkspaceRef;
    items: WorkspaceItem[];
  }>("/api/workspaces", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path }),
  });
export const rememberWorkspace = (path: string) =>
  json<{ status: string; items: WorkspaceItem[]; active: SessionWorkspaceRef | null }>(
    "/api/workspaces/remember",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    },
  );
export const forgetWorkspace = (path: string) =>
  json<{
    status: string;
    configured: boolean;
    active: (SessionWorkspaceRef & { configured?: boolean }) | null;
    items: WorkspaceItem[];
  }>(`/api/workspaces?path=${encodeURIComponent(path)}`, { method: "DELETE" });
export const setWorkspace = (path: string, create = false) =>
  json<{
    status: string;
    configured: boolean;
    active: SessionWorkspaceRef;
    items: WorkspaceItem[];
  }>("/api/workspaces/active", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, create }),
  });

export async function browseWorkspace(): Promise<{ cancelled: boolean; path: string | null }> {
  // Inside the Electron desktop app, use the native picker parented to the
  // main window (IPC) — the backend's detached PowerShell dialog has no
  // window owner there and can end up appearing behind the app.
  if (typeof window !== "undefined" && window.sidekickDesktop?.isDesktop) {
    const pick = window.sidekickDesktop.workspace?.pickFolder;
    if (pick) return pick({ title: "选择工作区文件夹" });
  }
  return json<{ cancelled: boolean; path: string | null }>("/api/workspaces/browse", {
    method: "POST",
  });
}

export const deleteSession = (id: string) =>
  json<{ status: string }>(`/api/sessions/${id}`, { method: "DELETE" });

export const saveSession = (id: string) =>
  json<{ status: string; path?: string }>(`/api/sessions/${id}/save`, {
    method: "POST",
  });
