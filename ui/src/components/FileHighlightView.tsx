import { useEffect, useMemo, useRef } from "react";
import { highlightCodeLines, markHighlightedHtml } from "./codeHighlight";

export { FileTextEditor } from "./CodeEditor";

type Props = {
  content: string;
  path?: string;
  query: string;
  focusLine?: number;
};

export function countTextLines(content: string): number {
  if (!content) return 0;
  const parts = content.split(/\r?\n/);
  return parts.length;
}

export function FileHighlightView({ content, path = "", query, focusLine = 0 }: Props) {
  const rootRef = useRef<HTMLDivElement>(null);
  const lines = useMemo(() => highlightCodeLines(content, path), [content, path]);

  useEffect(() => {
    if (!focusLine || focusLine < 1) return;
    const root = rootRef.current;
    if (!root) return;
    const el = root.querySelector(`[data-line="${focusLine}"]`) as HTMLElement | null;
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focusLine, content, query]);

  return (
    <div className="file-highlight" ref={rootRef}>
      <div className="file-highlight-inner">
        {lines.map((line, idx) => {
          const n = idx + 1;
          const active = focusLine > 0 && n === focusLine;
          return (
            <div
              key={n}
              data-line={n}
              className={`file-highlight-line${active ? " active" : ""}`}
            >
              <span className="file-highlight-no">{n}</span>
              <code
                className="file-highlight-code"
                dangerouslySetInnerHTML={{ __html: markHighlightedHtml(line, query) || " " }}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}
