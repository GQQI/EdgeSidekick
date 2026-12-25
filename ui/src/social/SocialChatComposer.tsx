/** Composer for SocialChatView (ctx row, quote, attachments, input, send). */
import {
  IconGlobe, IconPaperclip, IconSend,
} from "../components/icons";

export type SocialChatComposerProps = {
  view: any;
  activeGroup: any;
  agentById: any;
  agents: any;
  ctxByAgent: any;
  ctx: any;
  t: any;
  quote: any;
  setQuote: any;
  attachments: any;
  setAttachments: any;
  attachBusy: any;
  chatWorkspacePath: any;
  mentionOpen: any;
  mentionCandidates: any;
  insertMention: any;
  composerRef: any;
  input: any;
  onInputChange: any;
  send: any;
  threadBusy: any;
  browserCard: any;
  threadKey: any;
  shareCollapsed: any;
  shareTab: any;
  openSocialBrowserSidebar: any;
  attachInputRef: any;
  addAttachments: any;
  stop: any;
  activeAgent: any;
  linkedWorkbenchDm: any;
  startFreshDm: any;
};

export function SocialChatComposer(props: SocialChatComposerProps) {
  const {
    view,
    activeGroup,
    agentById,
    agents,
    ctxByAgent,
    ctx,
    t,
    quote,
    setQuote,
    attachments,
    setAttachments,
    attachBusy,
    chatWorkspacePath,
    mentionOpen,
    mentionCandidates,
    insertMention,
    composerRef,
    input,
    onInputChange,
    send,
    threadBusy,
    browserCard,
    threadKey,
    shareCollapsed,
    shareTab,
    openSocialBrowserSidebar,
    attachInputRef,
    addAttachments,
    stop,
    activeAgent,
    linkedWorkbenchDm,
    startFreshDm,
  } = props;

  return (
        <div className="social-composer">
          <div className="social-composer-meta">
            {view.kind === "group" && activeGroup ? (
              <div className="social-ctx-row" title={t("socialCtxPerAgentHint")}>
                {(activeGroup.memberIds || [])
                  .map((id: any) => agentById(agents, id))
                  .filter(Boolean)
                  .map((ag: any) => {
                    const u = ctxByAgent[ag!.id] || (ctx.tokens > 0 ? ctx : null);
                    if (!u) {
                      return (
                        <span key={ag!.id} className="social-ctx-chip muted">
                          {ag!.name}
                        </span>
                      );
                    }
                    const pct = u.limit > 0 ? Math.min(100, Math.round((u.tokens / u.limit) * 100)) : 0;
                    const cls = pct >= 90 ? "danger" : pct >= 70 ? "warn" : "";
                    const tok =
                      u.tokens >= 1000
                        ? (u.tokens / 1000).toFixed(u.tokens >= 10000 ? 0 : 1) + "k"
                        : String(u.tokens);
                    const lim = u.limit >= 1000 ? Math.round(u.limit / 1000) + "k" : String(u.limit);
                    return (
                      <span
                        key={ag!.id}
                        className={"social-ctx-chip " + cls}
                        title={[
                          t("socialContextUsage", String(pct), String(u.tokens), String(u.limit)),
                          t("socialContextBudgetHint"),
                          u.windowLimit ? `窗口 ${Math.round(u.windowLimit / 1000)}k` : "",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      >
                        {ag!.name} {pct}% · {tok}/{lim}
                      </span>
                    );
                  })}
              </div>
            ) : (
              (() => {
                const agentId = view.kind === "dm" ? view.agentId : "";
                const u: { tokens: number; limit: number; windowLimit?: number } =
                  (agentId && ctxByAgent[agentId]) || ctx;
                const pct = u.limit > 0 ? Math.min(100, Math.round((u.tokens / u.limit) * 100)) : 0;
                const cls = pct >= 90 ? "danger" : pct >= 70 ? "warn" : "";
                const tok =
                  u.tokens >= 1000
                    ? (u.tokens / 1000).toFixed(u.tokens >= 10000 ? 0 : 1) + "k"
                    : String(u.tokens);
                const lim = u.limit >= 1000 ? Math.round(u.limit / 1000) + "k" : String(u.limit);
                return (
                  <span
                    className={"social-ctx-chip " + cls}
                    title={[
                          t("socialContextUsage", String(pct), String(u.tokens), String(u.limit)),
                          t("socialContextBudgetHint"),
                          u.windowLimit ? `窗口 ${Math.round(u.windowLimit / 1000)}k` : "",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                  >
                    {t("socialCtxCompact", String(pct), tok, lim)}
                  </span>
                );
              })()
            )}
            {view.kind === "dm" && (
              <div className="social-composer-actions-meta">
                <button
                  type="button"
                  className="social-session-blank"
                  onClick={startFreshDm}
                  title={linkedWorkbenchDm ? t("socialWorkbenchNoBlankSession") : t("socialDmNewSessionHint")}
                >
                  {t("socialDmNewSession")}
                </button>
              </div>
            )}
          </div>

          {mentionOpen && view.kind === "group" && (
            <div className="social-mention-menu">
              {mentionCandidates.map((a: any) => (
                <button key={a.id} type="button" onClick={() => insertMention(a)}>
                  <span className="social-avatar-sm" style={{ background: a.color }}>
                    {a.name.slice(0, 1)}
                  </span>
                  {a.name}
                  <span className="social-muted">{a.title}</span>
                </button>
              ))}
            </div>
          )}
          {quote && (
            <div className="social-quote-preview">
              <div className="social-quote-preview-text">{quote}</div>
              <button type="button" className="social-attach-remove" onClick={() => setQuote(null)} title={t("socialQuoteClear")}>
                ×
              </button>
            </div>
          )}
          {attachments.length > 0 && (
            <ul className="social-attach-list">
              {attachments.map((a: any) => (
                <li key={a.id} className="social-attach-chip">
                  <span className="social-attach-name" title={a.path}>
                    {a.name}
                  </span>
                  <button
                    type="button"
                    className="social-attach-remove"
                    title={t("attachRemove")}
                    onClick={() => setAttachments((prev: any) => prev.filter((x: any) => x.id !== a.id))}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="social-composer-chips">
            <button
              type="button"
              className="social-composer-chip"
              disabled={threadBusy || attachBusy || !chatWorkspacePath}
              onClick={() => attachInputRef.current?.click()}
            >
              {attachBusy ? <span className="social-spin">…</span> : <IconPaperclip size={14} />}
              {t("socialComposerUpload")}
            </button>
          </div>
          <div className="social-composer-box">
            <input
              ref={attachInputRef}
              type="file"
              multiple
              hidden
              onChange={(e) => void addAttachments(e.target.files)}
            />
            <textarea
              ref={composerRef}
              className="social-composer-input"
              value={input}
              onChange={(e) => onInputChange(e.target.value)}
              placeholder={
                view.kind === "dm"
                  ? t("socialDmPlaceholder", activeAgent?.name || "")
                  : t("socialGroupPlaceholder")
              }
              rows={1}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send();
                }
              }}
              disabled={threadBusy && view.kind !== "group"}
            />
            <div className="social-composer-tools">
              {browserCard && browserCard.threadKey === threadKey && (shareCollapsed || shareTab !== "browser") ? (
                <button
                  type="button"
                  className="social-tool-btn social-browser-dock"
                  title={t("socialTabBrowser")}
                  aria-label={t("socialTabBrowser")}
                  onClick={() => openSocialBrowserSidebar()}
                >
                  <IconGlobe size={18} />
                </button>
              ) : null}
              {threadBusy && !(view.kind === "group" && (input.trim() || attachments.length > 0)) ? (
                <button
                  type="button"
                  className="social-stop-fab"
                  onClick={stop}
                  title={t("socialStop")}
                  aria-label={t("socialStop")}
                >
                  <span className="social-stop-fab-icon" aria-hidden />
                </button>
              ) : (
                <button
                  type="button"
                  className="social-send-fab"
                  disabled={!input.trim() && attachments.length === 0}
                  onClick={() => void send()}
                  title={t("socialSend")}
                >
                  <IconSend size={16} />
                </button>
              )}
            </div>
          </div>
        </div>

  );
}
