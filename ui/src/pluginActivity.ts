/** Activity events emitted by a plugin's sandboxed page into the host chat. */

export type PluginActivityEvent = {
  id: string;
  session_id?: string;
  plugin_id: string;
  plugin_name?: string;
  topic?: string;
  summary: string;
  data?: unknown;
  at: number;
};

export const PLUGIN_ACTIVITY_EVENT = "sidekick-plugin-activity";
