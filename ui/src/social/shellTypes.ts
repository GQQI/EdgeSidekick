import type { ReactNode } from "react";
import type { MsgKey } from "../i18n";

export type SocialView =
  | { kind: "home" }
  | { kind: "group"; groupId: string }
  | { kind: "dm"; agentId: string; fromGroupId?: string }
  | { kind: "editAgent"; agentId?: string }
  | { kind: "editGroup"; groupId?: string };

/** @deprecated Prefer SocialView — kept as View alias for local call sites. */
export type View = SocialView;

export type SocialShellProps = {
  t: (key: MsgKey, ...args: string[]) => string;
  sessionId: string | null;
  workspacePath: string | null;
  /** Recent workspaces for per-chat binding. */
  workspaces?: { path: string; name: string; id?: string }[];
  /** Soft-adopt a workspace for the explorer without starting a new chat. */
  onAdoptWorkspace?: (path: string) => void;
  onSessionId: (id: string | null) => void;
  onOpenSettings: () => void;
  onToast: (msg: string) => void;
  /** Embed search/files/browser inside group share pane (no left rail). */
  /** Open URL in workbench/social left-sidebar browser (BrowserPanel). */
  onOpenBrowserUrl?: (url: string) => void;
  /** Close workbench/native browser opened via onOpenBrowserUrl. */
  onCloseBrowserUrl?: () => void;
  /** Bumps when App opens the sandbox so social can switch the left share tab to browser. */
  browserOpenNonce?: number;
  renderCollabTool?: (kind: "search" | "files" | "browser") => ReactNode;
  /** Reload workbench transcript from the shared session (after social linked DM). */
  onWorkbenchReload?: () => void;
  /** Clear the shared workbench session transcript (linked DM clear). */
  onWorkbenchClear?: () => void | Promise<void>;
  /** Switch UI to workbench mode. */
  onOpenWorkbench?: () => void;
  /** Hide the native browser while a dialog (settings) is covering the page. */
  browserHeld?: boolean;
  /** When workbench continues a social chat, lock to this view. */
  forcedView?: SocialView;
  /** Hide full-page chrome when mounted inside the workbench chat pane. */
  embedded?: boolean;
};

/** Compat alias used by extracted forms. */
export type Props = SocialShellProps;

export type SocialAttachment = {
  id: string;
  name: string;
  path: string;
  kind: string;
  text: string;
  size: number;
};
