import { useState } from "react";

export type KvRow = {
  id: string;
  key: string;
  value: string;
  hadSecret: boolean;
};

let kvSeq = 0;

function nextId(): string {
  kvSeq += 1;
  return `kv-${kvSeq}`;
}

export function mapToRows(map?: Record<string, string> | null): KvRow[] {
  return Object.entries(map || {}).map(([key, value]) => ({
    id: nextId(),
    key,
    value: value === "***" ? "" : value,
    hadSecret: value === "***",
  }));
}

/** Complete pairs only. A masked row with an empty value keeps the stored secret. */
export function rowsToMap(rows: KvRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    const key = row.key.trim();
    if (!key) continue;
    if (row.hadSecret && row.value.trim() === "") out[key] = "***";
    else out[key] = row.value;
  }
  return out;
}

type Props = {
  rows: KvRow[];
  onChange: (rows: KvRow[]) => void;
  keyPlaceholder: string;
  valuePlaceholder: string;
  secretPlaceholder: string;
  addLabel: string;
  removeLabel: string;
};

export function McpKvEditor({
  rows,
  onChange,
  keyPlaceholder,
  valuePlaceholder,
  secretPlaceholder,
  addLabel,
  removeLabel,
}: Props) {
  const [draft] = useState<KvRow>(() => ({
    id: "draft",
    key: "",
    value: "",
    hadSecret: false,
  }));
  const shown = rows.length > 0 ? rows : [draft];

  const commit = (id: string, patch: Partial<KvRow>) => {
    onChange(shown.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  };

  return (
    <div className="mcp-kv">
      {shown.map((row) => (
        <div className="mcp-kv-row" key={row.id}>
          <input
            type="text"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            aria-label={keyPlaceholder}
            placeholder={keyPlaceholder}
            value={row.key}
            onChange={(e) => commit(row.id, { key: e.target.value })}
          />
          <input
            type="text"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            aria-label={valuePlaceholder}
            placeholder={row.hadSecret && row.value.trim() === "" ? secretPlaceholder : valuePlaceholder}
            value={row.value}
            onChange={(e) => commit(row.id, { value: e.target.value })}
          />
          <button
            type="button"
            className="ghost mcp-kv-remove"
            onClick={() => onChange(shown.filter((item) => item.id !== row.id))}
          >
            {removeLabel}
          </button>
        </div>
      ))}
      <button
        type="button"
        className="ghost mcp-kv-add"
        onClick={() =>
          onChange([
            ...shown.filter((row) => row.id !== "draft" || row.key.trim() || row.value.trim()),
            { id: nextId(), key: "", value: "", hadSecret: false },
          ])
        }
      >
        {addLabel}
      </button>
    </div>
  );
}
