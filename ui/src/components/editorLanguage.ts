import { css } from "@codemirror/lang-css";
import { cpp } from "@codemirror/lang-cpp";
import { go } from "@codemirror/lang-go";
import { html } from "@codemirror/lang-html";
import { java } from "@codemirror/lang-java";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { markdown } from "@codemirror/lang-markdown";
import { php } from "@codemirror/lang-php";
import { python } from "@codemirror/lang-python";
import { rust } from "@codemirror/lang-rust";
import { sql } from "@codemirror/lang-sql";
import { xml } from "@codemirror/lang-xml";
import { yaml } from "@codemirror/lang-yaml";
import {
  codeFolding,
  foldGutter,
  foldKeymap,
  foldService,
  indentOnInput,
  syntaxHighlighting,
  HighlightStyle,
  type LanguageSupport,
} from "@codemirror/language";
import { tags } from "@lezer/highlight";
import type { Extension } from "@codemirror/state";
import { keymap } from "@codemirror/view";

/** Class names so light and dark themes can recolor tokens without rebuilding the editor. */
const tokenStyle = HighlightStyle.define([
  { tag: tags.keyword, class: "cm-tok-keyword" },
  { tag: [tags.string, tags.special(tags.string)], class: "cm-tok-string" },
  { tag: [tags.number, tags.bool, tags.null, tags.atom], class: "cm-tok-literal" },
  { tag: [tags.comment, tags.lineComment, tags.blockComment, tags.docComment], class: "cm-tok-comment" },
  { tag: [tags.function(tags.variableName), tags.function(tags.propertyName), tags.function(tags.name)], class: "cm-tok-function" },
  { tag: [tags.className, tags.typeName, tags.namespace], class: "cm-tok-type" },
  { tag: [tags.propertyName, tags.attributeName, tags.attributeValue], class: "cm-tok-attr" },
]);

function languageSupport(path: string): LanguageSupport | null {
  const base = path.replace(/\\/g, "/").split("/").pop()?.toLowerCase() || "";
  const ext = base.includes(".") ? base.slice(base.lastIndexOf(".") + 1) : base;
  switch (ext) {
    case "py":
    case "pyi":
      return python();
    case "js":
    case "mjs":
    case "cjs":
      return javascript();
    case "jsx":
      return javascript({ jsx: true });
    case "ts":
    case "mts":
    case "cts":
      return javascript({ typescript: true });
    case "tsx":
      return javascript({ jsx: true, typescript: true });
    case "html":
    case "htm":
    case "vue":
      return html();
    case "css":
    case "scss":
    case "less":
      return css();
    case "json":
      return json();
    case "md":
    case "markdown":
      return markdown();
    case "xml":
    case "svg":
      return xml();
    case "yml":
    case "yaml":
      return yaml();
    case "c":
    case "h":
    case "cpp":
    case "cc":
    case "cxx":
    case "hpp":
    case "hh":
    case "hxx":
      return cpp();
    case "java":
      return java();
    case "go":
      return go();
    case "rs":
      return rust();
    case "php":
      return php();
    case "sql":
      return sql();
    default:
      return null;
  }
}

/** Fold a line together with the more-indented lines under it (for, if, function, …). */
const indentFold = foldService.of((state, from) => {
  const line = state.doc.lineAt(from);
  if (!line.text.trim()) return null;
  const indent = line.text.match(/^[ \t]*/)?.[0].length ?? 0;
  let end = line.to;
  let sawBody = false;
  for (let n = line.number + 1; n <= state.doc.lines; n += 1) {
    const next = state.doc.line(n);
    if (!next.text.trim()) {
      end = next.to;
      continue;
    }
    const nextIndent = next.text.match(/^[ \t]*/)?.[0].length ?? 0;
    if (nextIndent <= indent) break;
    sawBody = true;
    end = next.to;
  }
  if (!sawBody || end <= line.to) return null;
  return { from: line.to, to: end };
});

/** Syntax colors plus a fold gutter. Languages with a parser fold on syntax; the rest fold by indent. */
export function editorLanguage(path: string): Extension[] {
  const lang = languageSupport(path);
  const folding: Extension[] = [
    codeFolding(),
    foldGutter({ openText: "▾", closedText: "▸" }),
    keymap.of(foldKeymap),
    syntaxHighlighting(tokenStyle),
  ];
  if (!lang) return [...folding, indentFold];
  return [...folding, lang, indentOnInput()];
}
