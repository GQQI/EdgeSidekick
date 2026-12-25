/**
 * Persist an agent's dossier into the USER data dir (``agents/``), the same
 * place the workbench keeps ``memory/`` and ``skills/``.
 *
 * Documents must exist on disk before a turn because the prompt only carries a
 * progressive index — the model opens bodies with ``agent_dossier``.
 */

import { deleteAgentDossierDoc, fetchAgentDossiers, writeAgentDossierDoc } from "../api";
import type { AgentDoc } from "./agentLibrary";

export async function syncDossierDocs(
  _workspace: string | null | undefined,
  dossier: string,
  docs: AgentDoc[],
  charter?: string,
): Promise<void> {
  const agent = String(dossier || "").trim();
  if (!agent) return;
  if (charter) {
    await writeAgentDossierDoc(agent, "files", "charter.md", charter).catch(() => undefined);
  }
  await Promise.all(
    docs.map((doc) =>
      writeAgentDossierDoc(agent, doc.folder, doc.name, doc.text).catch(() => undefined),
    ),
  );
}

/** Skip writes when nothing changed since the last sync of this agent. */
const lastSync = new Map<string, string>();

function signature(docs: AgentDoc[], charter: string): string {
  const body = docs
    .map((doc) => `${doc.folder}/${doc.name}:${doc.at}:${doc.text.length}`)
    .join("|");
  return `${charter.length}#${body}`;
}

export async function ensureDossierOnDisk(
  _workspace: string | null | undefined,
  dossier: string,
  docs: AgentDoc[],
  charter = "",
): Promise<void> {
  const agent = String(dossier || "").trim();
  if (!agent || !docs.length) return;
  const sig = signature(docs, charter);
  if (lastSync.get(agent) === sig) return;
  await syncDossierDocs(null, agent, docs, charter);
  lastSync.set(agent, sig);
}

/** Write one document, keeping the sync cache honest. */
export async function writeDossierDoc(
  dossier: string,
  folder: string,
  name: string,
  text: string,
): Promise<void> {
  const agent = String(dossier || "").trim();
  if (!agent) return;
  lastSync.delete(agent);
  await writeAgentDossierDoc(agent, folder, name, text);
}

export async function removeDossierDoc(dossier: string, folder: string, name: string): Promise<void> {
  const agent = String(dossier || "").trim();
  if (!agent) return;
  lastSync.delete(agent);
  await deleteAgentDossierDoc(agent, folder, name);
}

/**
 * Recover documents from the user dir. localStorage stays authoritative, so
 * this only fills an agent whose local library is empty (fresh browser profile,
 * second machine sharing the same data dir).
 */
export async function loadDossierDocs(dossier: string): Promise<AgentDoc[]> {
  const agent = String(dossier || "").trim();
  if (!agent) return [];
  const list = await fetchAgentDossiers(agent).catch(() => []);
  return (list || []).map((doc, index) => ({
    id: `disk-${index}-${doc.folder}-${doc.name}`,
    folder: doc.folder as AgentDoc["folder"],
    name: doc.name,
    text: doc.text,
    pinned: doc.folder === "memory" || doc.folder === "playbook",
    at: Date.now() - index,
  }));
}
