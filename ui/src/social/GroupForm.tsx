import { useState } from "react";
import { AgentAvatar } from "./avatars";
import type { SocialAgent, SocialGroup } from "./types";
import type { Props } from "./shellTypes";

export function GroupForm({
  t,
  agents,
  initial,
  onCancel,
  onSave,
  embedded = false,
}: {
  t: Props["t"];
  agents: SocialAgent[];
  initial: SocialGroup | null;
  onCancel: () => void;
  onSave: (d: { id?: string; name: string; topic: string; memberIds: string[] }) => void;
  embedded?: boolean;
}) {
  const [name, setName] = useState(initial?.name || "");
  const [topic, setTopic] = useState(initial?.topic || "");
  const [memberIds, setMemberIds] = useState<string[]>(
    initial?.memberIds || agents.map((a) => a.id),
  );
  const allSelected = agents.length > 0 && memberIds.length === agents.length;
  const toggle = (id: string) => {
    setMemberIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };
  const toggleAll = () => {
    setMemberIds(allSelected ? [] : agents.map((a) => a.id));
  };
  return (
    <form
      className={"social-form social-create-form" + (embedded ? " embedded" : "")}
      onSubmit={(e) => {
        e.preventDefault();
        onSave({ id: initial?.id, name, topic, memberIds });
      }}
    >
      <div className="social-create-fields">
        <label className="social-field">
          <span>{t("socialFieldGroupName")}</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required placeholder={t("socialFieldGroupName")} />
        </label>
        <label className="social-field">
          <span>{t("socialFieldTopic")}</span>
          <input value={topic} onChange={(e) => setTopic(e.target.value)} placeholder={t("socialFieldTopic")} />
        </label>
      </div>
      <fieldset className="social-member-pick">
        <div className="social-member-pick-head">
          <legend>{t("socialPickMembers")}</legend>
          <div className="social-member-pick-actions">
            <span className="social-muted">{t("socialSelectedCount", String(memberIds.length))}</span>
            <button type="button" className="social-link-btn" onClick={toggleAll}>
              {allSelected ? t("socialDeselectAll") : t("socialSelectAll")}
            </button>
          </div>
        </div>
        {agents.length === 0 ? (
          <p className="social-muted">{t("socialListEmpty")}</p>
        ) : (
          <div className="social-member-card-grid">
            {agents.map((a) => {
              const on = memberIds.includes(a.id);
              return (
                <button
                  key={a.id}
                  type="button"
                  className={"social-member-card" + (on ? " selected" : "")}
                  onClick={() => toggle(a.id)}
                  aria-pressed={on}
                >
                  <AgentAvatar agent={a} size={40} />
                  <span className="social-member-card-text">
                    <span className="social-member-name">{a.name}</span>
                    <span className="social-member-title">{a.title || a.duty || a.blurb}</span>
                  </span>
                  <span className={"social-member-tick" + (on ? " on" : "")} aria-hidden>
                    {on ? "✓" : ""}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </fieldset>
      <div className="social-form-actions">
        <button type="button" className="social-ghost-btn" onClick={onCancel}>
          {t("socialCancel")}
        </button>
        <button type="submit" className="social-primary-btn">
          {t("socialSave")}
        </button>
      </div>
    </form>
  );
}
