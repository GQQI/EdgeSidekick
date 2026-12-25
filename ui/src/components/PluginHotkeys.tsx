import { useEffect } from "react";
import { hotkeyChord, pluginAtHotkey } from "./pluginListPage";
import { useInstalledPlugins } from "./PluginSurfaces";

function typingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

function toggle(id: string, slots: readonly string[]) {
  const slot = slots.includes("overlay") ? "overlay" : slots.includes("activity") ? "activity" : "";
  if (!slot) return;
  window.dispatchEvent(new CustomEvent("sidekick-toggle-plugin", { detail: { id, slot } }));
}

/** Ctrl+1–9, Ctrl+Shift+1–9, and Ctrl+Alt+1–9 toggle plugins 1–27. The same chord closes. */
export function PluginHotkeys() {
  const plugins = useInstalledPlugins();
  useEffect(() => {
    const run = (key: string, shift: boolean, alt: boolean) => {
      const plugin = pluginAtHotkey(plugins, key, shift, alt);
      if (!plugin?.enabled || !plugin.ui) return;
      toggle(plugin.id, plugin.ui.slots);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.repeat || !event.ctrlKey || event.metaKey || (event.shiftKey && event.altKey)) return;
      if (hotkeyChord(event.key, event.shiftKey, event.altKey) === null || typingTarget(event.target)) return;
      event.preventDefault();
      run(event.key, event.shiftKey, event.altKey);
    };
    const onForward = (event: Event) => {
      const detail = (event as CustomEvent<{ key?: string; shift?: boolean; alt?: boolean }>).detail;
      if (detail?.key) run(detail.key, Boolean(detail.shift), Boolean(detail.alt));
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("sidekick-plugin-hotkey", onForward);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("sidekick-plugin-hotkey", onForward);
    };
  }, [plugins]);
  return null;
}
