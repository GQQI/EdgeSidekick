import {
  apiFetch,
  authHeaders,
  getApiToken,
  json,
} from "./transport";
import type {
  Health,
  AppPrefs,
} from "./types";

export const pingPresence = () =>
  json<{ ok: boolean }>("/api/presence", { method: "POST" });

/** Window closed or hidden. keepalive so the request still leaves during pagehide. */
export function leavePresenceNow(): void {
  const headers = new Headers();
  const token = getApiToken();
  if (token) headers.set("X-Sidekick-Token", token);
  void apiFetch("/api/presence/leave", { method: "POST", headers, keepalive: true }, 0).catch(() => undefined);
}

export const fetchPrefs = () => json<AppPrefs>("/api/prefs");

export const savePrefs = (patch: Partial<AppPrefs>) =>
  json<AppPrefs & { status: string }>("/api/prefs", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });

/** Public health check; send token when we have one so tenant prefs match. */
export const fetchHealth = async () => {
  const headers = await authHeaders();
  const r = await apiFetch(`/api/health`, { headers });
  if (!r.ok) throw new Error(`/api/health failed: ${r.status}`);
  return r.json() as Promise<Health>;
};

/** Prefer server hostinfo probe; fall back to navigator.onLine. */
export async function fetchNetworkOnline(): Promise<boolean> {
  try {
    const h = await fetchHealth();
    if (typeof h.online === "boolean") return h.online;
  } catch {
    /* ignore */
  }
  return typeof navigator !== "undefined" ? navigator.onLine : true;
}

