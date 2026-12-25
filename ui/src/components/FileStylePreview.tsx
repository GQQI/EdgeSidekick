import { MarkdownView } from "./MarkdownView";
import {
  fileExt,
  parseDelimited,
  rstToMarkdown,
  splitSections,
  type PreviewStyle,
} from "./filePreviewStyle";

type Props = {
  style: PreviewStyle;
  path: string;
  text: string;
};

function paragraphs(text: string) {
  return text
    .replace(/\r\n/g, "\n")
    .split(/\n{2,}|\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function Table({ rows }: { rows: string[][] }) {
  if (!rows.length) return <p className="hint">（空表）</p>;
  const [head, ...body] = rows;
  return (
    <div className="doc-sheet">
      <table>
        <thead>
          <tr>
            {head.map((cell, index) => (
              <th key={index}>{cell}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((row, r) => (
            <tr key={r}>
              {head.map((_, c) => (
                <td key={c}>{row[c] || ""}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function HtmlFrame({ text }: { text: string }) {
  const trimmed = text.trim();
  const doc =
    /<!doctype html/i.test(trimmed) || /<html[\s>]/i.test(trimmed)
      ? text
      : `<!doctype html><html><head><meta charset="utf-8"></head><body>${text}</body></html>`;
  return (
    <iframe
      className="doc-html-frame"
      title="html-preview"
      sandbox="allow-scripts allow-popups allow-forms"
      srcDoc={doc}
    />
  );
}

function JsonPreview({ text, jsonl }: { text: string; jsonl: boolean }) {
  if (jsonl) {
    const rows = text
      .split(/\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => {
        try {
          return JSON.stringify(JSON.parse(line), null, 2);
        } catch {
          return line;
        }
      });
    return <pre className="doc-json">{rows.join("\n\n")}</pre>;
  }
  try {
    return <pre className="doc-json">{JSON.stringify(JSON.parse(text), null, 2)}</pre>;
  } catch {
    return <pre className="doc-json">{text}</pre>;
  }
}

function NotebookPreview({ text }: { text: string }) {
  let cells: Array<{ cell_type?: string; source?: string | string[] }> = [];
  try {
    const book = JSON.parse(text) as { cells?: typeof cells };
    cells = book.cells || [];
  } catch {
    return <pre className="doc-json">{text}</pre>;
  }
  return (
    <div className="doc-page">
      {cells.map((cell, index) => {
        const source = Array.isArray(cell.source) ? cell.source.join("") : String(cell.source || "");
        if (cell.cell_type === "markdown") return <MarkdownView key={index} content={source} />;
        return (
          <pre key={index} className="doc-code">
            {source}
          </pre>
        );
      })}
    </div>
  );
}

function DocumentPreview({ text }: { text: string }) {
  const sections = splitSections(text);
  const many = sections.length > 1 && sections.some((section) => section.title.startsWith("slide") || section.title.endsWith(".xhtml") || section.title.endsWith(".html"));
  if (many) {
    return (
      <div className="doc-style-preview">
        {sections.map((section, index) => (
          <article key={index} className="doc-page">
            {section.title ? <h2>{section.title.replace(/\.xml$/, "")}</h2> : null}
            {paragraphs(section.body).map((line, i) => (
              <p key={i}>{line}</p>
            ))}
          </article>
        ))}
      </div>
    );
  }
  return (
    <article className="doc-page">
      {paragraphs(text).map((line, index) => (
        <p key={index}>{line}</p>
      ))}
    </article>
  );
}

export function FileStylePreview({ style, path, text }: Props) {
  const ext = fileExt(path);
  if (style === "markdown") {
    const body = ext === ".rst" ? rstToMarkdown(text) : text;
    return (
      <div className="doc-style-preview">
        <article className="doc-page">
          <MarkdownView content={body} />
        </article>
      </div>
    );
  }
  if (style === "html") return <HtmlFrame text={text} />;
  if (style === "table") {
    return (
      <div className="doc-style-preview">
        <Table rows={parseDelimited(text, ext === ".tsv" ? "\t" : ",")} />
      </div>
    );
  }
  if (style === "json") {
    return (
      <div className="doc-style-preview">
        <JsonPreview text={text} jsonl={ext === ".jsonl"} />
      </div>
    );
  }
  if (style === "notebook") return <NotebookPreview text={text} />;
  if (style === "slides") {
    const slides = splitSections(text);
    return (
      <div className="doc-style-preview doc-slides">
        {slides.map((slide, index) => (
          <article key={index} className="doc-page doc-slide">
            <div className="doc-slide-no">{index + 1}</div>
            {paragraphs(slide.body || slide.title).map((line, i) => (
              <p key={i}>{line}</p>
            ))}
          </article>
        ))}
      </div>
    );
  }
  if (style === "sheet") {
    const sheets = splitSections(text);
    return (
      <div className="doc-style-preview">
        {sheets.map((sheet, index) => (
          <section key={index} className="doc-sheet-block">
            {sheet.title ? <h3>{sheet.title}</h3> : null}
            <Table rows={parseDelimited(sheet.body || sheet.title, "\t")} />
          </section>
        ))}
      </div>
    );
  }
  return <DocumentPreview text={text} />;
}
