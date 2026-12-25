/** Chat / DM view for SocialShell — share pane, messages, composer, agent panel. */
import type { ReactNode } from "react";
import type { MsgKey } from "../i18n";
import { SchedulesPanel } from "../components/SchedulesPanel";
import {
  IconChat, IconCheck, IconSettings, IconTrash, IconX,
} from "../components/icons";
import { AgentAvatar, GroupAvatar } from "./avatars";
import { AnnComposer } from "./AnnComposer";
import { ConfigSheet } from "./ConfigSheet";
import { SocialSharePane } from "./SocialSharePane";
import { SocialChatMessageList } from "./SocialChatMessageList";
import { SocialChatComposer } from "./SocialChatComposer";

export type SocialChatViewProps = {
  input: any;
  setInput: any;
  activeAgent: any;
  activeGroup: any;
  addAnnouncement: any;
  addAttachments: any;
  agentActivityLabel: any;
  agentById: any;
  agentByName: any;
  agentLive: any;
  agentLivePhaseLabel: any;
  agentPanel: any;
  agentPanelTab: any;
  agents: any;
  applyQuote: any;
  attachBusy: any;
  attachInputRef: any;
  attachments: any;
  bottomRef: any;
  browserCard: any;
  chatWorkspacePath: any;
  clearSelectHighlight: any;
  clearThread: any;
  clearTick: any;
  composerRef: any;
  configSheet: any;
  copyBubbleText: any;
  ctx: any;
  ctxByAgent: any;
  deleteAgent: any;
  deleteGroup: any;
  dropAnnouncement: any;
  folders: any;
  foldersSorted: any;
  formatAssistantDisplay: any;
  formatMsgTime: any;
  formatSpeakerLabel: any;
  getGroupBoard: any;
  groupKey: any;
  groupMembers: any;
  groups: any;
  insertMention: any;
  isActiveAgentPhase: any;
  linkedWorkbenchDm: any;
  mentionCandidates: any;
  mentionOpen: any;
  messages: any;
  onChatSelect: any;
  onInputChange: any;
  onOpenBrowserUrl: any;
  onToast: any;
  openDm: any;
  openSocialBrowserSidebar: any;
  quote: any;
  quoteMenu: any;
  rateReply: any;
  removeAgentFromGroup: any;
  renderCollabTool: any;
  scheduleRefresh: any;
  send: any;
  setAgentPanel: any;
  setAgentPanelTab: any;
  setAttachments: any;
  setConfigSheet: any;
  setQuote: any;
  setQuoteMenu: any;
  setShareCollapsed: any;
  setShareTab: any;
  setView: any;
  shareCollapsed: any;
  shareTab: any;
  startFreshDm: any;
  stop: any;
  store: any;
  stripAgentTags: any;
  stripToolCallMarkup: any;
  summarizeReply: any;
  t: any;
  threadBusy: any;
  threadKey: any;
  threadScrollerRef: any;
  topBar: any;
  updateAgentField: any;
  updateGroupField: any;
  view: any;
  workspaces: any;
  onExportAgent: any;
  libraryDocs: any;
  onSaveLibraryDoc: any;
  onDeleteLibraryDoc: any;
  practiceOffers: any;
  onAcceptPractice: any;
  onDismissPractice: any;
};

export function SocialChatView(props: SocialChatViewProps) {
  const {
    input,
    setInput,
    activeAgent,
    activeGroup,
    addAnnouncement,
    addAttachments,
    agentActivityLabel,
    agentById,
    agentByName,
    agentLive,
    agentLivePhaseLabel,
    agentPanel,
    agentPanelTab,
    agents,
    applyQuote,
    attachBusy,
    attachInputRef,
    attachments,
    bottomRef,
    browserCard,
    chatWorkspacePath,
    clearSelectHighlight,
    clearThread,
    clearTick,
    composerRef,
    configSheet,
    copyBubbleText,
    ctx,
    ctxByAgent,
    deleteAgent,
    deleteGroup,
    dropAnnouncement,
    folders,
    foldersSorted,
    formatAssistantDisplay,
    formatMsgTime,
    formatSpeakerLabel,
    getGroupBoard,
    groupKey,
    groupMembers,
    groups,
    insertMention,
    isActiveAgentPhase,
    linkedWorkbenchDm,
    mentionCandidates,
    mentionOpen,
    messages,
    onChatSelect,
    onInputChange,
    onOpenBrowserUrl,
    onToast,
    openDm,
    openSocialBrowserSidebar,
    quote,
    quoteMenu,
    rateReply,
    removeAgentFromGroup,
    renderCollabTool,
    scheduleRefresh,
    send,
    setAgentPanel,
    setAgentPanelTab,
    setAttachments,
    setConfigSheet,
    setQuote,
    setQuoteMenu,
    setShareCollapsed,
    setShareTab,
    setView,
    shareCollapsed,
    shareTab,
    startFreshDm,
    stop,
    store,
    stripAgentTags,
    stripToolCallMarkup,
    summarizeReply,
    t,
    threadBusy,
    threadKey,
    threadScrollerRef,
    topBar,
    updateAgentField,
    updateGroupField,
    view,
    workspaces,
    onExportAgent,
    libraryDocs,
    onSaveLibraryDoc,
    onDeleteLibraryDoc,
    practiceOffers,
    onAcceptPractice,
    onDismissPractice,
  } = props;

  return (
  <section className="social-shell">
    {topBar}
    {configSheet && (
      <ConfigSheet
        t={t}
        target={configSheet}
        agent={configSheet.kind === "agent" ? agents.find((x: any) => x.id === configSheet.id) || null : null}
        group={configSheet.kind === "group" ? groups.find((x: any) => x.id === configSheet.id) || null : null}
        allAgents={agents}
          folders={foldersSorted}
          workspaces={workspaces}
        onClose={() => setConfigSheet(null)}
        onSaveAgent={(id, patch) => {
          updateAgentField(id, patch);
          setConfigSheet(null);
          onToast(t("socialConfigSaved"));
        }}
        onSaveGroup={(id, patch) => {
          const g = groups.find((x: any) => x.id === id);
          const nameChanged = !!(patch.name && g && patch.name !== g.name);
          updateGroupField(id, patch, { syncName: nameChanged });
          setConfigSheet(null);
          if (!nameChanged) onToast(t("socialConfigSaved"));
        }}
        onClearChat={(key) => {
          clearThread(key);
          setConfigSheet(null);
        }}
          onDeleteAgent={(id: any) => {
            deleteAgent(id);
          }}
          onDeleteGroup={(id: any) => {
            deleteGroup(id);
          }}
          onRemoveFromGroup={(groupId, agentId) => {
            removeAgentFromGroup(groupId, agentId);
          }}
          onExportAgent={onExportAgent}
          libraryDocs={configSheet.kind === "agent" ? libraryDocs(configSheet.id) : []}
          onSaveLibraryDoc={(draft: any) => onSaveLibraryDoc(configSheet.id, draft)}
          onDeleteLibraryDoc={(docId: string) => onDeleteLibraryDoc(configSheet.id, docId)}
      />
    )}
    <div className={`social-body ${view.kind === "group" || view.kind === "dm" ? "has-share" : ""}`}>
        <SocialSharePane
          activeGroup={activeGroup}
          addAnnouncement={addAnnouncement}
          agentLive={agentLive}
          agentLivePhaseLabel={agentLivePhaseLabel}
          clearThread={clearThread}
          dropAnnouncement={dropAnnouncement}
          groupKey={groupKey}
          groupMembers={groupMembers}
          input={input}
          isActiveAgentPhase={isActiveAgentPhase}
          removeAgentFromGroup={removeAgentFromGroup}
          renderCollabTool={renderCollabTool}
          scheduleRefresh={scheduleRefresh}
          setAgentPanel={setAgentPanel}
          setShareCollapsed={setShareCollapsed}
          setShareTab={setShareTab}
          setView={setView}
          shareCollapsed={shareCollapsed}
          shareTab={shareTab}
          t={t}
          updateGroupField={updateGroupField}
          view={view}
        />

      <div className="social-chat-pane">
        {view.kind === "dm" && activeAgent && (
          <div className={"social-chat-header social-dm-banner" + (linkedWorkbenchDm ? " synced" : "")}>
            <AgentAvatar
              agent={activeAgent}
              size={48}
              shape="rounded"
              className="social-avatar social-chat-avatar"
            />
            <div className="social-dm-banner-text">
              <div className="social-chat-name-row">
                <span className="social-chat-name">{activeAgent.name}</span>
                <span className="social-online">
                  <i aria-hidden />
                  {t("socialOnline")}
                </span>
              </div>
              <div className="social-chat-tagline">
                {[activeAgent.title, activeAgent.duty || activeAgent.blurb]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
            </div>
            <div className="social-chat-header-actions">
              {linkedWorkbenchDm && (
                <span className="social-wb-sync" title={t("socialWorkbenchSyncHint")}>
                  {t("socialWorkbenchSyncChip")}
                </span>
              )}
              {threadKey && (
                <button
                  type="button"
                  className="social-chat-header-btn"
                  title={t("socialClearDm")}
                  onClick={() => clearThread(threadKey)}
                >
                  <IconTrash size={14} />
                  <span>{t("socialClearChatShort")}</span>
                </button>
              )}
              <button
                type="button"
                className="social-icon-btn social-chat-gear"
                title={t("socialConfig")}
                aria-label={t("socialConfig")}
                onClick={() => setConfigSheet({ kind: "agent", id: activeAgent.id })}
              >
                <IconSettings size={16} />
              </button>
            </div>
          </div>
        )}
        {view.kind === "group" && activeGroup && (
          <div className="social-chat-header">
            <GroupAvatar
              group={activeGroup}
              members={groupMembers(activeGroup)}
              size={48}
            />
            <div className="social-dm-banner-text">
              <div className="social-chat-name-row">
                <span className="social-chat-name">{activeGroup.name}</span>
                <span className="social-group-pill">
                  {activeGroup.collabMode !== false
                    ? t("socialCollabBadge")
                    : t("socialMembersCount", String(activeGroup.memberIds.length))}
                </span>
              </div>
              <div className="social-chat-tagline">
                {activeGroup.topic ||
                  activeGroup.remark ||
                  t("socialMembersCount", String(activeGroup.memberIds.length))}
              </div>
            </div>
            <div className="social-chat-header-actions">
              {threadKey && (
                <button
                  type="button"
                  className="social-chat-header-btn"
                  title={t("socialClearChat")}
                  onClick={() => clearThread(threadKey)}
                >
                  <IconTrash size={14} />
                  <span>{t("socialClearChatShort")}</span>
                </button>
              )}
              <button
                type="button"
                className="social-icon-btn social-chat-gear"
                title={t("socialConfig")}
                aria-label={t("socialConfig")}
                onClick={() => setConfigSheet({ kind: "group", id: activeGroup.id })}
              >
                <IconSettings size={16} />
              </button>
            </div>
          </div>
        )}

        <div key={`${threadKey || "none"}:${clearTick}`} ref={threadScrollerRef} className="social-thread" onMouseUp={onChatSelect}>
          <SocialChatMessageList
            messages={messages}
            t={t}
            formatMsgTime={formatMsgTime}
            copyBubbleText={copyBubbleText}
            onToast={onToast}
            agentById={agentById}
            agentByName={agentByName}
            agents={agents}
            setAgentPanel={setAgentPanel}
            view={view}
            formatSpeakerLabel={formatSpeakerLabel}
            formatAssistantDisplay={formatAssistantDisplay}
            stripToolCallMarkup={stripToolCallMarkup}
            stripAgentTags={stripAgentTags}
            openSocialBrowserSidebar={openSocialBrowserSidebar}
            onOpenBrowserUrl={onOpenBrowserUrl}
            threadKey={threadKey}
            rateReply={rateReply}
            bottomRef={bottomRef}
            practiceOffers={practiceOffers}
            onAcceptPractice={onAcceptPractice}
            onDismissPractice={onDismissPractice}
          />
          </div>

          {quoteMenu && (
          <div
            className="social-quote-menu"
            style={{ left: quoteMenu.x, top: quoteMenu.y }}
            onMouseDown={(e) => e.preventDefault()}
          >
            <button type="button" onClick={() => applyQuote(quoteMenu.text)}>
              {t("socialQuote")}
            </button>
            <button
              type="button"
              onClick={() => {
                const selected = quoteMenu.text;
                void copyBubbleText(selected).then((ok: any) =>
                  onToast(ok ? t("socialCopied") : t("socialCopyFail")),
                );
                clearSelectHighlight();
                setQuoteMenu(null);
              }}
            >
              {t("socialCopyMsg")}
            </button>
          </div>
        )}
        <SocialChatComposer
          view={view}
          activeGroup={activeGroup}
          agentById={agentById}
          agents={agents}
          ctxByAgent={ctxByAgent}
          ctx={ctx}
          t={t}
          quote={quote}
          setQuote={setQuote}
          attachments={attachments}
          setAttachments={setAttachments}
          attachBusy={attachBusy}
          chatWorkspacePath={chatWorkspacePath}
          mentionOpen={mentionOpen}
          mentionCandidates={mentionCandidates}
          insertMention={insertMention}
          composerRef={composerRef}
          input={input}
          onInputChange={onInputChange}
          send={send}
          threadBusy={threadBusy}
          browserCard={browserCard}
          threadKey={threadKey}
          shareCollapsed={shareCollapsed}
          shareTab={shareTab}
          openSocialBrowserSidebar={openSocialBrowserSidebar}
          attachInputRef={attachInputRef}
          addAttachments={addAttachments}
          stop={stop}
          activeAgent={activeAgent}
          linkedWorkbenchDm={linkedWorkbenchDm}
          startFreshDm={startFreshDm}
        />
      </div>
    </div>


    {agentPanel && (() => {
      const panAgent = agentById(store.agents, agentPanel.agentId);
      if (!panAgent) return null;
      const panGroupId = agentPanel.groupId;
      const panBoard = panGroupId ? getGroupBoard(store, panGroupId) : null;
      const panTasks = (panBoard?.tasks || []).filter(
        (t: any) =>
          t.status === "open" ||
          t.ownerId === panAgent.id ||
          t.ownerName === panAgent.name,
      );
      const openTasks = panTasks.filter((t: any) => t.status === "open");
      const doneTasks = panTasks.filter((t: any) => t.status === "done");
      const panReplies = panGroupId
        ? (store.threads[groupKey(panGroupId)] || [])
            .filter((m: any) => m.role === "agent" && m.agentId === panAgent.id && String(m.text || "").trim())
            .slice(-6)
        : [];
      const panRoundEntries = panBoard
        ? [panBoard.workingRound, panBoard.lastRound, ...(panBoard.recentRounds || [])]
            .filter((round, index, list): round is NonNullable<typeof round> => !!round && list.findIndex((x: any) => x?.id === round.id) === index)
            .flatMap((round) => round.entries.filter((entry: any) => entry.agentId === panAgent.id))
            .slice(0, 6)
        : [];
      return (
        <div
          className="social-sheet-mask social-sheet-mask-center"
          onClick={() => setAgentPanel(null)}
        >
          <div
            className="social-sheet social-agent-panel"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="social-sheet-head">
              <div className="social-agent-panel-title">
                <AgentAvatar agent={panAgent} size={36} />
                <div>
                  <strong>{panAgent.name}</strong>
                  <div className="social-muted">{panAgent.title}</div>
                </div>
              </div>
              <button type="button" className="social-icon-btn" onClick={() => setAgentPanel(null)}>
                <IconX size={16} />
              </button>
            </div>
            <div className="social-agent-panel-tabs">
              <button
                type="button"
                className={agentPanelTab === "actions" ? "on" : ""}
                onClick={() => setAgentPanelTab("actions")}
              >
                {t("socialAgentActions")}
              </button>
              <button
                type="button"
                className={agentPanelTab === "tasks" ? "on" : ""}
                onClick={() => setAgentPanelTab("tasks")}
              >
                {t("socialAgentTasks")}
                {openTasks.length ? ` (${openTasks.length})` : ""}
              </button>
            </div>
            {agentPanelTab === "actions" ? (
              <div className="social-agent-panel-actions">
                <button
                  type="button"
                  className="social-agent-action"
                  onClick={() => {
                    const gid = agentPanel.groupId;
                    setAgentPanel(null);
                    openDm(panAgent.id, gid);
                  }}
                >
                  <IconChat size={18} />
                  <span>{t("socialDm")}</span>
                </button>
                <button
                  type="button"
                  className="social-agent-action"
                  onClick={() => setAgentPanelTab("tasks")}
                >
                  <IconCheck size={18} />
                  <span>{t("socialTaskDetails")}</span>
                </button>
                {agentPanel.groupId ? (
                  <button
                    type="button"
                    className="social-agent-action"
                    onClick={() => {
                      const gid = agentPanel.groupId!;
                      removeAgentFromGroup(gid, panAgent.id);
                      setAgentPanel(null);
                    }}
                  >
                    <span>{t("socialRemoveFromGroup")}</span>
                  </button>
                ) : null}
                <button
                  type="button"
                  className="social-agent-action danger"
                  onClick={() => deleteAgent(panAgent.id)}
                >
                  <span>{t("socialDeleteAgent")}</span>
                </button>
              </div>
            ) : (
              <div className="social-agent-panel-tasks">
                {(() => {
                  const live = agentLive[panAgent.id];
                  if (!live || (live.phase === "idle" && live.tools.length === 0 && !(live.activity || []).length)) return null;
                  return (
                    <div className="social-agent-live">
                      <div className="social-agent-task-h">
                        {agentLivePhaseLabel(live.phase)}
                        {isActiveAgentPhase(live.phase) ? " · …" : ""}
                      </div>
                      {live.summary ? (
                        <p className="social-muted social-agent-live-summary">{live.summary}</p>
                      ) : null}
                      {live.tools.length > 0 ? (
                        <ul className="social-agent-task-list">
                          {live.tools.map((tool: any) => (
                            <li key={tool.id}>
                              <span>
                                {tool.status === "running" ? "⚡ " : tool.status === "error" ? "✗ " : "✓ "}
                                {tool.name}
                              </span>
                              {tool.detail ? <em>{tool.detail}</em> : null}
                            </li>
                          ))}
                        </ul>
                      ) : isActiveAgentPhase(live.phase) ? (
                        <p className="social-muted">{isActiveAgentPhase(live.phase) ? "…" : ""}</p>
                      ) : null}
                      {(live.activity || []).length > 0 ? (
                        <>
                          <div className="social-agent-task-h">本轮协作记录</div>
                          <ul className="social-agent-task-list social-agent-activity-list">
                            {(live.activity || []).map((item: any) => (
                              <li key={item.id} className={"social-agent-activity " + item.kind}>
                                <span>{agentActivityLabel(item.kind)}</span>
                                <em>{item.detail}</em>
                              </li>
                            ))}
                          </ul>
                        </>
                      ) : null}
                    </div>
                  );
                })()}

                {!panGroupId ? (
                  <p className="social-muted">{t("socialTasksNeedGroup")}</p>
                ) : openTasks.length === 0 && doneTasks.length === 0 && panRoundEntries.length === 0 && panReplies.length === 0 ? (
                  <p className="social-muted">{t("socialTasksEmpty")}</p>
                ) : (
                  <>
                    {openTasks.length > 0 && (
                      <>
                        <div className="social-agent-task-h">{t("socialTasksOpen")}</div>
                        <ul className="social-agent-task-list">
                          {openTasks.map((task: any) => (
                            <li key={task.id}>
                              <span>{task.text}</span>
                              {task.ownerName ? <em>@{task.ownerName}</em> : null}
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                    {doneTasks.length > 0 && (
                      <>
                        <div className="social-agent-task-h">{t("socialTasksDone")}</div>
                        <ul className="social-agent-task-list done">
                          {doneTasks.slice(0, 8).map((task: any) => (
                            <li key={task.id}>
                              <span>{task.text}</span>
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                    {panRoundEntries.length > 0 && (
                      <>
                        <div className="social-agent-task-h">本轮判断与处理</div>
                        <ul className="social-agent-task-list">
                          {panRoundEntries.map((entry, index) => (
                            <li key={`${entry.at}-${index}`}>
                              <span>{entry.action === "reply" ? "已回应" : "已阅后跳过"}</span>
                              {entry.summary ? <em>{entry.summary}</em> : null}
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                    {panReplies.length > 0 && (
                      <>
                        <div className="social-agent-task-h">最近群内输出</div>
                        <ul className="social-agent-task-list">
                          {panReplies.map((reply: any) => (
                            <li key={reply.id}>
                              <span>{summarizeReply(reply.text, 160)}</span>
                              <em>{formatMsgTime(reply.at)}</em>
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      );
    })()}

  </section>
  );
}
