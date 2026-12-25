/** Home view for SocialShell — search, folders, conversation list, create/config sheets. */
import { useMemo, useRef, type ReactNode } from "react";
import type { MsgKey } from "../i18n";
import type { SocialAgent, SocialGroup, SocialFolder } from "./types";
import type { AgentDoc, AgentFolder } from "./agentLibrary";
import { AgentForm } from "./AgentForm";
import { GroupForm } from "./GroupForm";
import { ConfigSheet } from "./ConfigSheet";
import { ConversationList, type ConversationRow } from "./ConversationList";
import type { View } from "./shellTypes";

type TFn = (key: MsgKey, ...args: string[]) => string;

export type SocialHomeViewProps = {
  topBar: ReactNode;
  t: TFn;
  homeSearch: string;
  setHomeSearch: (v: string) => void;
  createMenuOpen: boolean;
  setCreateMenuOpen: (v: boolean | ((p: boolean) => boolean)) => void;
  createWizard: "agent" | "group" | null;
  setCreateWizard: (v: "agent" | "group" | null) => void;
  homeFolderFilter: string;
  setHomeFolderFilter: (v: string) => void;
  foldersSorted: { id: string; name: string }[];
  deleteFolder: (id: string) => void;
  folderCreateOpen: boolean;
  setFolderCreateOpen: (v: boolean) => void;
  folderDraft: string;
  setFolderDraft: (v: string) => void;
  createFolder: () => void;
  conversationList: ConversationRow[];
  pagedConversationList: ConversationRow[];
  groups: SocialGroup[];
  agents: SocialAgent[];
  folders: { id: string; name: string }[];
  safeListPage: number;
  listPageCount: number;
  setListPage: (v: number | ((p: number) => number)) => void;
  setView: (v: View) => void;
  openDm: (id: string) => void;
  configSheet: { kind: "agent" | "group"; id: string } | null;
  setConfigSheet: (v: { kind: "agent" | "group"; id: string } | null) => void;
  saveAgent: (d: any) => void;
  saveGroup: (d: any) => void;
  workspaces: any;
  updateAgentField: (id: string, patch: any) => void;
  updateGroupField: (id: string, patch: any, opts?: any) => void;
  onToast: (msg: string) => void;
  clearThread: (key: any) => void;
  deleteAgent: (id: string) => void;
  deleteGroup: (id: string) => void;
  removeAgentFromGroup: (groupId: string, agentId: string) => void;
  onImportAgent: (file: File) => void;
  onExportAgent: (id: string) => void;
  libraryDocs: (id: string) => AgentDoc[];
  onSaveLibraryDoc: (agentId: string, draft: { id?: string; folder: AgentFolder; name: string; text: string }) => void;
  onDeleteLibraryDoc: (agentId: string, docId: string) => void;
};

export function SocialHomeView(props: SocialHomeViewProps) {
  const {
    topBar, t, homeSearch, setHomeSearch, createMenuOpen, setCreateMenuOpen,
    createWizard, setCreateWizard, homeFolderFilter, setHomeFolderFilter,
    foldersSorted, deleteFolder, folderCreateOpen, setFolderCreateOpen,
    folderDraft, setFolderDraft, createFolder, conversationList, pagedConversationList,
    groups, agents, folders, safeListPage, listPageCount, setListPage,
    setView, openDm, configSheet, setConfigSheet, saveAgent, saveGroup,
    workspaces, updateAgentField, updateGroupField, onToast, clearThread,
    deleteAgent, deleteGroup, removeAgentFromGroup, onImportAgent, onExportAgent,
    libraryDocs, onSaveLibraryDoc, onDeleteLibraryDoc,
  } = props;
  const importRef = useRef<HTMLInputElement>(null);

  const folderCounts = useMemo(() => {
    const per: Record<string, number> = {};
    for (const f of foldersSorted) per[f.id] = 0;
    let ungrouped = 0;
    for (const a of agents) {
      if (a.folderId && per[a.folderId] !== undefined) per[a.folderId] += 1;
      else ungrouped += 1;
    }
    for (const g of groups) {
      if (g.folderId && per[g.folderId] !== undefined) per[g.folderId] += 1;
      else ungrouped += 1;
    }
    return { all: agents.length + groups.length, ungrouped, per };
  }, [agents, groups, foldersSorted]);

  return (
    <section className="social-shell">
      {topBar}
      <div className="social-home">
        <div className="social-home-toolbar">
          <input
            className="social-home-search"
            value={homeSearch}
            onChange={(e) => setHomeSearch(e.target.value)}
            placeholder={t("socialSearchPh")}
          />
          <div className="social-create-wrap">
            <button
              type="button"
              className="social-fab-btn social-new-btn"
              aria-label={t("socialCreateMenu")}
              onClick={() => setCreateMenuOpen((v) => !v)}
            >
              <span aria-hidden>＋</span>
              {t("socialCreateMenu")}
            </button>
            <input
              ref={importRef}
              type="file"
              accept="application/json,.json"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) onImportAgent(file);
              }}
            />
            {createMenuOpen && (
              <div className="social-create-menu">
                <button
                  type="button"
                  onClick={() => {
                    setCreateMenuOpen(false);
                    setCreateWizard("agent");
                  }}
                >
                  {t("socialAddAgent")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreateMenuOpen(false);
                    importRef.current?.click();
                  }}
                >
                  {t("socialImportAgent")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreateMenuOpen(false);
                    setCreateWizard("group");
                  }}
                >
                  {t("socialCreateGroup")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreateMenuOpen(false);
                    setFolderCreateOpen(true);
                    setFolderDraft("");
                  }}
                >
                  {t("socialNewFolder")}
                </button>
              </div>
            )}
          </div>
        </div>

        <div className="social-folder-chips">
          <button
            type="button"
            className={"social-folder-chip" + (homeFolderFilter === "all" ? " on" : "")}
            onClick={() => setHomeFolderFilter("all")}
          >
            {t("socialFolderAll")}
            <span className="social-chip-count">{folderCounts.all}</span>
          </button>
          <button
            type="button"
            className={"social-folder-chip" + (homeFolderFilter === "none" ? " on" : "")}
            onClick={() => setHomeFolderFilter("none")}
          >
            {t("socialFolderNone")}
            <span className="social-chip-count">{folderCounts.ungrouped}</span>
          </button>
          {foldersSorted.map((f) => {
            const on = homeFolderFilter === "folder:" + f.id;
            return (
              <span key={f.id} className={"social-folder-chip-wrap" + (on ? " on" : "")}>
                <button
                  type="button"
                  className={"social-folder-chip" + (on ? " on" : "")}
                  onClick={() => setHomeFolderFilter("folder:" + f.id)}
                >
                  {f.name}
                  <span className="social-chip-count">{folderCounts.per[f.id] || 0}</span>
                </button>
                {on ? (
                  <button
                    type="button"
                    className="social-folder-chip-delete"
                    title={t("socialDeleteFolder")}
                    aria-label={t("socialDeleteFolder")}
                    onClick={() => deleteFolder(f.id)}
                  >
                    {t("socialDeleteFolder")}
                  </button>
                ) : null}
              </span>
            );
          })}
        </div>

        <div className="social-list-meta">
          <span className="social-muted">{t("socialListCount", String(conversationList.length))}</span>
        </div>

        <ConversationList
          t={t}
          rows={conversationList}
          pageRows={pagedConversationList}
          groups={groups}
          agents={agents}
          folders={folders}
          page={safeListPage}
          pageCount={listPageCount}
          onPage={setListPage}
          onOpenGroup={(id) => setView({ kind: "group", groupId: id })}
          onOpenAgent={(id) => openDm(id)}
          onConfigure={(kind, id) => setConfigSheet({ kind, id })}
        />
      </div>

      {createWizard && (
        <div className="social-sheet-mask social-sheet-mask-center" onClick={() => setCreateWizard(null)}>
          <div
            className={"social-sheet social-sheet-landscape" + (createWizard === "agent" ? " social-sheet-agent social-sheet-wide" : " social-sheet-group")}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            <div className="social-sheet-head">
              <button type="button" className="social-ghost-btn" onClick={() => setCreateWizard(null)}>
                {t("socialCancel")}
              </button>
              <strong>{createWizard === "agent" ? t("socialAddAgent") : t("socialCreateGroup")}</strong>
              <span />
            </div>
            {createWizard === "agent" ? (
              <AgentForm
                t={t}
                initial={null}
                folders={folders}
                embedded
                onCancel={() => setCreateWizard(null)}
                onSave={(d) => {
                  if (!d.name.trim()) return;
                  saveAgent(d);
                  setCreateWizard(null);
                }}
              />
            ) : (
              <GroupForm
                t={t}
                agents={agents}
                initial={null}
                embedded
                onCancel={() => setCreateWizard(null)}
                onSave={(d) => {
                  saveGroup(d);
                  setCreateWizard(null);
                }}
              />
            )}
          </div>
        </div>
      )}

      {folderCreateOpen && (
        <div className="social-sheet-mask social-sheet-mask-center" onClick={() => setFolderCreateOpen(false)}>
          <div
            className="social-sheet social-sheet-narrow"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            <div className="social-sheet-head">
              <button type="button" className="social-ghost-btn" onClick={() => setFolderCreateOpen(false)}>
                {t("socialCancel")}
              </button>
              <strong>{t("socialNewFolder")}</strong>
              <span />
            </div>
            <div className="social-folder-modal-body">
              <label className="social-sheet-field">
                <span>{t("socialFolderNamePh")}</span>
                <input
                  autoFocus
                  value={folderDraft}
                  onChange={(e) => setFolderDraft(e.target.value)}
                  placeholder={t("socialFolderNamePh")}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      createFolder();
                    }
                  }}
                />
              </label>
            </div>
            <div className="social-sheet-footer">
              <button type="button" className="social-primary-btn" onClick={createFolder}>
                {t("socialSave")}
              </button>
            </div>
          </div>
        </div>
      )}

      {configSheet && (
        <ConfigSheet
          t={t}
          target={configSheet}
          agent={configSheet.kind === "agent" ? agents.find((x) => x.id === configSheet.id) || null : null}
          group={configSheet.kind === "group" ? groups.find((x) => x.id === configSheet.id) || null : null}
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
            const g = groups.find((x) => x.id === id);
            const nameChanged = !!(patch.name && g && patch.name !== g.name);
            updateGroupField(id, patch, { syncName: nameChanged });
            setConfigSheet(null);
            if (!nameChanged) onToast(t("socialConfigSaved"));
          }}
          onClearChat={(key) => {
            clearThread(key);
            setConfigSheet(null);
          }}
          onDeleteAgent={(id) => {
            deleteAgent(id);
          }}
          onDeleteGroup={(id) => {
            deleteGroup(id);
          }}
          onRemoveFromGroup={(groupId, agentId) => {
            removeAgentFromGroup(groupId, agentId);
          }}
          onExportAgent={onExportAgent}
          libraryDocs={configSheet.kind === "agent" ? libraryDocs(configSheet.id) : []}
          onSaveLibraryDoc={(draft) => onSaveLibraryDoc(configSheet.id, draft)}
          onDeleteLibraryDoc={(docId) => onDeleteLibraryDoc(configSheet.id, docId)}
        />
      )}
    </section>
  );
}
