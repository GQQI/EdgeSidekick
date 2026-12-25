import { useEffect, useRef, useState } from "react";
import { EditorState, Prec } from "@codemirror/state";
import {
  EditorView,
  drawSelection,
  highlightActiveLine,
  keymap,
  lineNumbers,
} from "@codemirror/view";
import {
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
} from "@codemirror/commands";
import { editorLanguage } from "./editorLanguage";

type EditorProps = {
  value: string;
  readOnly?: boolean;
  onChange: (value: string) => void;
  path?: string;
  workspace?: string;
  /** Rewrite the selected code with an instruction; resolves to replacement text. */
  onInlineEdit?: (
    selected: string,
    instruction: string,
    context: { before: string; after: string },
  ) => Promise<string | null>;
};

/** Tab indents. In a read-only editor it stays put instead of moving focus out of the page. */
const tabStaysInEditor = Prec.high(
  keymap.of([{ key: "Tab", run: (view) => view.state.readOnly }]),
);

export function FileTextEditor({
  value,
  readOnly = false,
  onChange,
  path = "",
  workspace = "",
  onInlineEdit,
}: EditorProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const onChangeRef = useRef(onChange);
  const valueRef = useRef(value);
  const syncingRef = useRef(false);
  const inlineEditRef = useRef(onInlineEdit);
  const [sel, setSel] = useState<{
    from: number;
    to: number;
    top: number;
    left: number;
  } | null>(null);
  const [instruction, setInstruction] = useState("");
  const [inlineBusy, setInlineBusy] = useState(false);
  const [pending, setPending] = useState<{
    from: number;
    to: number;
    original: string;
    replacement: string;
    top: number;
    left: number;
  } | null>(null);
  onChangeRef.current = onChange;
  valueRef.current = value;
  inlineEditRef.current = onInlineEdit;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return undefined;
    setPending(null);
    setSel(null);
    const state = EditorState.create({
      doc: valueRef.current,
      extensions: [
        lineNumbers(),
        ...editorLanguage(path),
        history(),
        drawSelection(),
        highlightActiveLine(),
        EditorView.lineWrapping,
        EditorView.contentAttributes.of({
          spellcheck: "false",
          autocapitalize: "off",
          autocomplete: "off",
        }),
        keymap.of([...defaultKeymap, ...historyKeymap, indentWithTab]),
        tabStaysInEditor,
        EditorView.editable.of(!readOnly),
        EditorState.readOnly.of(Boolean(readOnly)),
        EditorView.updateListener.of((update) => {
          if (update.docChanged && !syncingRef.current) {
            onChangeRef.current(update.state.doc.toString());
          }
          if (update.selectionSet || update.docChanged) {
            const main = update.state.selection.main;
            if (
              !update.state.readOnly &&
              inlineEditRef.current &&
              main.from !== main.to &&
              !update.docChanged
            ) {
              const coords = update.view.coordsAtPos(main.from);
              if (coords) {
                setSel({
                  from: main.from,
                  to: main.to,
                  top: coords.bottom,
                  left: coords.left,
                });
              }
            } else if (main.from === main.to) {
              setSel(null);
            }
          }
        }),
      ],
    });
    const view = new EditorView({ state, parent: host });
    viewRef.current = view;
    return () => {
      view.destroy();
      viewRef.current = null;
    };
  }, [path, workspace, readOnly]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    if (view.state.doc.toString() === value) return;
    syncingRef.current = true;
    try {
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: value },
      });
    } finally {
      syncingRef.current = false;
    }
  }, [value]);

  async function applyInlineEdit() {
    const view = viewRef.current;
    const cur = sel;
    const fn = inlineEditRef.current;
    if (!view || !cur || !fn || !instruction.trim() || inlineBusy) return;
    const from = Math.min(cur.from, cur.to);
    const to = Math.max(cur.from, cur.to);
    const selected = view.state.sliceDoc(from, to);
    if (!selected.trim()) return;
    const before = view.state.sliceDoc(Math.max(0, from - 2000), from);
    const after = view.state.sliceDoc(
      to,
      Math.min(view.state.doc.length, to + 2000),
    );
    setInlineBusy(true);
    try {
      const replacement = await fn(selected, instruction.trim(), { before, after });
      if (replacement != null) {
        setPending({
          from,
          to,
          original: selected,
          replacement,
          top: cur.top,
          left: cur.left,
        });
      }
      setInstruction("");
      setSel(null);
    } catch (err) {
      window.alert(String(err));
    } finally {
      setInlineBusy(false);
    }
  }

  function acceptInlineEdit() {
    const view = viewRef.current;
    const cur = pending;
    if (!view || !cur) return;
    if (view.state.sliceDoc(cur.from, cur.to) !== cur.original) {
      window.alert("选中内容已变化，请重新选择后再修改。");
      setPending(null);
      return;
    }
    view.dispatch({
      changes: { from: cur.from, to: cur.to, insert: cur.replacement },
      selection: { anchor: cur.from + cur.replacement.length },
    });
    setPending(null);
  }

  function rejectInlineEdit() {
    setPending(null);
  }

  return (
    <>
      <div className="file-editor file-editor-cm" ref={hostRef} />
      {sel && inlineEditRef.current ? (
        <div
          className="inline-ai-bar"
          style={{
            position: "fixed",
            top: Math.min(sel.top + 6, window.innerHeight - 56),
            left: Math.max(8, Math.min(sel.left, window.innerWidth - 380)),
            zIndex: 50,
            display: "flex",
            gap: 6,
            padding: "6px 8px",
            borderRadius: 8,
            background: "var(--panel, #1f2430)",
            border: "1px solid var(--border, #3a4152)",
            boxShadow: "0 6px 20px rgba(0,0,0,0.25)",
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setSel(null);
              setInstruction("");
            } else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              void applyInlineEdit();
            }
          }}
        >
          <input
            autoFocus
            value={instruction}
            disabled={inlineBusy}
            placeholder="描述如何修改选中代码… (Ctrl+Enter)"
            onChange={(e) => setInstruction(e.target.value)}
            style={{
              width: 230,
              padding: "4px 8px",
              borderRadius: 6,
              border: "1px solid var(--border, #3a4152)",
              background: "var(--bg, #151922)",
              color: "inherit",
              fontSize: 12,
            }}
          />
          <button
            type="button"
            disabled={inlineBusy || !instruction.trim()}
            onClick={() => void applyInlineEdit()}
            style={{
              padding: "4px 10px",
              borderRadius: 6,
              fontSize: 12,
              cursor: "pointer",
            }}
          >
            {inlineBusy ? "修改中…" : "AI 修改"}
          </button>
        </div>
      ) : null}
      {pending ? (
        <div
          className="inline-ai-preview"
          style={{
            position: "fixed",
            top: Math.min(pending.top + 6, window.innerHeight - 260),
            left: Math.max(8, Math.min(pending.left, window.innerWidth - 520)),
            zIndex: 51,
            width: 500,
            maxWidth: "calc(100vw - 16px)",
            maxHeight: 240,
            overflow: "auto",
            padding: "10px 12px",
            borderRadius: 10,
            background: "var(--panel, #1f2430)",
            border: "1px solid var(--border, #3a4152)",
            boxShadow: "0 10px 30px rgba(0,0,0,0.35)",
            fontSize: 12,
          }}
        >
          <div style={{ marginBottom: 6, fontWeight: 600 }}>
            AI 修改预览（确认后才会写入）
          </div>
          <div style={{ marginBottom: 8 }}>
            <div style={{ opacity: 0.7, marginBottom: 2 }}>原内容</div>
            <pre
              style={{
                margin: 0,
                padding: 6,
                borderRadius: 6,
                whiteSpace: "pre-wrap",
                background: "rgba(255,80,80,0.08)",
                maxHeight: 80,
                overflow: "auto",
              }}
            >
              {pending.original}
            </pre>
          </div>
          <div style={{ marginBottom: 8 }}>
            <div style={{ opacity: 0.7, marginBottom: 2 }}>修改后</div>
            <pre
              style={{
                margin: 0,
                padding: 6,
                borderRadius: 6,
                whiteSpace: "pre-wrap",
                background: "rgba(80,200,120,0.10)",
                maxHeight: 90,
                overflow: "auto",
              }}
            >
              {pending.replacement}
            </pre>
          </div>
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button
              type="button"
              onClick={rejectInlineEdit}
              style={{ padding: "4px 10px", borderRadius: 6, fontSize: 12, cursor: "pointer" }}
            >
              取消
            </button>
            <button
              type="button"
              onClick={acceptInlineEdit}
              style={{ padding: "4px 10px", borderRadius: 6, fontSize: 12, cursor: "pointer" }}
            >
              接受
            </button>
          </div>
        </div>
      ) : null}
    </>
  );
}
