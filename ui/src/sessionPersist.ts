/** Persist which chat to reopen after refresh (scoped by workspace when possible). */

const KEY = "sidekick.activeSession";

export function loadActiveSessionId(workspace?: string | null): string | null {
  try {
    if (workspace) {
      const scoped = localStorage.getItem(`${KEY}:${workspace}`);
      if (scoped) return scoped;
    }
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

/** Drop a remembered id the current backend no longer has (404). */
export function forgetActiveSessionId(id: string, workspace?: string | null): void {
  try {
    const keys = new Set<string>([KEY]);
    if (workspace) keys.add(`${KEY}:${workspace}`);
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i);
      if (key && key.startsWith(`${KEY}`)) keys.add(key);
    }
    for (const key of keys) {
      if (localStorage.getItem(key) === id) localStorage.removeItem(key);
    }
  } catch {
    /* ignore quota / private mode */
  }
}

export function saveActiveSessionId(id: string | null, workspace?: string | null): void {
  try {
    if (!id) {
      if (workspace) localStorage.removeItem(`${KEY}:${workspace}`);
      else localStorage.removeItem(KEY);
      return;
    }
    localStorage.setItem(KEY, id);
    if (workspace) localStorage.setItem(`${KEY}:${workspace}`, id);
  } catch {
    /* ignore quota / private mode */
  }
}
