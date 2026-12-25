/** Message list for SocialChatView (system / user / agent bubbles). */
import { MarkdownView } from "../components/MarkdownView";
import { ThinkingBlock } from "../components/ThinkingBlock";
import { AgentAvatar } from "./avatars";

export type SocialChatMessageListProps = {
  messages: any;
  t: any;
  formatMsgTime: any;
  copyBubbleText: any;
  onToast: any;
  agentById: any;
  agentByName: any;
  agents: any;
  setAgentPanel: any;
  view: any;
  formatSpeakerLabel: any;
  formatAssistantDisplay: any;
  stripToolCallMarkup: any;
  stripAgentTags: any;
  openSocialBrowserSidebar: any;
  onOpenBrowserUrl: any;
  threadKey: any;
  rateReply: any;
  bottomRef: any;
  practiceOffers?: Record<string, { folder: string; name: string; text: string; agentId: string }>;
  onAcceptPractice?: (messageId: string, agentId: string) => void;
  onDismissPractice?: (messageId: string) => void;
};

export function SocialChatMessageList(props: SocialChatMessageListProps) {
  const {
    messages,
    t,
    formatMsgTime,
    copyBubbleText,
    onToast,
    agentById,
    agentByName,
    agents,
    setAgentPanel,
    view,
    formatSpeakerLabel,
    formatAssistantDisplay,
    stripToolCallMarkup,
    stripAgentTags,
    openSocialBrowserSidebar,
    onOpenBrowserUrl,
    threadKey,
    rateReply,
    bottomRef,
    practiceOffers,
    onAcceptPractice,
    onDismissPractice,
  } = props;

  return (
    <>
          {messages.map((m: any) => {
            if (m.role === "system") {
              return (
                <div
                  key={m.id}
                  className={"social-msg system" + (m.readingStatus ? " social-reading-status" : "")}
                >
                  {m.readingStatus ? (
                    <span className="social-reading-status-inner">
                      <span>{m.text}</span>
                      <span className="social-reading-dots" aria-hidden>
                        <i /><i /><i />
                      </span>
                    </span>
                  ) : (
                    m.text
                  )}
                </div>
              );
            }
            if (m.role === "user") {
              return (
                <div key={m.id} className="social-msg user social-bubble-enter">
                  <div className="social-bubble-wrap">
                    <div className="social-bubble user">
                      {m.quote ? (
                        <blockquote className="social-quote-ref">{m.quote}</blockquote>
                      ) : null}
                      <div className="social-user-text">{m.text}</div>
                      {m.attachments?.length ? (
                        <ul className="social-message-attachments" aria-label="已共享文件">
                          {m.attachments.map((attachment: any) => (
                            <li key={`${attachment.path}:${attachment.name}`} title={attachment.path}>
                              <span aria-hidden>▣</span>
                              <span>{attachment.name}</span>
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </div>
                    <div className="social-bubble-meta">
                      <span className="social-bubble-time">{formatMsgTime(m.at)}</span>
                      <button
                        type="button"
                        className="social-bubble-copy"
                        title={t("socialCopyMsg")}
                        aria-label={t("socialCopyMsg")}
                        onClick={() => {
                          void copyBubbleText(
                            (m.quote ? `【引用】\n${m.quote}\n【/引用】\n\n` : "") + (m.text || ""),
                          ).then((ok: any) => onToast(ok ? t("socialCopied") : t("socialCopyFail")));
                        }}
                      >
                        复制
                      </button>
                    </div>
                  </div>
                </div>
              );
            }
            const ag = m.agentId ? agentById(agents, m.agentId) : agentByName(agents, m.agentName || "");
            return (
              <div key={m.id} className="social-msg agent social-bubble-enter">
                <button
                  type="button"
                  className="social-avatar-button"
                  onClick={() => ag && setAgentPanel({ agentId: ag.id, groupId: view.kind === "group" ? view.groupId : view.fromGroupId })}
                  title={ag?.name}
                >
                  <AgentAvatar
                    agent={{
                      name: ag?.name || m.agentName || "?",
                      color: ag?.color || "#64748b",
                      avatar: ag?.avatar,
                    }}
                    size={36}
                  />
                </button>
                <div className="social-bubble-wrap">
                  <div className="social-msg-name">
                    <span>{ag?.name || m.agentName || t("assistant")}</span>
                    <time className="social-msg-time">{formatMsgTime(m.at)}</time>
                  </div>
                  <div
                    className={
                      "social-bubble agent" +
                      (m.streaming ? " streaming" : "") +
                      (m.reading ? " reading" : "")
                    }
                  >
                    {m.reading ? (
                      <div className="social-reading" aria-live="polite">
                        <span>{t("socialReadingMsg")}</span>
                        <span className="social-reading-dots" aria-hidden>
                          <i /><i /><i />
                        </span>
                      </div>
                    ) : (
                      <>
                        {(m.reasoning || m.reasoningStreaming) && (
                          <ThinkingBlock content={m.reasoning || ""} streaming={!!m.reasoningStreaming} />
                        )}
                        <MarkdownView
                          content={
                            formatAssistantDisplay(
                              stripToolCallMarkup(stripAgentTags(m.text || "")),
                            ) ||
                            (m.streaming && !m.reasoningStreaming ? "…" : "")
                          }
                          streaming={!!m.streaming && !m.reasoningStreaming}
                          openSandboxOnClick
                          onCtrlClickUrl={(url) => {
                            openSocialBrowserSidebar();
                            onOpenBrowserUrl?.(url);
                          }}
                        />
                        {m.attachments?.length ? (
                          <ul className="social-message-attachments" aria-label="群内共享文件">
                            {m.attachments.map((attachment: any) => (
                              <li key={`${attachment.path}:${attachment.name}`} title={attachment.path}>
                                <span aria-hidden>▣</span>
                                <span>{attachment.name}</span>
                              </li>
                            ))}
                          </ul>
                        ) : null}
                        {practiceOffers?.[m.id] ? (
                          <div className="social-practice">
                            <div className="social-practice-kicker">记下这一条？</div>
                            <div className="social-practice-name">
                              {practiceOffers[m.id].folder === "playbook" ? "做法" : "记忆"}
                              {" · "}
                              {practiceOffers[m.id].name}
                            </div>
                            <p className="social-practice-text">{practiceOffers[m.id].text}</p>
                            <div className="social-practice-actions">
                              <button
                                type="button"
                                className="social-primary-btn social-tiny"
                                onClick={() => onAcceptPractice?.(m.id, practiceOffers[m.id].agentId || m.agentId)}
                              >
                                记下
                              </button>
                              <button
                                type="button"
                                className="social-ghost-btn social-tiny"
                                onClick={() => onDismissPractice?.(m.id)}
                              >
                                不用记
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </>
                    )}
                  </div>
                  {!m.reading && stripAgentTags(m.text || "").trim() ? (
                    <div className="social-rate" role="group" aria-label="给这条回复打分">
                      {[1, 2, 3, 4, 5].map((n) => (
                        <button
                          key={n}
                          type="button"
                          className={"social-rate-star" + ((m.score || 0) >= n ? " on" : "")}
                          aria-label={`${n}分`}
                          title={`${n}分`}
                          onClick={() => threadKey && rateReply(threadKey, m.id, n)}
                        >
                          ★
                        </button>
                      ))}
                    </div>
                  ) : null}
                  {!m.reading ? (
                    <div className="social-bubble-meta">
                      <span className="social-bubble-time">{formatMsgTime(m.at)}</span>
                      <button
                        type="button"
                        className="social-bubble-copy"
                        title={t("socialCopyMsg")}
                        aria-label={t("socialCopyMsg")}
                        onClick={() => {
                          const body = stripAgentTags(m.text || "").trim();
                          void copyBubbleText(body).then((ok: any) =>
                            onToast(ok ? t("socialCopied") : t("socialCopyFail")),
                          );
                        }}
                      >
                        复制
                      </button>
                    </div>
                  ) : null}
                </div>
              </div>
            );
          })}
            <div ref={bottomRef} />

    </>
  );
}
