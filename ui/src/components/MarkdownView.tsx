import {
  Component,
  memo,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
import mermaid from "mermaid";
import "highlight.js/styles/github.css";
import {
  isLocalPreviewTarget,
  isWorkspaceFileTarget,
  localPreviewPath,
  remarkLinkifyLiteral,
  sandboxUrlGesture,
  sanitizeBrowserUrl,
  splitTextWithUrls,
  workspaceFilePath,
} from "../browser/urlDetect";
import { tightenMarkdownFlow } from "../social/turnLogic";

mermaid.initialize({
  startOnLoad: false,
  securityLevel: "loose",
  theme: "neutral",
  fontFamily: "Sora, system-ui, sans-serif",
});

type Props = {
  content: string;
  streaming?: boolean;
  /** Right-click or Ctrl/Cmd+click an http(s) link → ask to open in browser sandbox. */
  onCtrlClickUrl?: (url: string, clientX: number, clientY: number) => void;
  /** When true, a normal click also opens the sandbox (social chat). */
  openSandboxOnClick?: boolean;
  /** Open a workspace-relative source path in the file detail panel. */
  onOpenWorkspaceFile?: (path: string) => void;
};

const LINK_TITLE = "右键或 Ctrl+单击：在浏览器沙盒打开";
const FILE_LINK_TITLE = "单击打开工作区文件";

function nodeText(node: ReactNode, depth = 0): string {
  if (depth > 200) return "";
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map((child) => nodeText(child, depth + 1)).join("");
  if (typeof node === "object" && "props" in node) {
    return nodeText(
      (node as { props?: { children?: ReactNode } }).props?.children,
      depth + 1,
    );
  }
  return "";
}

const RISKY_MARKDOWN_RE =
  /^[ \t]*(?:>[ \t]*){40,}|^[ \t]{200,}\S|\[{400,}|\*{400,}|_{400,}/m;

/**
 * Micromark/react-markdown are recursive: thousands of nested `>` / list
 * indents or a huge run of `[` can blow the stack (RangeError → white screen)
 * or stall the parser for seconds. Render such content as plain text.
 */
function isRiskyMarkdown(body: string): boolean {
  return body.length > 0 && RISKY_MARKDOWN_RE.test(body);
}

/** A pathological markdown tree must not unmount the whole app (white screen). */
export class MarkdownErrorBoundary extends Component<
  { content: string; children?: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidUpdate(prev: { content: string }) {
    if (this.state.failed && prev.content !== this.props.content) {
      this.setState({ failed: false });
    }
  }
  componentDidCatch(error: unknown) {
    // Keep the raw text usable when a markdown plugin/parser overflows.
    if (typeof console !== "undefined") console.error("markdown render failed", error);
  }
  render() {
    if (this.state.failed) {
      return <pre className="code-fence markdown-fallback">{this.props.content || ""}</pre>;
    }
    return this.props.children;
  }
}

function MermaidBlock({ chart, streaming }: { chart: string; streaming?: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const reactId = useId().replace(/:/g, "");
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (streaming) return;
    const src = chart.trim();
    if (!src || !host.current) return;
    let cancelled = false;
    const id = `mmd_${reactId}_${Math.random().toString(36).slice(2, 8)}`;
    setErr(null);
    host.current.innerHTML = "";
    void (async () => {
      try {
        const { svg } = await mermaid.render(id, src);
        if (!cancelled && host.current) host.current.innerHTML = svg;
      } catch (e) {
        if (!cancelled) setErr(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [chart, streaming, reactId]);

  if (streaming) {
    return (
      <pre className="code-fence mermaid-pending">
        <code>{chart}</code>
      </pre>
    );
  }
  if (err) {
    return (
      <div className="mermaid-error">
        <div className="mermaid-error-label">Mermaid 渲染失败</div>
        <pre className="code-fence">
          <code>{chart}</code>
        </pre>
      </div>
    );
  }
  return <div className="mermaid-block" ref={host} />;
}

function CodeBlock({
  className,
  children,
  streaming,
  onCtrlClickUrl,
}: {
  className?: string;
  children?: ReactNode;
  streaming?: boolean;
  onCtrlClickUrl?: (url: string, clientX: number, clientY: number) => void;
}) {
  const text = nodeText(children).replace(/\n$/, "");
  const lang = /language-([\w-]+)/.exec(className || "")?.[1] || "";
  if (lang === "mermaid") {
    return <MermaidBlock chart={text} streaming={streaming} />;
  }
  // Shell / plain logs: make bare URLs Ctrl+clickable for sandbox open.
  if (onCtrlClickUrl && (!lang || lang === "text" || lang === "shell" || lang === "bash" || lang === "powershell" || lang === "console")) {
    const parts = splitTextWithUrls(text);
    const hasUrl = parts.some((p) => p.type === "url");
    if (hasUrl) {
      return (
        <pre className={`code-fence ${className || ""}`.trim()}>
          <code className={className}>
            {parts.map((p, i) =>
              p.type === "text" ? (
                <span key={i}>{p.value}</span>
              ) : (
                <a
                  key={i}
                  href={p.href}
                  className="sandbox-hot-link"
                  title={LINK_TITLE}
                  target="_blank"
                  rel="noreferrer"
                  onClick={(e) => {
                    sandboxUrlGesture(p.href, e, onCtrlClickUrl, { mode: "click" });
                  }}
                  onContextMenu={(e) => {
                    sandboxUrlGesture(p.href, e, onCtrlClickUrl, { mode: "contextmenu" });
                  }}
                >
                  {p.value}
                </a>
              ),
            )}
          </code>
        </pre>
      );
    }
  }
  return (
    <pre className={`code-fence ${className || ""}`.trim()}>
      <code className={className}>{children}</code>
    </pre>
  );
}

const REMARK_PLUGINS = [remarkLinkifyLiteral, remarkGfm];
const HIGHLIGHT_PLUGINS = [
  [rehypeHighlight, { ignoreMissing: true, detect: false, plainText: ["mermaid"] }],
] as const;

export const MarkdownView = memo(function MarkdownView({
  content,
  streaming,
  onCtrlClickUrl,
  openSandboxOnClick,
  onOpenWorkspaceFile,
}: Props) {
  const rawContent = content || "";
  const hugeStreaming = Boolean(streaming) && rawContent.length > 24000;
  const hugeStatic = !streaming && rawContent.length > 160000;
  const body = useMemo(
    () => (hugeStreaming || hugeStatic ? "" : tightenMarkdownFlow(rawContent)),
    [rawContent, hugeStreaming, hugeStatic],
  );
  const risky = useMemo(() => isRiskyMarkdown(body), [body]);

  const components = useMemo(
    () => ({
      pre({ children }: { children?: ReactNode }) {
        return <>{children}</>;
      },
      code({
        className,
        children,
        ...rest
      }: {
        className?: string;
        children?: ReactNode;
      }) {
        const isBlock =
          Boolean(className?.includes("language-")) || String(children).includes("\n");
        if (!isBlock) {
          const text = nodeText(children).trim();
          if (onOpenWorkspaceFile && isWorkspaceFileTarget(text)) {
            const path = workspaceFilePath(text);
            return (
              <code
                {...rest}
                className="inline-code workspace-file-link"
                role="link"
                tabIndex={0}
                title={FILE_LINK_TITLE}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  onOpenWorkspaceFile(path);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onOpenWorkspaceFile(path);
                  }
                }}
              >
                {children}
              </code>
            );
          }
          return (
            <code className="inline-code" {...rest}>
              {children}
            </code>
          );
        }
        return (
          <CodeBlock
            className={className}
            streaming={streaming}
            onCtrlClickUrl={onCtrlClickUrl}
          >
            {children}
          </CodeBlock>
        );
      },
      a({ href, children }: { href?: string; children?: ReactNode }) {
        const childStr = nodeText(children);
        const localRaw = [href || "", childStr].find((x) => isLocalPreviewTarget(x)) || "";
        const local = localRaw ? localPreviewPath(localRaw) : "";
        const fileRaw =
          [href || "", childStr].find((x) => isWorkspaceFileTarget(x)) || "";
        const filePath = fileRaw ? workspaceFilePath(fileRaw) : "";
        const http = sanitizeBrowserUrl(href || "") || sanitizeBrowserUrl(childStr);
        // Same-origin http URLs that are actually workspace files → open editor.
        const sameOriginFile =
          !filePath && http
            ? (() => {
                try {
                  const u = new URL(http);
                  if (
                    typeof window !== "undefined" &&
                    u.origin === window.location.origin &&
                    isWorkspaceFileTarget(u.pathname)
                  ) {
                    return workspaceFilePath(u.pathname);
                  }
                } catch {
                  /* ignore */
                }
                return "";
              })()
            : "";
        const openPath = filePath || sameOriginFile;
        const target = local || (!openPath ? http : "");

        const intercept = (
          e: {
            ctrlKey: boolean;
            metaKey: boolean;
            clientX: number;
            clientY: number;
            preventDefault: () => void;
            stopPropagation: () => void;
          },
          mode: "click" | "contextmenu",
        ) => {
          if (openPath && onOpenWorkspaceFile && mode === "click") {
            e.preventDefault();
            e.stopPropagation();
            onOpenWorkspaceFile(openPath);
            return;
          }
          if (openSandboxOnClick && target && onCtrlClickUrl && mode === "click") {
            e.preventDefault();
            e.stopPropagation();
            onCtrlClickUrl(target, e.clientX, e.clientY);
            return;
          }
          if (target && sandboxUrlGesture(target, e, onCtrlClickUrl, { mode })) return;
          // Relative workspace / preview paths must never navigate the host SPA.
          if (openPath || local || (href && !/^https?:\/\//i.test(href))) {
            e.preventDefault();
            e.stopPropagation();
            if (openPath && onOpenWorkspaceFile) onOpenWorkspaceFile(openPath);
            else if (local && onCtrlClickUrl) onCtrlClickUrl(local, e.clientX, e.clientY);
          }
        };

        const isFileLink = Boolean(openPath);
        return (
          <a
            href={http && !openPath ? http : "#"}
            target={http && !openPath ? "_blank" : undefined}
            rel={http && !openPath ? "noreferrer" : undefined}
            className={isFileLink ? "workspace-file-link" : target ? "sandbox-hot-link" : undefined}
            title={isFileLink ? FILE_LINK_TITLE : target ? LINK_TITLE : undefined}
            onClick={(e) => intercept(e, "click")}
            onContextMenu={(e) => intercept(e, "contextmenu")}
          >
            {children}
          </a>
        );
      },
      table({ children }: { children?: ReactNode }) {
        return (
          <div className="md-table-wrap">
            <table>{children}</table>
          </div>
        );
      },
    }),
    [streaming, onCtrlClickUrl, openSandboxOnClick, onOpenWorkspaceFile],
  );

  if (hugeStreaming) {
    // Parsing a 100k+ character markdown document on every streamed token is
    // what freezes the renderer. Paint the live tail as plain text; when the
    // message settles it is rendered once as markdown (or kept as a single
    // text node when it is still enormous).
    return (
      <div className="markdown is-streaming">
        <pre className="code-fence markdown-fallback">{rawContent.slice(-24000)}</pre>
      </div>
    );
  }
  if (hugeStatic) {
    return (
      <div className="markdown">
        <pre className="code-fence markdown-fallback">{rawContent}</pre>
      </div>
    );
  }

  return (
    <div className={streaming ? "markdown is-streaming" : "markdown"}>
      <MarkdownErrorBoundary content={body}>
        {body ? (
          risky ? (
            <pre className="code-fence markdown-fallback">{body}</pre>
          ) : (
            <ReactMarkdown
              remarkPlugins={REMARK_PLUGINS}
              // Syntax highlighting is the expensive part of re-parsing markdown.
              // While tokens stream in the whole bubble is re-parsed many times
              // per second; run highlight.js once when the message settles.
              rehypePlugins={(streaming ? [] : HIGHLIGHT_PLUGINS) as never}
              components={components as never}
            >
              {body}
            </ReactMarkdown>
          )
        ) : null}
      </MarkdownErrorBoundary>
    </div>
  );
});
