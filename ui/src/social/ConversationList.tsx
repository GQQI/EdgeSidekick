import type { MsgKey } from "../i18n";
import { InlineMarkdown } from "../components/InlineMarkdown";
import { AgentAvatar, GroupAvatar } from "./avatars";
import type { SocialAgent, SocialGroup } from "./types";

export type ConversationRow = {
  kind: "group" | "agent";
  id: string;
  pinned?: boolean;
  preview: string;
};

type Folder = { id: string; name: string };

type Props = {
  t: (key: MsgKey, ...args: string[]) => string;
  rows: ConversationRow[];
  pageRows: ConversationRow[];
  groups: SocialGroup[];
  agents: SocialAgent[];
  folders: Folder[];
  page: number;
  pageCount: number;
  onPage: (page: number) => void;
  onOpenGroup: (id: string) => void;
  onOpenAgent: (id: string) => void;
  onConfigure: (kind: "group" | "agent", id: string) => void;
};

/** Compact page numbers: first, last and a window around the current page. */
function pageNumbers(page: number, pageCount: number): Array<number | "gap"> {
  const wanted = new Set<number>();
  for (const n of [0, pageCount - 1, page - 1, page, page + 1]) {
    if (n >= 0 && n < pageCount) wanted.add(n);
  }
  const sorted = [...wanted].sort((a, b) => a - b);
  const out: Array<number | "gap"> = [];
  sorted.forEach((n, i) => {
    if (i > 0 && n - sorted[i - 1] > 1) out.push("gap");
    out.push(n);
  });
  return out;
}

export function ConversationList({
  t,
  rows,
  pageRows,
  groups,
  agents,
  folders,
  page,
  pageCount,
  onPage,
  onOpenGroup,
  onOpenAgent,
  onConfigure,
}: Props) {
  const folderName = (id?: string) =>
    id ? folders.find((f) => f.id === id)?.name || "" : "";

  return (
    <div className="social-card-list social-chat-list">
      {rows.length === 0 && <div className="social-empty-list">{t("socialListEmpty")}</div>}
      {pageRows.map((row) => {
        if (row.kind === "group") {
          const g = groups.find((x) => x.id === row.id);
          if (!g) return null;
          const members = g.memberIds
            .map((id) => agents.find((x) => x.id === id))
            .filter(Boolean) as SocialAgent[];
          const desc =
            g.topic ||
            g.remark ||
            t("socialMembersCount", String(g.memberIds.length));
          const status =
            g.collabMode !== false
              ? t("socialCollabBadge")
              : t("socialMembersCount", String(g.memberIds.length));
          return (
            <div key={"g-" + g.id} className="social-card social-card-wechat social-agent-row">
              <button type="button" className="social-card-main" onClick={() => onOpenGroup(g.id)}>
                <GroupAvatar group={g} members={members} size={46} />
                <span className="social-card-text">
                  <div className="social-card-title">
                    <span className="social-card-name">{g.name}</span>
                    {row.pinned ? (
                      <span className="social-row-pin">{t("socialPinned")}</span>
                    ) : null}
                    {g.folderId ? (
                      <span className="social-folder-badge">{folderName(g.folderId)}</span>
                    ) : null}
                  </div>
                  {desc ? <div className="social-card-duty">{desc}</div> : null}
                  {row.preview ? (
                    <div className="social-card-sub social-card-preview">
                      <InlineMarkdown text={row.preview} />
                    </div>
                  ) : null}
                </span>
              </button>
              <div className="social-row-actions">
                <span className="social-status-pill collab">
                  <i className="dot" aria-hidden />
                  {status}
                </span>
                <button
                  type="button"
                  className="social-icon-btn social-card-more"
                  title={t("socialConfig")}
                  aria-label={t("socialConfig")}
                  onClick={(e) => {
                    e.stopPropagation();
                    onConfigure("group", g.id);
                  }}
                >
                  ···
                </button>
              </div>
            </div>
          );
        }
        const a = agents.find((x) => x.id === row.id);
        if (!a) return null;
        const desc = a.duty || a.blurb || a.title;
        return (
          <div key={"a-" + a.id} className="social-card social-card-wechat social-agent-row">
            <button type="button" className="social-card-main" onClick={() => onOpenAgent(a.id)}>
              <AgentAvatar
                agent={a}
                size={46}
                shape="rounded"
                className="social-avatar social-avatar-glyph"
              />
              <span className="social-card-text">
                <div className="social-card-title">
                  <span className="social-card-name">{a.name}</span>
                  {row.pinned ? (
                    <span className="social-row-pin">{t("socialPinned")}</span>
                  ) : null}
                  {a.location ? <span className="social-row-tag">{a.location}</span> : null}
                  {a.folderId ? (
                    <span className="social-folder-badge">{folderName(a.folderId)}</span>
                  ) : null}
                </div>
                {desc ? <div className="social-card-duty">{desc}</div> : null}
                {row.preview ? (
                  <div className="social-card-sub social-card-preview">
                    <InlineMarkdown text={row.preview} />
                  </div>
                ) : null}
              </span>
            </button>
            <div className="social-row-actions">
              <span className="social-status-pill ok">
                <i className="dot" aria-hidden />
                {t("socialEnabled")}
              </span>
              <button
                type="button"
                className="social-icon-btn social-card-more"
                title={t("socialConfig")}
                aria-label={t("socialConfig")}
                onClick={(e) => {
                  e.stopPropagation();
                  onConfigure("agent", a.id);
                }}
              >
                ···
              </button>
            </div>
          </div>
        );
      })}
      {rows.length > 0 && pageCount > 1 && (
        <div className="social-list-pager">
          <button
            type="button"
            className="social-pager-btn"
            aria-label={t("socialPrevPage")}
            disabled={page <= 0}
            onClick={() => onPage(Math.max(0, page - 1))}
          >
            ‹
          </button>
          {pageNumbers(page, pageCount).map((n, idx) =>
            n === "gap" ? (
              <span key={"gap-" + idx} className="social-pager-gap">
                …
              </span>
            ) : (
              <button
                key={n}
                type="button"
                className={"social-pager-num" + (n === page ? " on" : "")}
                aria-current={n === page ? "page" : undefined}
                onClick={() => onPage(n)}
              >
                {n + 1}
              </button>
            ),
          )}
          <button
            type="button"
            className="social-pager-btn"
            aria-label={t("socialNextPage")}
            disabled={page >= pageCount - 1}
            onClick={() => onPage(Math.min(pageCount - 1, page + 1))}
          >
            ›
          </button>
        </div>
      )}
    </div>
  );
}
