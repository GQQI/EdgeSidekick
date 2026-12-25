/** Top bar for SocialShell — back, title, workspace chip, settings. */
import type { MsgKey } from "../i18n";
import type { SocialAgent, SocialGroup } from "./types";
import type { View } from "./shellTypes";

type TFn = (key: MsgKey, ...args: string[]) => string;

export type SocialTopBarProps = {
  t: TFn;
  view: View;
  setView: (v: View) => void;
  setInput: (v: string) => void;
  activeGroup: SocialGroup | null;
  activeAgent: SocialAgent | null;
  chatWorkspacePath: string;
  boundWorkspace: boolean;
  setShareCollapsed: (v: boolean) => void;
  setShareTab: (v: any) => void;
  onOpenSettings: () => void;
};

export function SocialTopBar({
  t, view, setView, setInput, activeGroup, activeAgent,
  chatWorkspacePath, boundWorkspace, setShareCollapsed, setShareTab, onOpenSettings,
}: SocialTopBarProps) {
  return (
  <header className="social-topbar">
    <div className="social-topbar-left">
      {view.kind !== "home" ? (
        <button
          type="button"
          className="social-icon-btn"
          onClick={() => {
            if (view.kind === "dm" && view.fromGroupId) {
              setView({ kind: "group", groupId: view.fromGroupId });
            } else if (view.kind === "editAgent" || view.kind === "editGroup") {
              setView({ kind: "home" });
            } else {
              setView({ kind: "home" });
            }
            setInput("");
          }}
          aria-label="back"
        >
          ←
        </button>
      ) : (
        <span className="social-brand">{t("socialBrand")}</span>
      )}
      <div className="social-top-title">
        {view.kind === "home" && t("socialHomeTitle")}
        {view.kind === "group" && (activeGroup?.name || t("socialDefaultGroup"))}
        {view.kind === "dm" && (activeAgent ? `${activeAgent.name}` : t("socialDm"))}
        {view.kind === "editAgent" && (view.agentId ? t("socialEditAgent") : t("socialNewAgent"))}
        {view.kind === "editGroup" && (view.groupId ? t("socialEditGroup") : t("socialNewGroup"))}
      </div>
    </div>
    <div className="social-topbar-right">
      {(view.kind === "group" || view.kind === "dm") && (
        <>
          {chatWorkspacePath && (
            <button
              type="button"
              className="social-ws-chip"
              title={(boundWorkspace ? t("socialWorkspaceBound") + ": " : "") + chatWorkspacePath}
              onClick={() => { setShareCollapsed(false); setShareTab("files"); }}
            >
              {(boundWorkspace ? "P " : "") + (chatWorkspacePath.replace(/\\/g, "/").split("/").filter(Boolean).pop() || chatWorkspacePath)}
            </button>
          )}
        </>
      )}
      <button type="button" className="social-icon-btn social-settings-btn" onClick={onOpenSettings} title={t("settings")}>
        ⚙
      </button>
    </div>
  </header>
  );
}
