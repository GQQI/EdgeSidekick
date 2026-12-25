/** Plugin UI interactions that block a plugin tool until the page answers. */

export type PluginInteractionRequest = {
  request_id: string;
  session_id?: string;
  plugin_id: string;
  plugin_name?: string;
  slot?: string;
  tool?: string;
  kind?: string;
  prompt?: string;
  params?: unknown;
  replay?: boolean;
};

export const PLUGIN_INTERACTION_EVENT = "sidekick-plugin-interaction";
export const PLUGIN_INTERACTION_DONE_EVENT = "sidekick-plugin-interaction-done";

/** Requests seen while no plugin frame is mounted yet; flushed on hello. */
const pending = new Map<string, PluginInteractionRequest>();

export function rememberPluginInteraction(request: PluginInteractionRequest): void {
  if (!request?.request_id) return;
  pending.set(request.request_id, request);
}

export function takePluginInteractions(pluginId: string): PluginInteractionRequest[] {
  return [...pending.values()].filter((request) => request.plugin_id === pluginId);
}

export function pluginInteractionSession(requestId: string): string {
  return String(pending.get(requestId)?.session_id || "");
}

export function forgetPluginInteraction(requestId: string): void {
  if (requestId) pending.delete(requestId);
}
