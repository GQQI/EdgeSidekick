/** Workspace identity helpers for App tab/workspace matching. */
import type { ChatTabRef } from "./chatTabsPersist";

/** Prefer stable workspace id; fall back to path for older tabs. */
export function workspaceKey(ws: { id?: string; path?: string } | null | undefined): string {
  return ws?.id || ws?.path || "";
}

export function tabWorkspaceKey(tab: ChatTabRef): string {
  return tab.workspaceId || tab.workspace || "";
}

export function sameFolder(a?: string | null, b?: string | null): boolean {
  const na = String(a || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  const nb = String(b || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  return Boolean(na) && na === nb;
}
