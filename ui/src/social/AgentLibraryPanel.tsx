import { useEffect, useMemo, useRef, useState } from "react";
import { streamChat } from "../api";
import { IconFile, IconPin, IconPlus, IconSearch, IconTrash } from "../components/icons";
import { MarkdownView } from "../components/MarkdownView";
import { AGENT_FOLDERS, type AgentDoc, type AgentFolder } from "./agentLibrary";

/** How many files one page of the side list shows. */
const PAGE_SIZE = 8;

const FOLDER_LABEL: Record<AgentFolder, string> = {
  memory: "记忆",
  playbook: "做法",
  journal: "纪要",
  files: "材料",
};

const FOLDER_DIR: Record<AgentFolder, string> = {
  memory: "memory",
  playbook: "playbook",
  journal: "journal",
  files: "files",
};

const NAME_PLACEHOLDER: Record<AgentFolder, string> = {
  memory: "例如 回复偏好",
  playbook: "例如 发布流程",
  journal: "例如 登录修复复盘",
  files: "例如 接口约定",
};

const BODY_PLACEHOLDER: Record<AgentFolder, string> = {
  memory:
    "记录值得长期记住的偏好、约定或事实。\n\n" +
    "示例：\n" +
    "- 用户偏好简体中文，回答先给结论\n" +
    "- 项目统一使用 pnpm，不要用 npm\n" +
    "- 不要改动 docs/ 下的历史文档",
  playbook:
    "写清何时使用、具体步骤和完成标准。\n\n" +
    "示例：\n" +
    "# 发布前端\n\n" +
    "何时：需要上线一个前端版本。\n" +
    "1. 运行 pnpm build\n" +
    "2. 检查 dist 产物\n" +
    "3. 发布后打开首页验证",
  journal:
    "记录一次协作过程、决定或复盘。\n\n" +
    "示例：\n" +
    "2026-11-29 修复登录跳转\n" +
    "- 现象：登录后停在空白页\n" +
    "- 原因：回调地址少了 /auth\n" +
    "- 处理：修正路由，并补了一条回归测试",
  files:
    "存放参考资料、摘录、规格或原始材料。\n\n" +
    "示例：\n" +
    "# 接口约定\n" +
    "- GET /api/tasks?status=open\n" +
    "- 返回：{ items: Task[] }\n" +
    "- 鉴权：Authorization: Bearer <token>",
};

const stripMd = (value: string) => String(value || "").replace(/\.md$/i, "");

function firstLineName(text: string): string {
  return (
    text
      .trim()
      .split(/\r?\n/)
      .map((line) => line.replace(/^#+\s*/, "").replace(/^[-*+]\s+/, "").trim())
      .find(Boolean)
      ?.slice(0, 18) || ""
  );
}

/** Turn a model reply into a short file title. */
function cleanGeneratedName(raw: string): string {
  const text = String(raw || "").trim();
  let name = "";
  const jsonHit = text.match(/\{[\s\S]*\}/);
  if (jsonHit) {
    try {
      const parsed = JSON.parse(jsonHit[0]) as { name?: string; title?: string };
      name = String(parsed?.name || parsed?.title || "");
    } catch {
      name = "";
    }
  }
  if (!name) {
    name = text
      .split(/\r?\n/)
      .map((line) => line.replace(/^#+\s*/, "").trim())
      .find((line) => line && !line.startsWith("{") && !line.startsWith("```")) || "";
  }
  return name
    .replace(/^["'`「」]+|["'`「」]+$/g, "")
    .replace(/\.md$/i, "")
    .replace(/[\\/:*?"<>|\r\n]+/g, "")
    .replace(/[，。！？、；：,.!?;:]+/g, "")
    .trim()
    .slice(0, 18);
}

/** One short title from the document body. Empty when the model does not answer. */
async function suggestFileName(body: string, folder: AgentFolder, signal: AbortSignal): Promise<string> {
  const prompt =
    `根据这篇「${FOLDER_LABEL[folder]}」的正文，总结一个文件名。` +
    `只输出 JSON：{"name":"8到16个字的中文标题"}。不要标点、引号、扩展名，不要解释。\n\n` +
    `正文：\n${body.trim().slice(0, 4000)}`;
  let out = "";
  await streamChat(
    prompt,
    `dossier-name-${Date.now()}`,
    {
      onEvent: (ev) => {
        const anyEv = ev as { type?: string; data?: { chunk?: string; text?: string; delta?: string; reset?: boolean } };
        if (anyEv?.type !== "assistant_delta") return;
        const piece = String(anyEv.data?.chunk ?? anyEv.data?.text ?? anyEv.data?.delta ?? "");
        if (anyEv.data?.reset) out = "";
        if (piece) out += piece;
      },
      onFinal: (finalText) => {
        const merged = String(finalText || "").trim();
        if (merged) out = merged;
      },
      onError: () => undefined,
    },
    signal,
    "agent",
    undefined,
    undefined,
    true,
    true,
    true,
    true,
  );
  return cleanGeneratedName(out);
}

export function AgentLibraryPanel({
  dossier,
  docs,
  onSave,
  onDelete,
}: {
  dossier: string;
  docs: AgentDoc[];
  onSave: (draft: { id?: string; folder: AgentFolder; name: string; text: string }) => void | Promise<void>;
  onDelete: (id: string) => void;
}) {
  const [filter, setFilter] = useState<AgentFolder>("files");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [mode, setMode] = useState<"edit" | "preview">("edit");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [naming, setNaming] = useState(false);
  const [notice, setNotice] = useState("");
  const bodyRef = useRef<HTMLTextAreaElement | null>(null);
  const noticeTimer = useRef<number | null>(null);
  const nameAbort = useRef<AbortController | null>(null);

  const selected = editing ? docs.find((doc) => doc.id === editing) || null : null;
  const counts = useMemo(() => {
    const next = {} as Record<AgentFolder, number>;
    for (const key of AGENT_FOLDERS) next[key] = 0;
    for (const doc of docs) next[doc.folder] = (next[doc.folder] || 0) + 1;
    return next;
  }, [docs]);
  const folderDocs = useMemo(
    () => docs.filter((doc) => doc.folder === filter),
    [docs, filter],
  );
  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    const rows = q
      ? folderDocs.filter(
          (doc) =>
            doc.name.toLowerCase().includes(q) || doc.text.toLowerCase().includes(q),
        )
      : folderDocs;
    return [...rows].sort(
      (a, b) =>
        Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)) ||
        Number(b.at || 0) - Number(a.at || 0),
    );
  }, [folderDocs, query]);

  const pageCount = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const pageItems = items.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);
  /** A document keeps the folder it was opened from; a new one belongs to the active tab. */
  const targetFolder: AgentFolder = selected ? selected.folder : filter;
  const isDirty = selected
    ? name !== stripMd(selected.name) || text !== selected.text
    : Boolean(name.trim() || text.trim());
  const canSave = Boolean(text.trim());
  const lineCount = text ? text.split(/\r?\n/).length : 0;

  useEffect(() => {
    setPage(0);
  }, [filter, query]);

  useEffect(() => {
    setPage((current) => Math.min(current, Math.max(0, pageCount - 1)));
  }, [pageCount]);

  useEffect(() => () => nameAbort.current?.abort(), []);

  const flash = (message: string) => {
    setNotice(message);
    if (noticeTimer.current != null) window.clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => setNotice(""), 1800);
  };

  const resetEditor = () => {
    setEditing(null);
    setName("");
    setText("");
    setMode("edit");
    setConfirmDelete(false);
  };

  const open = (doc: AgentDoc) => {
    setEditing(doc.id);
    setFilter(doc.folder);
    setName(stripMd(doc.name));
    setText(doc.text);
    setMode("edit");
    setConfirmDelete(false);
  };

  const startNew = () => {
    resetEditor();
    window.requestAnimationFrame(() => bodyRef.current?.focus());
  };

  const cancel = () => {
    if (editing && selected) {
      setName(stripMd(selected.name));
      setText(selected.text);
      setMode("edit");
      setConfirmDelete(false);
      return;
    }
    resetEditor();
  };

  const pickFolder = (key: AgentFolder) => {
    // Switching the tab also switches where a new document will be saved.
    setFilter(key);
    if (!editing) setConfirmDelete(false);
  };

  const uniqueName = (base: string, folder: AgentFolder, selfId: string | null) => {
    const stem = base.trim() || FOLDER_DIR[folder];
    const taken = new Set(
      docs
        .filter((doc) => doc.folder === folder && doc.id !== selfId)
        .map((doc) => stripMd(doc.name)),
    );
    if (!taken.has(stem)) return stem;
    for (let i = 2; i < 50; i += 1) {
      const next = `${stem.slice(0, 14)}-${i}`;
      if (!taken.has(next)) return next;
    }
    return stem;
  };

  const save = async () => {
    if (!canSave || naming) return;
    const folder = targetFolder;
    const editingId = editing;
    let saveName = name.trim();
    let generated = false;
    if (!saveName) {
      nameAbort.current?.abort();
      const ac = new AbortController();
      nameAbort.current = ac;
      setNaming(true);
      flash("正在根据正文生成文件名…");
      try {
        saveName = await suggestFileName(text, folder, ac.signal);
      } catch {
        saveName = "";
      }
      if (ac.signal.aborted) {
        setNaming(false);
        return;
      }
      generated = Boolean(saveName);
      if (!saveName) saveName = firstLineName(text) || FOLDER_DIR[folder];
      setNaming(false);
    }
    saveName = uniqueName(saveName, folder, editingId);
    try {
      await onSave({ id: editingId || undefined, folder, name: saveName, text });
    } catch (err) {
      flash(err instanceof Error ? err.message : "没有写入磁盘");
      return;
    }
    setFilter(folder);
    setPage(0);
    if (editingId) setName(saveName);
    else resetEditor();
    flash(generated ? `已生成文件名「${saveName}」` : editingId ? "已保存" : "已创建文档");
  };

  const remove = () => {
    if (!editing) return;
    if (!confirmDelete) {
      setConfirmDelete(true);
      window.setTimeout(() => setConfirmDelete(false), 2600);
      return;
    }
    onDelete(editing);
    resetEditor();
    flash("已删除文档");
  };

  return (
    <div className="social-dossier">
      <div className="social-dossier-top">
        <div className="social-dossier-top-main">
          <span className="social-dossier-kicker">用户目录 · 资料库</span>
          <span className="social-dossier-path" title={`用户数据目录/agents/${dossier}`}>
            agents/{dossier}
          </span>
        </div>
        <div className="social-dossier-top-meta">
          {notice ? <span className="social-dossier-notice">{notice}</span> : null}
          <span className="social-dossier-total">共 {docs.length} 篇</span>
        </div>
      </div>

      <div className="social-dossier-tabs" role="tablist">
        {AGENT_FOLDERS.map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={filter === key}
            title={`${FOLDER_DIR[key]}/`}
            className={"social-dossier-tab" + (filter === key ? " on" : "")}
            onClick={() => pickFolder(key)}
          >
            <span>{FOLDER_LABEL[key]}</span>
            <em>{counts[key]}</em>
          </button>
        ))}
      </div>

      <div className="social-dossier-body">
        <aside className="social-dossier-side">
          <div className="social-dossier-search">
            <IconSearch size={14} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={`搜索${FOLDER_LABEL[filter]}…`}
            />
          </div>
          <button type="button" className="social-dossier-new" onClick={startNew}>
            <IconPlus size={14} />
            新建文档
          </button>
          <div className="social-dossier-side-count">
            <span>{FOLDER_LABEL[filter]}</span>
            <em>
              {query.trim() ? `${items.length} / ${folderDocs.length}` : folderDocs.length} 篇
            </em>
          </div>
          <div className="social-dossier-list">
            {pageItems.length ? (
              pageItems.map((doc) => (
                <button
                  key={doc.id}
                  type="button"
                  className={"social-dossier-file" + (editing === doc.id ? " on" : "")}
                  title={doc.name}
                  onClick={() => open(doc)}
                >
                  <IconFile size={14} />
                  <span className="social-dossier-file-name">{stripMd(doc.name)}</span>
                  {doc.pinned ? <IconPin size={12} className="social-dossier-pin" /> : null}
                </button>
              ))
            ) : (
              <div className="social-dossier-empty">
                <IconFile size={20} />
                <span>{query.trim() ? "没有匹配的文档" : "这个分类还没有文档"}</span>
                {query.trim() ? null : (
                  <button type="button" className="social-dossier-empty-btn" onClick={startNew}>
                    新建一篇
                  </button>
                )}
              </div>
            )}
          </div>
          {pageCount > 1 ? (
            <div className="social-dossier-pager">
              <button
                type="button"
                disabled={safePage <= 0}
                onClick={() => setPage((current) => Math.max(0, current - 1))}
              >
                上一页
              </button>
              <span>
                {safePage + 1} / {pageCount}
              </span>
              <button
                type="button"
                disabled={safePage >= pageCount - 1}
                onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))}
              >
                下一页
              </button>
            </div>
          ) : null}
        </aside>

        <section className="social-dossier-editor">
          <header className="social-dossier-editor-head">
            <div className="social-dossier-editor-title">
              <span>正文</span>
            </div>
            <div className="social-dossier-editor-tools">
              <div className="social-dossier-mode" role="tablist" aria-label="编辑模式">
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === "edit"}
                  className={mode === "edit" ? "on" : ""}
                  onClick={() => setMode("edit")}
                >
                  编辑
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === "preview"}
                  className={mode === "preview" ? "on" : ""}
                  onClick={() => setMode("preview")}
                >
                  预览
                </button>
              </div>
              <button
                type="button"
                className="social-dossier-btn primary"
                disabled={!canSave || naming}
                onClick={() => void save()}
              >
                {naming ? "生成文件名…" : "保存文档"}
              </button>
            </div>
          </header>

          <div className="social-dossier-canvas">
            <div className="social-dossier-paper">
              {mode === "edit" ? (
                <textarea
                  ref={bodyRef}
                  className="social-dossier-paper-input"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => {
                    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                      e.preventDefault();
                      void save();
                    }
                    if (e.key === "Escape") {
                      e.preventDefault();
                      cancel();
                    }
                  }}
                  placeholder={BODY_PLACEHOLDER[targetFolder]}
                  spellCheck={false}
                />
              ) : (
                <div className="social-dossier-preview">
                  {text.trim() ? (
                    <MarkdownView content={text} />
                  ) : (
                    <p className="social-dossier-preview-empty">
                      还没有内容。切回「编辑」可以看到填写示例。
                    </p>
                  )}
                </div>
              )}
            </div>
          </div>
        </section>

        <aside className="social-dossier-inspector">
          <div className="social-dossier-name-field">
            <span className="social-dossier-meta-label">
              文件名
              <em className="social-dossier-name-target">{FOLDER_LABEL[targetFolder]}</em>
            </span>
            <div className="social-dossier-name">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={naming ? "正在根据正文生成…" : NAME_PLACEHOLDER[targetFolder]}
                disabled={naming}
                title={`留空时，保存后会根据正文总结生成文件名，并保存到「${FOLDER_LABEL[targetFolder]}」`}
                aria-label="文件名"
              />
              <em>.md</em>
            </div>
          </div>
          <div className="social-dossier-meta-stats">
            <span>
              <strong>{text.length}</strong> 字
            </span>
            <span>
              <strong>{lineCount}</strong> 行
            </span>
            <span className={"social-dossier-status" + (isDirty ? " dirty" : "")}>
              {isDirty ? "未保存" : editing ? "已保存" : "新文档"}
            </span>
          </div>
          <div className="social-dossier-meta-actions">
            {editing ? (
              <button
                type="button"
                className={"social-dossier-btn danger" + (confirmDelete ? " confirm" : "")}
                onClick={remove}
              >
                <IconTrash size={14} />
                {confirmDelete ? "确认删除" : "删除"}
              </button>
            ) : null}
            {editing || isDirty ? (
              <button type="button" className="social-dossier-btn ghost" onClick={cancel}>
                取消
              </button>
            ) : null}
          </div>
        </aside>
      </div>
    </div>
  );
}
