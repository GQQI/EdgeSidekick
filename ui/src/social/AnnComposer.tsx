import { useState } from "react";
import { IconFile, IconFiles } from "../components/icons";
import type { Props } from "./shellTypes";

export function AnnComposer({
  t,
  onAdd,
  onCancel,
}: {
  t: Props["t"];
  onAdd: (title: string, body: string) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const canSubmit = Boolean(title.trim() && body.trim());

  return (
    <div className="social-ann-compose">
      <div className="social-ann-compose-title">{t("socialAnnAdd")}</div>
      <label className="social-ann-field">
        <IconFile size={15} />
        <input
          autoFocus
          placeholder={t("socialAnnTitlePh")}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label className="social-ann-field social-ann-field-area">
        <IconFiles size={15} />
        <textarea
          placeholder={t("socialAnnBodyPh")}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={3}
        />
      </label>
      <div className="social-ann-compose-actions">
        <button type="button" className="social-ghost-btn" onClick={onCancel}>
          {t("socialCancel")}
        </button>
        <button
          type="button"
          className="social-primary-btn"
          disabled={!canSubmit}
          onClick={() => {
            onAdd(title.trim(), body.trim());
            setTitle("");
            setBody("");
          }}
        >
          {t("socialPublishAnn")}
        </button>
      </div>
    </div>
  );
}
