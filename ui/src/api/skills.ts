import {
  apiFetch,
  authHeaders,
  json,
} from "./transport";
import type {
  SkillItem,
  SkillDetail,
  SkillFileContent,
  SkillValidateResult,
  BookToSkillJob,
} from "./types";

export const fetchSkills = () => json<SkillItem[]>("/api/skills");

/* ---------- 会话版智能体资料库（用户目录 agents/，与工作区无关） ---------- */

export type AgentDossierDoc = { folder: string; name: string; text: string };

export const fetchAgentDossiers = async (agent: string): Promise<AgentDossierDoc[]> => {
  const res = await json<{ docs?: AgentDossierDoc[] }>(
    `/api/agents/dossier?agent=${encodeURIComponent(agent)}`,
  );
  return Array.isArray(res?.docs) ? res.docs : [];
};

export const fetchAgentDossierRoot = async (): Promise<string> => {
  const res = await json<{ root?: string }>("/api/agents/dossier/root");
  return String(res?.root || "");
};

export const writeAgentDossierDoc = (agent: string, folder: string, name: string, text: string) =>
  json<{ path: string; size: number }>("/api/agents/dossier", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ agent, folder, name, text }),
  });

export const deleteAgentDossierDoc = (agent: string, folder: string, name: string) =>
  json<{ removed: string }>("/api/agents/dossier", {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ agent, folder, name }),
  });

export const fetchSkill = (name: string) =>
  json<SkillDetail>(`/api/skills/${encodeURIComponent(name)}`);

export const fetchSkillFile = (name: string, path: string) =>
  json<SkillFileContent>(
    `/api/skills/${encodeURIComponent(name)}/files/${path.split("/").map(encodeURIComponent).join("/")}`,
  );
export const saveSkillFile = (name: string, path: string, content: string) =>
  json<{ status: string } & SkillFileContent>(
    `/api/skills/${encodeURIComponent(name)}/files/${path.split("/").map(encodeURIComponent).join("/")}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    },
  );
export const createSkillFile = (
  name: string,
  payload: { path: string; type: "file" | "folder"; content?: string },
) =>
  json<{ status: string; path: string; type: string; files?: string[] }>(
    `/api/skills/${encodeURIComponent(name)}/files`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
export const deleteSkillFile = (name: string, path: string) =>
  json<{ status: string; path: string; files?: string[] }>(
    `/api/skills/${encodeURIComponent(name)}/files/${path.split("/").map(encodeURIComponent).join("/")}`,
    { method: "DELETE" },
  );
export const validateSkill = (payload: {
  name?: string;
  description?: string;
  content?: string;
  markdown?: string;
}) =>
  json<SkillValidateResult>("/api/skills/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
export const saveSkill = (payload: {
  name: string;
  description: string;
  content: string;
  overwrite?: boolean;
  previous?: string;
}) =>
  json<{ status: string; skill: SkillItem }>("/api/skills", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ overwrite: true, ...payload }),
  });
export const updateSkill = (
  name: string,
  payload: { name: string; description: string; content: string },
) =>
  json<{ status: string; skill: SkillDetail }>(`/api/skills/${encodeURIComponent(name)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ overwrite: true, ...payload }),
  });
export const deleteSkill = (name: string) =>
  json<{ status: string; name: string }>(`/api/skills/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
export const importSkillFile = async (file: File, overwrite = false) => {
  const fd = new FormData();
  fd.append("file", file);
  const headers = await authHeaders();
  const q = overwrite ? "?overwrite=true" : "";
  const r = await apiFetch(`/api/skills/import${q}`, { method: "POST", body: fd, headers });
  if (!r.ok) {
    let detail = `import failed: ${r.status}`;
    try {
      const body = (await r.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return r.json() as Promise<{ status: string; imported: SkillItem[] }>;
};
export const exportSkill = async (name: string) => {
  const headers = await authHeaders();
  const r = await apiFetch(`/api/skills/${encodeURIComponent(name)}/export`, { headers });
  if (!r.ok) {
    let detail = `export failed: ${r.status}`;
    try {
      const body = (await r.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${name}.zip`;
  a.rel = "noreferrer";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
};

export const fetchBookToSkillJobs = () =>
  json<{ jobs: BookToSkillJob[]; active: number }>("/api/book-to-skill");
export const fetchBookToSkillJob = (jobId: string) =>
  json<BookToSkillJob>(`/api/book-to-skill/${encodeURIComponent(jobId)}`);
export const cancelBookToSkillJob = (jobId: string) =>
  json<BookToSkillJob>(`/api/book-to-skill/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
export const createBookToSkillJob = async (
  file: File,
  opts?: { name?: string; overwrite?: boolean },
) => {
  const fd = new FormData();
  fd.append("file", file);
  if (opts?.name) fd.append("name", opts.name);
  fd.append("overwrite", opts?.overwrite ? "true" : "false");
  const headers = await authHeaders();
  const r = await apiFetch(`/api/book-to-skill`, { method: "POST", body: fd, headers });
  if (!r.ok) {
    let detail = `book-to-skill failed: ${r.status}`;
    try {
      const body = (await r.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return r.json() as Promise<{ status: string; job: BookToSkillJob }>;
};
