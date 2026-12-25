import hljs from "highlight.js/lib/common";
import clojure from "highlight.js/lib/languages/clojure";
import dart from "highlight.js/lib/languages/dart";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import elixir from "highlight.js/lib/languages/elixir";
import haskell from "highlight.js/lib/languages/haskell";
import powershell from "highlight.js/lib/languages/powershell";
import scala from "highlight.js/lib/languages/scala";

hljs.registerLanguage("scala", scala);
hljs.registerLanguage("dart", dart);
hljs.registerLanguage("haskell", haskell);
hljs.registerLanguage("clojure", clojure);
hljs.registerLanguage("elixir", elixir);
hljs.registerLanguage("powershell", powershell);
hljs.registerLanguage("dockerfile", dockerfile);

const BY_EXT: Record<string, string> = {};

function bind(language: string, exts: string) {
  for (const ext of exts.split(" ")) BY_EXT[`.${ext}`] = language;
}

bind("python", "py pyi");
bind("java", "java");
bind("c", "c h");
bind("cpp", "cpp cc cxx hpp hh hxx");
bind("csharp", "cs");
bind("go", "go");
bind("rust", "rs");
bind("kotlin", "kt kts");
bind("scala", "scala");
bind("swift", "swift");
bind("dart", "dart");
bind("php", "php");
bind("ruby", "rb");
bind("javascript", "js jsx mjs cjs");
bind("typescript", "ts tsx");
bind("lua", "lua");
bind("perl", "pl pm");
bind("r", "r");
bind("haskell", "hs");
bind("clojure", "clj");
bind("elixir", "ex exs");
bind("sql", "sql");
bind("bash", "sh bash zsh");
bind("powershell", "ps1");
bind("json", "json");
bind("yaml", "yml yaml");
bind("xml", "xml html htm svg vue");
bind("css", "css");
bind("scss", "scss");
bind("less", "less");
bind("markdown", "md markdown");
bind("diff", "diff patch");
bind("ini", "ini cfg conf toml");
bind("makefile", "mk");
bind("dockerfile", "dockerfile");
bind("graphql", "graphql gql");

export function languageFromPath(path: string): string {
  const base = path.replace(/\\/g, "/").split("/").pop()?.toLowerCase() || "";
  if (base === "dockerfile") return "dockerfile";
  if (base === "makefile" || base === "gnumakefile") return "makefile";
  const dot = base.lastIndexOf(".");
  if (dot < 0) return "";
  return BY_EXT[base.slice(dot)] || "";
}

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (ch) => {
    if (ch === "&") return "&amp;";
    if (ch === "<") return "&lt;";
    if (ch === ">") return "&gt;";
    if (ch === '"') return "&quot;";
    return "&#39;";
  });
}

function escapeRegExp(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Keep a multiline token colored after the HTML is split into rows. */
function splitHighlightedLines(html: string): string[] {
  const lines: string[] = [];
  const open: string[] = [];
  let current = "";
  let i = 0;
  const closeOpen = () => "</span>".repeat(open.length);
  while (i < html.length) {
    if (html[i] === "\n") {
      lines.push(current + closeOpen());
      current = open.join("");
      i += 1;
      continue;
    }
    if (html.startsWith("</span>", i)) {
      open.pop();
      current += "</span>";
      i += 7;
      continue;
    }
    if (html.startsWith("<span", i)) {
      const end = html.indexOf(">", i);
      if (end < 0) break;
      open.push(html.slice(i, end + 1));
      current += html.slice(i, end + 1);
      i = end + 1;
      continue;
    }
    current += html[i];
    i += 1;
  }
  lines.push(current);
  return lines;
}

/** Highlight one file. Each item is one line of HTML. */
export function highlightCodeLines(content: string, path: string): string[] {
  const lines = content.split(/\r?\n/);
  const language = languageFromPath(path);
  if (!language || !hljs.getLanguage(language)) return lines.map(escapeHtml);
  try {
    const html = hljs.highlight(content, { language, ignoreIllegals: true }).value;
    const parts = splitHighlightedLines(html);
    while (parts.length < lines.length) parts.push("");
    return parts.slice(0, lines.length);
  } catch {
    return lines.map(escapeHtml);
  }
}

/** Wrap a search hit in already-escaped highlight HTML. */
export function markHighlightedHtml(html: string, query: string): string {
  const q = query.trim();
  if (!q) return html;
  const re = new RegExp(escapeRegExp(escapeHtml(q)), "gi");
  return html
    .split(/(<[^>]+>)/)
    .map((part) => (part.startsWith("<") ? part : part.replace(re, (hit) => `<mark class="search-mark">${hit}</mark>`)))
    .join("");
}
