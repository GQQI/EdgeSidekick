import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { MarkdownErrorBoundary } from "./MarkdownView";

type Props = {
  text: string;
  className?: string;
};

/**
 * One-line Markdown for dense lists (chat previews, card descriptions).
 *
 * Only inline output is kept: block wrappers are unwrapped and anchors are
 * dropped so the result can live inside a clickable list row without nesting
 * interactive elements. Emphasis / inline code / strikethrough still render.
 */
export function InlineMarkdown({ text, className }: Props) {
  const src = String(text || "").replace(/\r\n?/g, "\n");
  if (!src.trim()) return null;

  return (
    <span className={"inline-md" + (className ? " " + className : "")}>
      <MarkdownErrorBoundary content={src}>
        <ReactMarkdown
          allowedElements={["p", "strong", "em", "del", "code", "br"]}
          unwrapDisallowed
          skipHtml
          remarkPlugins={[remarkGfm]}
          components={{
            p({ children }) {
              return <span>{children}</span>;
            },
            code({ children }) {
              return <code className="inline-code">{children}</code>;
            },
            br() {
              return <span> </span>;
            },
          }}
        >
          {src}
        </ReactMarkdown>
      </MarkdownErrorBoundary>
    </span>
  );
}
