import { useEffect, useState } from "react";
import { setPluginEnabled, type InstalledPlugin } from "../api";
import type { MsgKey } from "../i18n";
import { hotkeyLabel, pluginPageCount, pageSlice } from "./pluginListPage";
import { setPluginListPage, usePluginListPage } from "./pluginListState";
import { nextDisplayMode } from "./pluginFloat";
import {
  DISPLAY_MODE_KEY,
  notifyPluginsChanged,
  PLUGIN_DISPLAY_CHANGED,
  pluginDisplayMode,
  setPluginDisplayMode,
  useInstalledPlugins,
  usePluginModeMenu,
} from "./PluginSurfaces";

/** Sidebar list: name, purpose, version, a switch, and a way to open the page. */
export function PluginRail({
  t,
  onOpenPage,
}: {
  t: (key: MsgKey, ...args: string[]) => string;
  onOpenPage?: (id: string) => void;
}) {
  const plugins = useInstalledPlugins();
  const page = usePluginListPage(plugins.length);
  const visible = pageSlice(plugins, page);
  const pages = pluginPageCount(plugins.length);
  const [pending, setPending] = useState<string | null>(null);
  const [, setModeTick] = useState(0);
  const { openMenu, menu } = usePluginModeMenu();
  useEffect(() => {
    const onMode = () => setModeTick((n) => n + 1);
    window.addEventListener(PLUGIN_DISPLAY_CHANGED, onMode);
    return () => window.removeEventListener(PLUGIN_DISPLAY_CHANGED, onMode);
  }, []);

  const toggle = (plugin: InstalledPlugin) => {
    setPending(plugin.id);
    void setPluginEnabled(plugin.id, !plugin.enabled)
      .then(() => notifyPluginsChanged())
      .catch(() => {
        /* Keep the previous switch. The list refreshes only after a successful change. */
      })
      .finally(() => setPending(null));
  };

  const open = (plugin: InstalledPlugin) => {
    if (!plugin.enabled || !plugin.ui) return;
    // The overlay routes by the plugin's display mode (page / dock / float).
    window.dispatchEvent(new CustomEvent("sidekick-open-plugin", { detail: { id: plugin.id } }));
  };

  return (
    <section className="side-panel plugin-rail" aria-label={t("navPlugins")}>
      <div className="side-panel-head">
        <span>{t("navPlugins")}</span>
        {plugins.some((plugin) => plugin.enabled && plugin.ui) ? (
          <button
            type="button"
            className="ghost plugin-rail-closeall"
            onClick={() => window.dispatchEvent(new CustomEvent("sidekick-close-all-plugins"))}
          >
            {t("pluginCloseAll")}
          </button>
        ) : null}
      </div>
      {plugins.length === 0 ? (
        <p className="plugin-rail-empty">
          <strong>{t("pluginRailEmpty")}</strong>
          {t("pluginRailHint")}
        </p>
      ) : (
        <ul className="plugin-rail-list">
          {visible.map((plugin, index) => {
            const name = plugin.ui?.label || plugin.name;
            const canOpen = Boolean(plugin.enabled && plugin.ui);
            const mode = pluginDisplayMode(plugin);
            const hotkey = hotkeyLabel(page, index);
            return (
              <li key={plugin.id} className={`plugin-rail-item${plugin.enabled ? "" : " is-off"}`}>
                <button
                  type="button"
                  className="plugin-rail-open"
                  disabled={!canOpen}
                  onClick={() => open(plugin)}
                  onContextMenu={openMenu(plugin)}
                >
                  <span className="plugin-rail-logo">
                    {plugin.icon ? <img src={plugin.icon} alt="" /> : name.slice(0, 1)}
                  </span>
                  <span className="plugin-rail-copy">
                    <strong>
                      {name}
                      <em>v{plugin.version}</em>
                      {hotkey ? <kbd className="plugin-rail-hotkey">{hotkey}</kbd> : null}
                    </strong>
                    <p>{plugin.description.trim() || t("pluginRailNoDesc")}</p>
                  </span>
                </button>
                {plugin.ui ? (
                  <button
                    type="button"
                    className="plugin-rail-mode"
                    title={t("pluginDisplayMode")}
                    onClick={() => setPluginDisplayMode(plugin.id, nextDisplayMode(mode))}
                  >
                    {t(DISPLAY_MODE_KEY[mode])}
                  </button>
                ) : null}
                <button
                  type="button"
                  className={`plugin-rail-switch${plugin.enabled ? " is-on" : ""}`}
                  role="switch"
                  aria-checked={plugin.enabled}
                  aria-label={plugin.enabled ? t("pluginRailStop") : t("pluginRailStart")}
                  title={plugin.enabled ? t("pluginRailStop") : t("pluginRailStart")}
                  disabled={pending === plugin.id}
                  onClick={() => toggle(plugin)}
                />
              </li>
            );
          })}
        </ul>
      )}
      {pages > 1 ? (
        <div className="plugin-rail-pager">
          <button type="button" disabled={page <= 1} onClick={() => setPluginListPage(page - 1)}>
            {t("pluginRailPrev")}
          </button>
          <span>{t("pluginRailPage", String(page), String(pages))}</span>
          <button type="button" disabled={page >= pages} onClick={() => setPluginListPage(page + 1)}>
            {t("pluginRailNext")}
          </button>
        </div>
      ) : null}
      {pages > 1 ? <p className="plugin-rail-hotkey-note">{t("pluginRailHotkeyMore")}</p> : null}
      {menu}
    </section>
  );
}
