/** Long-lived plugin stream: plugin page ↔ session ↔ agent. */

export type PluginStreamEvent = {
  id: string;
  session_id?: string;
  plugin_id: string;
  plugin_name?: string;
  type: string;
  summary?: string;
  data?: unknown;
  at?: number;
};

export const PLUGIN_STREAM_EVENT = "sidekick-plugin-stream";
