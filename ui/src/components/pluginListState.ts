import { useEffect, useState } from "react";
import { clampPluginPage } from "./pluginListPage";

const PAGE_KEY = "sidekick.pluginListPage";
const listeners = new Set<() => void>();

function readPage(): number {
  try {
    const value = Number(sessionStorage.getItem(PAGE_KEY));
    if (Number.isInteger(value) && value >= 1) return value;
  } catch {
    /* private mode */
  }
  return 1;
}

let page = typeof sessionStorage === "undefined" ? 1 : readPage();

export function setPluginListPage(next: number): void {
  const value = Math.max(1, Math.trunc(next));
  if (value === page) return;
  page = value;
  try {
    sessionStorage.setItem(PAGE_KEY, String(page));
  } catch {
    /* ignore quota */
  }
  listeners.forEach((notify) => notify());
}

/** Shared page so the shortcut labels and the global keys stay on the same slice. */
export function usePluginListPage(total: number): number {
  const [value, setValue] = useState(page);
  useEffect(() => {
    const notify = () => setValue(page);
    listeners.add(notify);
    return () => {
      listeners.delete(notify);
    };
  }, []);
  const clamped = clampPluginPage(value, total);
  useEffect(() => {
    if (clamped !== page) setPluginListPage(clamped);
  }, [clamped]);
  return clamped;
}
