/** Which rendered preview a workspace file can use, if any. */

export type PreviewStyle =
  | "markdown"
  | "html"
  | "table"
  | "json"
  | "notebook"
  | "slides"
  | "sheet"
  | "document";

const EXT: Record<string, PreviewStyle> = {
  ".md": "markdown",
  ".markdown": "markdown",
  ".mdx": "markdown",
  ".rst": "markdown",
  ".html": "html",
  ".htm": "html",
  ".xhtml": "html",
  ".csv": "table",
  ".tsv": "table",
  ".json": "json",
  ".jsonl": "json",
  ".ipynb": "notebook",
  ".pptx": "slides",
  ".odp": "slides",
  ".xlsx": "sheet",
  ".xlsm": "sheet",
  ".ods": "sheet",
  ".docx": "document",
  ".odt": "document",
  ".rtf": "document",
  ".epub": "document",
};

export function fileExt(path: string): string {
  const base = path.replace(/\\/g, "/").split("/").pop() || "";
  const dot = base.lastIndexOf(".");
  return dot >= 0 ? base.slice(dot).toLowerCase() : "";
}

export function previewStyleOf(path: string, kind?: string): PreviewStyle | null {
  const ext = fileExt(path);
  const style = EXT[ext];
  if (!style) return null;
  if (kind === "unsupported") return null;
  return style;
}

export function parseDelimited(text: string, sep: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else quoted = false;
      } else cell += ch;
      continue;
    }
    if (ch === '"') {
      quoted = true;
      continue;
    }
    if (ch === sep) {
      row.push(cell);
      cell = "";
      continue;
    }
    if (ch === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
      continue;
    }
    if (ch !== "\r") cell += ch;
  }
  if (cell || row.length) {
    row.push(cell);
    rows.push(row);
  }
  return rows.filter((line) => line.some((item) => item.trim()));
}

export function rstToMarkdown(text: string): string {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const out: string[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const next = lines[i + 1] || "";
    const title = lines[i].trim();
    if (title && /^=+$/.test(next.trim())) {
      out.push(`# ${title}`);
      i += 1;
      continue;
    }
    if (title && /^-+$/.test(next.trim())) {
      out.push(`## ${title}`);
      i += 1;
      continue;
    }
    out.push(lines[i]);
  }
  return out.join("\n");
}

export type DocSection = { title: string; body: string };

export function splitSections(text: string): DocSection[] {
  const parts = (text || "").replace(/\r\n/g, "\n").split(/\n(?=## )/);
  const sections = parts
    .map((part) => {
      const cleaned = part.replace(/^## /, "");
      const nl = cleaned.indexOf("\n");
      if (nl < 0) return { title: cleaned.trim(), body: "" };
      return { title: cleaned.slice(0, nl).trim(), body: cleaned.slice(nl + 1).trim() };
    })
    .filter((section) => section.title || section.body);
  return sections.length ? sections : [{ title: "", body: text || "" }];
}
