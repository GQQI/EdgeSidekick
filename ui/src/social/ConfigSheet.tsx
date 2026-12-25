import { useRef, useState } from "react";
import { IconRobot, IconX } from "../components/icons";
import { AgentAvatar, readImageAsDataUrl } from "./avatars";
import { dmKey, groupKey } from "./store";
import { AgentForm, FolderPick } from "./AgentForm";
import type { AgentDoc, AgentFolder } from "./agentLibrary";
import { defaultGroupDuties } from "./turnLogic";
import type { SocialAgent, SocialFolder, SocialGroup } from "./types";
import type { Props } from "./shellTypes";

export function ConfigSheet({
  t,
  target,
  agent,
  group,
  allAgents,
  folders,
  workspaces,
  onClose,
  onSaveAgent,
  onSaveGroup,
  onClearChat,
  onDeleteAgent,
  onDeleteGroup,
  onRemoveFromGroup,
  onExportAgent,
  libraryDocs,
  onSaveLibraryDoc,
  onDeleteLibraryDoc,
}: {
  t: Props["t"];
  target: { kind: "agent"; id: string } | { kind: "group"; id: string };
  agent: SocialAgent | null;
  group: SocialGroup | null;
  allAgents: SocialAgent[];
  folders: SocialFolder[];
  workspaces: { path: string; name: string; id?: string }[];
  onClose: () => void;
  onSaveAgent: (id: string, patch: Partial<SocialAgent>) => void;
  onSaveGroup: (id: string, patch: Partial<SocialGroup>) => void;
  onClearChat: (key: string) => void;
  onDeleteAgent?: (id: string) => void;
  onDeleteGroup?: (id: string) => void;
  onRemoveFromGroup?: (groupId: string, agentId: string) => void;
  onExportAgent?: (id: string) => void;
  libraryDocs?: AgentDoc[];
  onSaveLibraryDoc?: (draft: { id?: string; folder: AgentFolder; name: string; text: string }) => void;
  onDeleteLibraryDoc?: (docId: string) => void;
}) {
  const isAgent = target.kind === "agent";
  const [name, setName] = useState(group?.name || "");
  const [remark, setRemark] = useState(group?.remark || "");
  const [location, setLocation] = useState(group?.location || "");
  const [folderId, setFolderId] = useState(group?.folderId || "");
  const [workspace, setWorkspace] = useState(group?.workspace || "");
  const [topic, setTopic] = useState(group?.topic || "");
  const [collabMode, setCollabMode] = useState(group?.collabMode !== false);
  const seatFallback = defaultGroupDuties(group?.memberIds || []);
  const [proposeId, setProposeId] = useState(group?.duties?.propose || seatFallback?.propose || "");
  const [buildId, setBuildId] = useState(group?.duties?.build || seatFallback?.build || "");
  const [acceptId, setAcceptId] = useState(group?.duties?.accept || seatFallback?.accept || "");
  const [avatar, setAvatar] = useState(group?.avatar || "");
  const fileRef = useRef<HTMLInputElement | null>(null);

  const onPickAvatar = async (file: File | null) => {
    if (!file) return;
    try {
      setAvatar(await readImageAsDataUrl(file));
    } catch {
      /* ignore */
    }
  };

  if (isAgent) {
    return (
      <div className="social-sheet-mask social-sheet-mask-center" onClick={onClose}>
        <div
          className="social-sheet social-sheet-profile social-sheet-landscape social-sheet-wide"
          onClick={(e) => e.stopPropagation()}
          role="dialog"
          aria-modal="true"
        >
          <div className="social-profile-head">
            <span className="social-profile-head-title">
              <IconRobot size={18} />
              {t("socialAgentConfig")}
            </span>
            <button
              type="button"
              className="social-icon-btn social-profile-close"
              onClick={onClose}
              aria-label={t("close")}
              title={t("close")}
            >
              <IconX size={16} />
            </button>
          </div>
          {agent ? (
            <AgentForm
              t={t}
              formId="social-agent-form"
              hideActions
              embedded
              initial={agent}
              folders={folders}
              libraryDocs={libraryDocs}
              onSaveLibraryDoc={onSaveLibraryDoc}
              onDeleteLibraryDoc={onDeleteLibraryDoc}
              onCancel={onClose}
              onSave={(draft) => {
                onSaveAgent(agent.id, {
                  name: draft.name || agent.name,
                  title: draft.title || agent.title,
                  remark: draft.remark,
                  location: draft.location,
                  folderId: draft.folderId,
                  workspace: "",
                  duty: draft.duty || agent.duty,
                  blurb: draft.blurb || agent.blurb,
                  persona: draft.persona || agent.persona,
                  avatar: draft.avatar,
                  boundSkills: draft.boundSkills,
                });
              }}
              footer={
                <div className="social-profile-footer">
                  <div className="social-profile-footer-left">
                    <button
                      type="button"
                      className="social-clear-btn"
                      onClick={() => onClearChat(dmKey(target.id))}
                    >
                      {t("socialClearChat")}
                    </button>
                    {onExportAgent ? (
                      <button type="button" className="social-clear-btn" onClick={() => onExportAgent(target.id)}>
                        {t("socialExportAgent")}
                      </button>
                    ) : null}
                    {onDeleteAgent ? (
                      <button type="button" className="social-danger-btn" onClick={() => onDeleteAgent(target.id)}>
                        {t("socialDeleteAgent")}
                      </button>
                    ) : null}
                  </div>
                  <div className="social-profile-footer-right">
                    <button type="button" className="social-ghost-btn" onClick={onClose}>
                      {t("socialCancel")}
                    </button>
                    <button type="submit" form="social-agent-form" className="social-primary-btn">
                      {t("socialSave")}
                    </button>
                  </div>
                </div>
              }
            />
          ) : null}
        </div>
      </div>
    );
  }

  const saveGroup = () => {
    if (!group) return;
    onSaveGroup(group.id, {
      name: name.trim() || group.name,
      topic: topic.trim(),
      remark: remark.trim(),
      location: location.trim(),
      folderId: folderId.trim(),
      workspace: workspace.trim(),
      collabMode,
      avatar,
      duties: {
        ...(proposeId ? { propose: proposeId } : {}),
        ...(buildId ? { build: buildId } : {}),
        ...(acceptId ? { accept: acceptId } : {}),
      },
    });
  };

  return (
    <div className="social-sheet-mask social-sheet-mask-center" onClick={onClose}>
      <div
        className="social-sheet social-sheet-landscape"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <div className="social-sheet-head">
          <button type="button" className="social-ghost-btn" onClick={onClose}>
            {t("socialCancel")}
          </button>
          <strong>{t("socialGroupConfig")}</strong>
          <button type="button" className="social-primary-btn social-tiny" onClick={saveGroup}>
            {t("socialSave")}
          </button>
        </div>
        <div className="social-sheet-body">
          <div className="social-sheet-avatar-block">
            <button type="button" className="social-sheet-avatar-btn" onClick={() => fileRef.current?.click()}>
              {avatar ? (
                <img src={avatar} alt="" />
              ) : (
                <span className="social-avatar-group">{(name || "?").slice(0, 1)}</span>
              )}
              <em>{t("socialChangeAvatar")}</em>
            </button>
            <input
              ref={fileRef}
              type="file"
              accept="image/*"
              className="social-avatar-file-input"
              tabIndex={-1}
              aria-hidden="true"
              onChange={(e) => {
                const input = e.currentTarget;
                void onPickAvatar(input.files?.[0] || null).finally(() => {
                  input.value = "";
                });
              }}
            />
            {avatar ? (
              <button type="button" className="social-ghost-btn social-tiny" onClick={() => setAvatar("")}>
                {t("socialRemoveAvatar")}
              </button>
            ) : null}
          </div>
          <div className="social-sheet-fields">
            <label className="social-sheet-field">
              <span>{t("socialFieldName")}</span>
              <input value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label className="social-sheet-field">
              <span>{t("socialRemarkPh")}</span>
              <input value={remark} onChange={(e) => setRemark(e.target.value)} placeholder={t("socialRemarkPh")} />
            </label>
            <label className="social-sheet-field">
              <span>{t("socialLocationPh")}</span>
              <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder={t("socialLocationPh")} />
            </label>
            <div className="social-sheet-field">
              <span>{t("socialFieldFolder")}</span>
              <FolderPick
                value={folderId}
                folders={folders}
                noneLabel={t("socialFolderNone")}
                onChange={setFolderId}
              />
            </div>
            <label className="social-sheet-field">
              <span>{t("socialFieldWorkspace")}</span>
              <select value={workspace} onChange={(e) => setWorkspace(e.target.value)}>
                <option value="">{t("socialWorkspaceUnbound")}</option>
                {workspaces.map((w) => (
                  <option key={w.path} value={w.path}>
                    {w.name || w.path}
                  </option>
                ))}
                {workspace && !workspaces.some((w) => w.path === workspace) ? (
                  <option value={workspace}>{workspace}</option>
                ) : null}
              </select>
            </label>
            <label className="social-sheet-field">
              <span>{t("socialFieldTopic")}</span>
              <input value={topic} onChange={(e) => setTopic(e.target.value)} />
            </label>
            <label className="social-check" style={{ padding: "0 16px 12px" }}>
              <input type="checkbox" checked={collabMode} onChange={(e) => setCollabMode(e.target.checked)} />
              {t("socialToggleCollab")}
            </label>
            {group ? (
              <div className="social-sheet-fields">
                {(
                  [
                    ["出主意", proposeId, setProposeId],
                    ["改文件", buildId, setBuildId],
                    ["验收", acceptId, setAcceptId],
                  ] as const
                ).map(([label, value, setValue]) => (
                  <label key={label} className="social-sheet-field">
                    <span>{label}</span>
                    <select value={value} onChange={(e) => setValue(e.target.value)}>
                      <option value="">未指定</option>
                      {group.memberIds.map((id) => {
                        const member = allAgents.find((item) => item.id === id);
                        if (!member) return null;
                        return (
                          <option key={id} value={id}>
                            {member.name}
                          </option>
                        );
                      })}
                    </select>
                  </label>
                ))}
              </div>
            ) : null}
            {group ? (
              <div className="social-sheet-members">
                <div className="social-muted">{t("socialMembers")}</div>
                {group.memberIds.map((id) => {
                  const member = allAgents.find((item) => item.id === id);
                  if (!member) return null;
                  return (
                    <div key={id} className="social-sheet-member">
                      <AgentAvatar agent={member} size={28} className="social-avatar-sm" />
                      <span className="social-sheet-member-name">{member.name}</span>
                      <span className="social-sheet-member-title">{member.title}</span>
                      <button
                        type="button"
                        className="social-ghost-btn social-tiny"
                        title={t("socialRemoveFromGroup")}
                        onClick={() => onRemoveFromGroup?.(group.id, id)}
                      >
                        {t("socialRemoveFromGroup")}
                      </button>
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>
        </div>
        <div className="social-sheet-footer">
          <button type="button" className="social-clear-btn" onClick={() => onClearChat(groupKey(target.id))}>
            {t("socialClearChat")}
          </button>
          {onDeleteGroup ? (
            <button type="button" className="social-danger-btn" onClick={() => onDeleteGroup(target.id)}>
              {t("socialDeleteGroup")}
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
