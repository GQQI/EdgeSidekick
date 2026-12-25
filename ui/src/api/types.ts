import type { ModelSetup } from "../types/modelSetup";
import { normalizeModelSetup } from "../types/modelSetup";
import type { PluginActivityEvent } from "../pluginActivity";
import type { PluginStreamEvent } from "../pluginStream";

export type Health = {
  ok: boolean;
  /** Public internet reachability (hostinfo probes). */
  online?: boolean;
  demo: boolean;
  model: string;
  subagent_model?: string;
  base_url?: string;
  provider?: string;
  main_provider_id?: string;
  subagent_provider_id?: string;
  workspace: string;
  workspace_configured?: boolean;
  thinking_enabled?: boolean;
  reasoning_effort?: string;
  context_limit?: number;
  compress_trigger_ratio?: number;
  auto_approve_tools?: boolean;
  mcp_in_chat?: boolean;
  plugins_in_chat?: boolean;
  code_verify_mode?: string;
  /** Which level the effective mode comes from: workspace override or account. */
  code_verify_scope?: string;
};

export type AppPrefs = {
  auto_approve_tools: boolean;
  mcp_in_chat?: boolean;
  plugins_in_chat?: boolean;
  code_verify_mode?: string;
  code_verify_scope?: string;
  systemone_url?: string;
  systemone_model?: string;
  systemone_key?: string;
};

export type SkillItem = {
  name: string;
  tool: string;
  description: string;
  path: string;
  mode: string;
  folder?: string;
  writable?: boolean;
};

export type SkillDetail = SkillItem & {
  body: string;
  root?: string;
  files?: string[];
};

export type SkillFileContent = {
  path: string;
  content?: string;
  encoding?: string;
  binary?: boolean;
  size?: number;
};

export type SkillValidateResult = {
  ok: boolean;
  errors: string[];
  warnings: string[];
  name: string;
  description: string;
  body: string;
};


export type BookToSkillJob = {
  job_id: string;
  status: string;
  progress: number;
  message?: string;
  source_filename?: string;
  skill_name?: string | null;
  skill_path?: string | null;
  error?: string | null;
  overwrite?: boolean;
  created_at?: number;
  updated_at?: number;
  cancel_requested?: boolean;
};


/** @deprecated use ModelSetup */
export type ModelConfig = ModelSetup;

export type WorkspaceItem = {
  id: string;
  name: string;
  path: string;
  is_default?: boolean;
};

export type RuntimeEvent = {
  type: string;
  data: Record<string, unknown>;
  ts?: number;
  agent_id?: string;
  parent_id?: string;
};

