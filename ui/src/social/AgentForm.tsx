import { useEffect, useRef, useState, type ReactNode } from "react";
import type { MsgKey } from "../i18n";
import { fetchSkills, importSkillFile, streamChat, type SkillItem } from "../api";
import { MarkdownView } from "../components/MarkdownView";
import {
  IconBook, IconBraces, IconPencil, IconUser, IconWand,
} from "../components/icons";
import { AgentAvatar, readImageAsDataUrl } from "./avatars";
import { AgentLibraryPanel } from "./AgentLibraryPanel";
import { agentDossierPath, removeAgentDoc, upsertAgentDoc, type AgentDoc, type AgentFolder } from "./agentLibrary";
import type { SocialAgent } from "./types";
import type { Props } from "./shellTypes";

type AgentDraft = {
  id?: string;
  name: string;
  title: string;
  blurb: string;
  duty: string;
  persona: string;
  remark: string;
  location: string;
  folderId: string;
  avatar: string;
  boundSkills: string[];
  libraryDocs?: AgentDoc[];
};

const NAME_MAX = 20;
const TITLE_MAX = 20;
const REMARK_MAX = 100;
const DUTY_MAX = 500;
const BLURB_MAX = 200;

export function FolderPick({
  value,
  folders,
  noneLabel,
  onChange,
}: {
  value: string;
  folders: { id: string; name: string }[];
  noneLabel: string;
  onChange: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const current = folders.find((folder) => folder.id === value);

  useEffect(() => {
    if (!open) return;
    const onDoc = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  return (
    <div className={"social-folder-pick" + (open ? " open" : "")} ref={rootRef}>
      <button
        type="button"
        className="social-folder-pick-btn"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
      >
        <span>{current?.name || noneLabel}</span>
        <em aria-hidden="true">{open ? "▴" : "▾"}</em>
      </button>
      {open ? (
        <div className="social-folder-pick-menu" role="listbox">
          <button
            type="button"
            className={!value ? "on" : ""}
            onClick={() => {
              onChange("");
              setOpen(false);
            }}
          >
            {noneLabel}
          </button>
          {folders.map((folder) => (
            <button
              key={folder.id}
              type="button"
              className={value === folder.id ? "on" : ""}
              onClick={() => {
                onChange(folder.id);
                setOpen(false);
              }}
            >
              {folder.name}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function SkillBindPanel({
  t,
  selected,
  onChange,
  owner,
}: {
  t: Props["t"];
  selected: string[];
  onChange: (next: string[]) => void;
  owner?: string;
}) {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);
  const ownerLabel = (owner || "").trim() || "Sidekick";

  const reload = async () => {
    const list = await fetchSkills();
    setSkills(Array.isArray(list) ? list : []);
    return Array.isArray(list) ? list : [];
  };

  useEffect(() => {
    let cancel = false;
    setLoading(true);
    fetchSkills()
      .then((list) => {
        if (!cancel) setSkills(Array.isArray(list) ? list : []);
      })
      .catch(() => {
        if (!cancel) setNotice(t("skillsLoadFailShort"));
      })
      .finally(() => {
        if (!cancel) setLoading(false);
      });
    return () => {
      cancel = true;
    };
  }, [t]);

  const known = new Set(skills.map((skill) => skill.name));
  const missing = loading ? [] : selected.filter((name) => name && !known.has(name));
  const needle = query.trim().toLowerCase();
  const visible = skills.filter((skill) => {
    if (!needle) return true;
    return (
      skill.name.toLowerCase().includes(needle) ||
      String(skill.description || "").toLowerCase().includes(needle)
    );
  });

  const toggle = (name: string) => {
    onChange(selected.includes(name) ? selected.filter((item) => item !== name) : [...selected, name]);
  };

  const onImport = async (file: File | null) => {
    if (!file) return;
    setNotice("");
    try {
      const result = await importSkillFile(file, true);
      const list = await reload();
      const imported = (result.imported || []).map((skill) => skill.name).filter(Boolean);
      const names = imported.length ? imported : list.filter((skill) => !known.has(skill.name)).map((skill) => skill.name);
      if (names.length) onChange([...new Set([...selected, ...names])]);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : t("socialSkillsImportFail"));
    }
  };

  return (
    <div className="social-skill-bind">
      <p className="social-skill-hint">{t("socialSkillsHint", ownerLabel)}</p>
      <div className="social-skill-status">
        {selected.length ? t("socialSkillsBound", String(selected.length)) : t("socialSkillsAll", ownerLabel)}
      </div>
      <div className="social-skill-toolbar">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("socialSkillsSearch")}
        />
        <button type="button" className="social-ghost-btn" onClick={() => fileRef.current?.click()}>
          {t("socialSkillsImport")}
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".zip,application/zip"
          className="social-avatar-file-input"
          tabIndex={-1}
          aria-hidden="true"
          onChange={(e) => {
            const input = e.currentTarget;
            void onImport(input.files?.[0] || null).finally(() => {
              input.value = "";
            });
          }}
        />
      </div>
      {notice ? <div className="social-skill-notice">{notice}</div> : null}
      {loading ? <div className="social-muted">{t("socialSkillsLoading")}</div> : null}
      {!loading && !skills.length ? <div className="social-muted">{t("socialSkillsNone")}</div> : null}
      <div className="social-skill-grid">
        {visible.map((skill) => {
          const on = selected.includes(skill.name);
          return (
            <button
              key={skill.name}
              type="button"
              className={"social-skill-card" + (on ? " on" : "")}
              onClick={() => toggle(skill.name)}
            >
              <span className={"social-skill-tick" + (on ? " on" : "")} aria-hidden="true">
                {on ? "✓" : ""}
              </span>
              <span className="social-skill-copy">
                <strong>{skill.name}</strong>
                <em>{skill.description || skill.tool}</em>
              </span>
            </button>
          );
        })}
      </div>
      {missing.length ? (
        <div className="social-skill-missing">
          <span>{t("socialSkillsMissing")}</span>
          {missing.map((name) => (
            <button key={name} type="button" className="social-chip" onClick={() => toggle(name)}>
              {name} ×
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function AgentForm({
  t,
  initial,
  folders = [],
  onCancel,
  onSave,
  embedded = false,
  formId,
  hideActions = false,
  footer,
  libraryDocs,
  onSaveLibraryDoc,
  onDeleteLibraryDoc,
}: {
  t: Props["t"];
  initial: SocialAgent | null;
  folders?: { id: string; name: string }[];
  onCancel: () => void;
  onSave: (d: AgentDraft) => void;
  embedded?: boolean;
  formId?: string;
  hideActions?: boolean;
  footer?: ReactNode;
  libraryDocs?: AgentDoc[];
  onSaveLibraryDoc?: (
    draft: { id?: string; folder: AgentFolder; name: string; text: string },
  ) => void | Promise<void>;
  onDeleteLibraryDoc?: (docId: string) => void;
}) {
  const [tab, setTab] = useState<"basic" | "persona" | "library" | "skills">("basic");
  const [nameTried, setNameTried] = useState(false);
  const [name, setName] = useState(initial?.name || "");
  const [title, setTitle] = useState(initial?.title || "");
  const [blurb, setBlurb] = useState(initial?.blurb || "");
  const [duty, setDuty] = useState(initial?.duty || "");
  const [persona, setPersona] = useState(initial?.persona || "");
  const [personaPreview, setPersonaPreview] = useState(false);
  const [remark, setRemark] = useState(initial?.remark || "");
  const [location, setLocation] = useState(initial?.location || "");
  const [folderId, setFolderId] = useState(initial?.folderId || "");
  const [avatar, setAvatar] = useState(initial?.avatar || "");
  const [boundSkills, setBoundSkills] = useState<string[]>(initial?.boundSkills || []);
  const [draftDocs, setDraftDocs] = useState<AgentDoc[]>([]);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const liveLibrary = Boolean(initial?.id && onSaveLibraryDoc && onDeleteLibraryDoc);
  const docs = liveLibrary ? libraryDocs || [] : draftDocs;

  const onPickAvatar = async (file: File | null) => {
    if (!file) return;
    try {
      setAvatar(await readImageAsDataUrl(file));
    } catch {
      /* keep the previous avatar */
    }
  };

  const [polishing, setPolishing] = useState(false);
  const [personaBeforePolish, setPersonaBeforePolish] = useState<string | null>(null);
  const polishPersona = async () => {
    const seed = (persona || "").trim() || (duty || "").trim() || (blurb || "").trim() || (name || "").trim();
    if (!seed || polishing) return;
    const prevPersona = persona;
    setPersonaBeforePolish(prevPersona);
    setPolishing(true);
    setPersona("");
    let out = "";
    const cleanFinal = (raw: string) =>
      String(raw || "")
        .replace(/```[\s\S]*?```/g, (m) => m.replace(/```\w*/g, "").replace(/```/g, ""))
        .replace(/^DECISION\s*[:：].*$/gim, "")
        .replace(/^(silent|reply)\s*$/gim, "")
        .trim();
    try {
      const prompt =
        "你是人设文案助手。根据用户提供的智能体信息，写出一段更丰富、可直接作为系统人设的中文提示词。"
        + "保留原意与身份，补充说话风格、原则、边界与协作方式；不要用 markdown，不要标题，不要输出 DECISION，直接输出人设正文。\n\n"
        + `名称：${name || "未命名"}\n头衔：${title || ""}\n职责：${duty || ""}\n简介：${blurb || ""}\n原稿：\n${seed}`;
      await streamChat(
        prompt,
        "polish-" + Date.now(),
        {
          onEvent: (ev: any) => {
            const typ = String(ev?.type || "");
            if (typ === "assistant_delta") {
              const piece = String(ev?.data?.chunk ?? ev?.data?.text ?? ev?.data?.delta ?? "");
              const reset = Boolean(ev?.data?.reset);
              const discard = Boolean(ev?.data?.discard);
              if (discard) return;
              if (reset) out = "";
              if (piece) out += piece;
              setPersona(out);
            } else if (typ === "error") {
              setPersona(prevPersona);
            }
          },
          onFinal: (finalText: string) => {
            const merged = String(finalText || "").trim() || out;
            const cleaned = cleanFinal(merged);
            setPersona(cleaned || merged || prevPersona);
            out = cleaned || merged;
          },
          onError: () => {
            setPersona(prevPersona);
          },
        },
        undefined,
        "agent",
        undefined,
        undefined,
        true,
        true,
      );
      const finished = cleanFinal(out) || out.trim();
      if (finished) setPersona(finished);
    } catch {
      setPersona(prevPersona);
    } finally {
      setPolishing(false);
    }
  };
  const undoPolish = () => {
    if (personaBeforePolish === null) return;
    setPersona(personaBeforePolish);
    setPersonaBeforePolish(null);
  };

  const saveLibrary = (draft: { id?: string; folder: AgentFolder; name: string; text: string }) => {
    if (liveLibrary && onSaveLibraryDoc) {
      return onSaveLibraryDoc(draft);
    }
    setDraftDocs((prev) => upsertAgentDoc({ docs: prev, updatedAt: Date.now() }, draft).docs);
  };
  const deleteLibrary = (docId: string) => {
    if (liveLibrary && onDeleteLibraryDoc) {
      onDeleteLibraryDoc(docId);
      return;
    }
    setDraftDocs((prev) => removeAgentDoc({ docs: prev, updatedAt: Date.now() }, docId).docs);
  };

  const TABS: Array<{
    key: "basic" | "persona" | "library" | "skills";
    label: MsgKey;
    icon: ReactNode;
  }> = [
    { key: "basic", label: "socialTabBasic", icon: <IconUser size={15} /> },
    { key: "persona", label: "socialTabPersona", icon: <IconWand size={15} /> },
    { key: "library", label: "socialTabLibrary", icon: <IconBook size={15} /> },
    { key: "skills", label: "socialTabSkills", icon: <IconBraces size={15} /> },
  ];

  return (
    <form
      id={formId}
      className={"social-form social-create-form social-agent-editor" + (embedded ? " embedded" : "")}
      onSubmit={(e) => {
        e.preventDefault();
        if (!name.trim()) {
          setNameTried(true);
          setTab("basic");
          return;
        }
        onSave({
          id: initial?.id,
          name: name.trim(),
          title: title.trim(),
          blurb: blurb.trim(),
          duty: duty.trim(),
          persona: persona.trim(),
          remark: remark.trim(),
          location: location.trim(),
          folderId: folderId.trim(),
          avatar,
          boundSkills,
          libraryDocs: liveLibrary ? undefined : draftDocs,
        });
      }}
    >
      <div className="social-sheet-tabs" role="tablist">
        {TABS.map(({ key, label, icon }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={"social-sheet-tab" + (tab === key ? " on" : "")}
            onClick={() => setTab(key)}
          >
            <span className="social-sheet-tab-ico" aria-hidden>{icon}</span>
            <span>{t(label)}</span>
          </button>
        ))}
      </div>

      <div
        className={
          "social-agent-editor-body" +
          (tab === "library" ? " has-dossier" : "") +
          (tab === "persona" ? " has-persona" : "")
        }
      >
        {tab === "basic" ? (
          <>
            <div className="social-profile-section">
              <h4 className="social-profile-section-title">{t("socialSectionBasic")}</h4>
              <div className="social-profile-basic-grid">
                <div className="social-profile-avatar-col">
                  <button
                    type="button"
                    className="social-profile-avatar-btn"
                    onClick={() => fileRef.current?.click()}
                    title={t("socialChangeAvatar")}
                  >
                    <AgentAvatar
                      agent={{ name: name || "?", color: initial?.color || "#2563eb", avatar }}
                      size={96}
                      shape="rounded"
                    />
                    <span className="social-profile-avatar-badge" aria-hidden>
                      <IconPencil size={13} />
                    </span>
                  </button>
                  <div className="social-form-avatar-meta">
                    <button type="button" className="social-link-btn" onClick={() => fileRef.current?.click()}>
                      {t("socialChangeAvatar")}
                    </button>
                    {avatar ? (
                      <button type="button" className="social-ghost-btn social-tiny" onClick={() => setAvatar("")}>
                        {t("socialRemoveAvatar")}
                      </button>
                    ) : null}
                  </div>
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
                </div>
                <div className="social-create-fields social-profile-fields">
                  <label className="social-field">
                    <span className="social-field-label">
                      <span>
                        {t("socialFieldName")} <i className="social-field-required">*</i>
                      </span>
                      <em className="social-field-count">{name.length} / {NAME_MAX}</em>
                    </span>
                    <input
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      required
                      maxLength={NAME_MAX}
                      placeholder={t("socialFieldName")}
                      aria-invalid={!name.trim()}
                    />
                    {nameTried && !name.trim() ? <em className="social-field-error">{t("socialNeedName")}</em> : null}
                  </label>
                  <label className="social-field">
                    <span className="social-field-label">
                      <span>{t("socialFieldTitle")}</span>
                      <em className="social-field-count">{title.length} / {TITLE_MAX}</em>
                    </span>
                    <input
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      maxLength={TITLE_MAX}
                      placeholder={t("socialFieldTitle")}
                    />
                  </label>
                  <label className="social-field">
                    <span className="social-field-label">
                      <span>{t("socialRemarkPh")}</span>
                      <em className="social-field-count">{remark.length} / {REMARK_MAX}</em>
                    </span>
                    <input
                      value={remark}
                      onChange={(e) => setRemark(e.target.value)}
                      maxLength={REMARK_MAX}
                      placeholder={t("socialRemarkPh")}
                    />
                  </label>
                  <label className="social-field">
                    <span className="social-field-label">
                      <span>{t("socialLocationPh")}</span>
                    </span>
                    <input
                      value={location}
                      onChange={(e) => setLocation(e.target.value)}
                      placeholder={t("socialLocationPh")}
                    />
                  </label>
                  <div className="social-field social-field-span">
                    <span className="social-field-label">
                      <span>{t("socialFieldFolder")}</span>
                    </span>
                    <FolderPick
                      value={folderId}
                      folders={folders}
                      noneLabel={t("socialFolderNone")}
                      onChange={setFolderId}
                    />
                  </div>
                </div>
              </div>
            </div>
            <div className="social-profile-section">
              <h4 className="social-profile-section-title">{t("socialSectionRole")}</h4>
              <div className="social-create-fields">
                <label className="social-field social-field-span">
                  <span className="social-field-label">
                    <span>{t("socialFieldDuty")}</span>
                    <em className="social-field-count">{duty.length} / {DUTY_MAX}</em>
                  </span>
                  <textarea
                    value={duty}
                    onChange={(e) => setDuty(e.target.value)}
                    rows={4}
                    maxLength={DUTY_MAX}
                    placeholder={t("socialFieldDuty")}
                  />
                </label>
                <label className="social-field social-field-span">
                  <span className="social-field-label">
                    <span>{t("socialFieldBlurb")}</span>
                    <em className="social-field-count">{blurb.length} / {BLURB_MAX}</em>
                  </span>
                  <textarea
                    value={blurb}
                    onChange={(e) => setBlurb(e.target.value)}
                    rows={3}
                    maxLength={BLURB_MAX}
                    placeholder={t("socialFieldBlurb")}
                  />
                </label>
              </div>
            </div>
          </>
        ) : null}

        {tab === "persona" ? (
          <div className="social-field social-field-span">
            <span className="social-persona-label">
              {t("socialFieldPersona")}
              <button
                type="button"
                className="social-ghost-btn social-tiny"
                disabled={polishing}
                onClick={() => setPersonaPreview((v) => !v)}
              >
                {personaPreview ? t("socialEdit") : t("fePreview")}
              </button>
            </span>
            {personaPreview ? (
              <div className="social-persona-preview">
                {persona.trim() ? <MarkdownView content={persona} /> : null}
              </div>
            ) : (
              <div className={"social-persona-box" + (polishing ? " polishing" : "")}>
                <textarea
                  value={persona}
                  onChange={(e) => setPersona(e.target.value)}
                  rows={8}
                  placeholder={polishing ? "正在润色…" : t("socialFieldPersona")}
                  disabled={polishing}
                />
                <div className="social-persona-box-actions">
                  {personaBeforePolish !== null ? (
                    <button
                      type="button"
                      className="social-persona-polish undo"
                      title="撤回润色"
                      aria-label="撤回润色"
                      disabled={polishing}
                      onClick={undoPolish}
                    >
                      撤回
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="social-persona-polish"
                    title={t("socialPersonaPolishHint")}
                    aria-label={t("socialPersonaPolish")}
                    disabled={polishing}
                    onClick={() => void polishPersona()}
                  >
                    {polishing ? "…" : "润色"}
                  </button>
                </div>
              </div>
            )}
          </div>
        ) : null}

        {tab === "library" ? (
          <AgentLibraryPanel
            dossier={
              initial
                ? agentDossierPath(initial)
                : agentDossierPath({ id: "draft", name: name || "agent", dossier: "" })
            }
            docs={docs}
            onSave={saveLibrary}
            onDelete={deleteLibrary}
          />
        ) : null}

        {tab === "skills" ? (
          <SkillBindPanel t={t} selected={boundSkills} onChange={setBoundSkills} owner={name.trim() || undefined} />
        ) : null}
      </div>

      {footer}
      {hideActions ? null : (
        <div className="social-form-actions">
          <button type="button" className="social-ghost-btn" onClick={onCancel}>
            {t("socialCancel")}
          </button>
          <button type="submit" className="social-primary-btn">
            {t("socialSave")}
          </button>
        </div>
      )}
    </form>
  );
}
