/** Share / sidebar pane for social chat (announcements, members, files, browser, schedule). */
import { useState } from "react";
import {
  IconCalendar, IconChat, IconCheck, IconClock, IconFiles, IconGlobe,
  IconPaperclip, IconPin, IconPlus, IconSearch, IconSend, IconTrash,
  IconUser, IconX,
} from "../components/icons";
import { SchedulesPanel } from "../components/SchedulesPanel";
import { AnnComposer } from "./AnnComposer";
import { AgentAvatar, GroupAvatar } from "./avatars";

export type SocialSharePaneProps = {
  activeGroup: any;
  addAnnouncement: any;
  agentLive: any;
  agentLivePhaseLabel: any;
  clearThread: any;
  dropAnnouncement: any;
  groupKey: any;
  groupMembers: any;
  input: any;
  isActiveAgentPhase: any;
  removeAgentFromGroup: any;
  renderCollabTool: any;
  scheduleRefresh: any;
  setAgentPanel: any;
  setShareCollapsed: any;
  setShareTab: any;
  setView: any;
  shareCollapsed: any;
  shareTab: any;
  t: any;
  updateGroupField: any;
  view: any;
};

export function SocialSharePane(props: SocialSharePaneProps) {
  const {
    activeGroup,
    addAnnouncement,
    agentLive,
    agentLivePhaseLabel,
    clearThread,
    dropAnnouncement,
    groupKey,
    groupMembers,
    input,
    isActiveAgentPhase,
    removeAgentFromGroup,
    renderCollabTool,
    scheduleRefresh,
    setAgentPanel,
    setShareCollapsed,
    setShareTab,
    setView,
    shareCollapsed,
    shareTab,
    t,
    updateGroupField,
    view
  } = props;
  const [annOpen, setAnnOpen] = useState(false);
  const [annExpanded, setAnnExpanded] = useState(false);

  return (
    <>
      {(view.kind === "group" || view.kind === "dm") && (
        <aside className={"social-share-pane" + (shareCollapsed ? " collapsed" : "") + (shareTab === "browser" && !shareCollapsed ? " browser-wide" : "")}>
          <div className={"social-share-tabs" + (shareCollapsed ? " icon-rail" : "")}>
            {view.kind === "group" && (
              <>
                <button
                  type="button"
                  className={shareTab === "ann" ? "on" : ""}
                  title={t("socialAnnouncements")}
                  onClick={() => { setShareCollapsed(false); setShareTab("ann"); }}
                >
                  <span className="social-tab-ico" aria-hidden><IconPin size={14} /></span>
                  <span className="social-tab-label">{t("socialAnnouncements")}</span>
                </button>
                <button
                  type="button"
                  className={shareTab === "members" ? "on" : ""}
                  title={t("socialMembers")}
                  onClick={() => { setShareCollapsed(false); setShareTab("members"); }}
                >
                  <span className="social-tab-ico" aria-hidden><IconUser size={14} /></span>
                  <span className="social-tab-label">{t("socialMembers")}</span>
                </button>
              </>
            )}
            <button
              type="button"
              className={shareTab === "schedule" ? "on" : ""}
              title={t("socialTabSchedule")}
              onClick={() => { setShareCollapsed(false); setShareTab("schedule"); }}
            >
              <span className="social-tab-ico" aria-hidden><IconCalendar size={14} /></span>
              <span className="social-tab-label">{t("socialTabSchedule")}</span>
            </button>
            <button
              type="button"
              className={shareTab === "search" ? "on" : ""}
              title={t("socialTabSearch")}
              onClick={() => { setShareCollapsed(false); setShareTab("search"); }}
            >
              <span className="social-tab-ico" aria-hidden><IconSearch size={14} /></span>
              <span className="social-tab-label">{t("socialTabSearch")}</span>
            </button>
            <button
              type="button"
              className={shareTab === "files" ? "on" : ""}
              title={t("socialTabFiles")}
              onClick={() => { setShareCollapsed(false); setShareTab("files"); }}
            >
              <span className="social-tab-ico" aria-hidden><IconFiles size={14} /></span>
              <span className="social-tab-label">{t("socialTabFiles")}</span>
            </button>
            <button
              type="button"
              className={shareTab === "browser" ? "on" : ""}
              title={t("socialTabBrowser")}
              onClick={() => { setShareCollapsed(false); setShareTab("browser"); }}
            >
              <span className="social-tab-ico" aria-hidden><IconGlobe size={14} /></span>
              <span className="social-tab-label">{t("socialTabBrowser")}</span>
            </button>
          </div>
          <div
            className={
              "social-share-body" +
              (shareTab === "search" || shareTab === "files" || shareTab === "browser" ? " is-tool" : "")
            }
          >
            {shareTab === "schedule" && (
              <SchedulesPanel refreshKey={scheduleRefresh} compact />
            )}
            {view.kind === "group" && activeGroup && shareTab === "ann" && (
              <div className="social-ann-board">
                <div className="social-panel-head">
                  <span className="social-panel-title">
                    <IconPin size={16} />
                    {t("socialAnnouncements")}
                  </span>
                  {(activeGroup.announcements || []).length > 2 ? (
                    <button
                      type="button"
                      className="social-panel-link"
                      onClick={() => setAnnExpanded((v) => !v)}
                    >
                      {annExpanded ? t("socialAnnCollapse") : t("socialAnnViewAll")}
                    </button>
                  ) : null}
                </div>
                {(activeGroup.announcements || []).length === 0 ? (
                  <p className="social-ann-empty">{t("socialAnnEmpty")}</p>
                ) : (
                  (annExpanded
                    ? activeGroup.announcements || []
                    : (activeGroup.announcements || []).slice(0, 2)
                  ).map((a: any) => (
                    <article key={a.id} className="social-ann-card">
                      <div className="social-ann-card-top">
                        <span className="social-ann-kicker">{t("socialAnnKicker")}</span>
                      </div>
                      <h3 className="social-ann-title">{a.title}</h3>
                      <p className="social-ann-body">{a.body}</p>
                      <div className="social-ann-foot">
                        <span className="social-ann-meta">
                          <IconClock size={12} />
                          {(a.authorName ? a.authorName + " · " : "") +
                            new Date(a.createdAt).toLocaleString()}
                        </span>
                        <button
                          type="button"
                          className="social-ann-drop"
                          onClick={() => dropAnnouncement(activeGroup.id, a.id)}
                        >
                          <IconTrash size={13} />
                          {t("socialAnnDrop")}
                        </button>
                      </div>
                    </article>
                  ))
                )}
                {annOpen ? (
                  <AnnComposer
                    t={t}
                    onAdd={(title, body) => {
                      addAnnouncement(activeGroup.id, title, body);
                      setAnnOpen(false);
                    }}
                    onCancel={() => setAnnOpen(false)}
                  />
                ) : (
                  <button
                    type="button"
                    className="social-ann-new-btn"
                    onClick={() => setAnnOpen(true)}
                  >
                    <IconPlus size={14} />
                    {t("socialAnnNew")}
                  </button>
                )}
              </div>
            )}
            {shareTab === "files" ? (
              <div className="social-share-panel-head">
                <IconFiles size={16} />
                <span>{t("socialResources")}</span>
              </div>
            ) : null}
            {(shareTab === "search" || shareTab === "files" || shareTab === "browser") && (
              <div className={"social-share-tool" + (shareTab === "browser" ? " social-share-browser" : "")}>
                {renderCollabTool ? (
                  renderCollabTool(shareTab)
                ) : (
                  <p className="social-muted">{t("socialSharedEmpty")}</p>
                )}
              </div>
            )}
            {view.kind === "group" && activeGroup && shareTab === "members" && (
              <div className="social-member-panel">
                <div className="social-panel-head">
                  <span className="social-panel-title">
                    <IconUser size={16} />
                    {t("socialMembers")}
                    <em className="social-panel-count">{groupMembers(activeGroup).length}</em>
                  </span>
                  <button
                    type="button"
                    className="social-panel-link"
                    onClick={() => setView({ kind: "editGroup", groupId: activeGroup.id })}
                  >
                    {t("socialManageGroup")}
                  </button>
                </div>
                <div className="social-member-roster">
                  {groupMembers(activeGroup).map((a: any) => {
                    const live = agentLive[a.id];
                    return (
                      <div key={a.id} className="social-member-item">
                        <button
                          type="button"
                          className="social-member-main"
                          onClick={() => setAgentPanel({ agentId: a.id, groupId: activeGroup.id })}
                        >
                          <AgentAvatar agent={a} size={40} />
                          <span className="social-member-info">
                            <span className="social-member-line">
                              <span className="social-member-name">{a.name}</span>
                              {a.title ? <span className="social-member-role">{a.title}</span> : null}
                              {live && live.phase !== "idle" ? (
                                <span
                                  className={
                                    "social-live-chip " +
                                    (isActiveAgentPhase(live.phase) ? "active" : "")
                                  }
                                >
                                  {agentLivePhaseLabel(live.phase)}
                                </span>
                              ) : null}
                            </span>
                            {a.duty || a.blurb ? (
                              <span className="social-member-duty">{a.duty || a.blurb}</span>
                            ) : null}
                          </span>
                        </button>
                        <button
                          type="button"
                          className="social-member-remove-icon"
                          title={t("socialRemoveFromGroup")}
                          aria-label={t("socialRemoveFromGroup")}
                          onClick={() => removeAgentFromGroup(activeGroup.id, a.id)}
                        >
                          <IconX size={14} />
                        </button>
                      </div>
                    );
                  })}
                </div>
                <div className="social-collab-setting">
                  <div className="social-collab-setting-text">
                    <strong>{t("socialCollabModeTitle")}</strong>
                    <p>{t("socialCollabModeHint")}</p>
                  </div>
                  <label className="social-switch" title={t("socialToggleCollab")}>
                    <input
                      type="checkbox"
                      checked={activeGroup.collabMode !== false}
                      onChange={(e) =>
                        updateGroupField(activeGroup.id, { collabMode: e.target.checked })
                      }
                    />
                    <span className="social-switch-track" aria-hidden />
                  </label>
                </div>
                <button
                  type="button"
                  className="social-panel-danger"
                  onClick={() => clearThread(groupKey(activeGroup.id))}
                >
                  <IconTrash size={14} />
                  <span>{t("socialClearChat")}</span>
                </button>
              </div>
            )}
          </div>
        
          <button
            type="button"
            className="social-share-collapse"
            title={shareCollapsed ? t("socialExpandPanel") : t("socialCollapsePanel")}
            onClick={() => setShareCollapsed((v: any) => !v)}
          >
            {shareCollapsed ? "»" : "«"}
          </button>
        </aside>
      )}
    </>
  );
}
