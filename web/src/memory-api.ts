// SPDX-License-Identifier: AGPL-3.0-only
// The calls of the memory page and of the Obsidian page. Confirming, retiring, answering a decision and writing the vault
// folder take the control token (SESSION_DENIED on the server); everything else works for a paired browser.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const base = (projectId: string): string => `/control/projects/${id(projectId)}/memory`;
const vault = (projectId: string): string => `/control/projects/${id(projectId)}/vault`;
const send = <T>(auth: ControlAuth, path: string, body: unknown, f?: Fetcher): Promise<T> =>
  controlRequest<T>(path, auth, { method: "POST", body: JSON.stringify(body) }, f);

export type MemoryState = "CANDIDATE" | "PROMOTED" | "HUMAN_CONFIRMED" | "CONFLICT_CANDIDATE" | "SUPERSEDED" | "REJECTED" | "LEGACY_UNKNOWN";
export type MemoryKind = "semantic" | "procedural" | "episodic";
export type MemoryItem = {
  id: string; type: string; title: string; text: string; truncated: boolean; state: MemoryState; version: number; freshness: string;
  used_by_workers: boolean; source_type: string; origin: { type: string; actor: string | null }; model: string | null; tokens: number;
  replaces_id: string | null; created_at: string; updated_at: string; decision: { id: string; status: string; open: boolean } | null;
};
export type MemoryList = { memories: MemoryItem[]; total: number; counts: Partial<Record<MemoryState, number>>; limit: number; offset: number; search?: MemorySearch };
/** How memories are searched: ``reason`` says why only words are used; ``indexed`` of ``total`` texts were read by the model. */
export type MemorySearch = { mode: "HYBRID" | "KEYWORD"; reason: string | null; indexed: number; total: number };
export type ReplacedMemory = { id: string; title: string; text: string; state: MemoryState; version: number };
export type MemoryEvent = { version: number; state: MemoryState; actor_type: string | null; actor_id: string | null; gate: string | null; reason: string | null; replaced_by: string | null; created_at: string };
export type MemoryEvidence = { source: string; source_hash: string | null; evidence: string | null; status: string; result: string | null; run: string | null; contract: string | null; provider: string | null };
export type MemoryDetail = { memory: MemoryItem & { replaces: ReplacedMemory | null }; history: MemoryEvent[]; source_state: string; evidence: MemoryEvidence };
export type MemoryFilter = { q: string; state: string; freshness: string; offset: number };
export type AcceptedResult = { candidate_id: string; loop_id: string; title: string; decided_at: string };
export type NoteText = { title: string; text: string; kind: MemoryKind; replaces: string | null };
export type DecisionText = { question: string; decision: string; reason: string };
export type CheckResult = { compared: number; not_checked: number; marked_stale: number };

export const PAGE_SIZE = 30;

export function listMemories(auth: ControlAuth, projectId: string, filter: MemoryFilter, f?: Fetcher): Promise<MemoryList> {
  const query = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(filter.offset) });
  for (const key of ["q", "state", "freshness"] as const) if (filter[key]) query.set(key, filter[key]);
  return controlRequest(`${base(projectId)}?${query.toString()}`, auth, {}, f);
}
export const indexMemories = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ search: MemorySearch }> => send(auth, `${base(projectId)}/index`, {}, f);
export const readMemory = (auth: ControlAuth, projectId: string, memoryId: string, f?: Fetcher): Promise<MemoryDetail> => controlRequest(`${base(projectId)}/${id(memoryId)}`, auth, {}, f);
export const resultsWithoutMemory = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ results: AcceptedResult[] }> => controlRequest(`${base(projectId)}/results`, auth, {}, f);
export const proposeResult = (auth: ControlAuth, projectId: string, candidateId: string, f?: Fetcher): Promise<{ memory_id: string }> => send(auth, `${base(projectId)}/results/${id(candidateId)}/propose`, {}, f);
export const addNote = (auth: ControlAuth, projectId: string, note: NoteText, key: string, f?: Fetcher): Promise<{ memory_id: string }> => send(auth, `${base(projectId)}/notes`, { ...note, idempotency_key: key }, f);
export const proposeDecision = (auth: ControlAuth, projectId: string, text: DecisionText, f?: Fetcher): Promise<{ decision_id: string }> => send(auth, `${base(projectId)}/decisions`, text, f);
export const checkSources = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ check: CheckResult }> => send(auth, `${base(projectId)}/check`, {}, f);
export const declineMemory = (auth: ControlAuth, projectId: string, memory: MemoryItem, reason: string, f?: Fetcher): Promise<unknown> =>
  send(auth, `${base(projectId)}/${id(memory.id)}/decline`, { version: memory.version, reason }, f);
export const confirmMemory = (auth: ControlAuth, projectId: string, memory: MemoryDetail["memory"], f?: Fetcher): Promise<unknown> =>
  send(auth, `${base(projectId)}/${id(memory.id)}/confirm`, { version: memory.version, replaced_version: memory.replaces?.version ?? null }, f);
export const retireMemory = (auth: ControlAuth, projectId: string, memory: MemoryItem, f?: Fetcher): Promise<unknown> =>
  send(auth, `${base(projectId)}/${id(memory.id)}/retire`, { version: memory.version }, f);
export const answerDecision = (auth: ControlAuth, projectId: string, decisionId: string, approve: boolean, reason: string, f?: Fetcher): Promise<unknown> =>
  send(auth, `${base(projectId)}/decisions/${id(decisionId)}/answer`, { approve, reason }, f);

export type VaultStatus = { state: string; setting: string; max_classification: string; vault: string | null; folder: string | null; exported_at: string | null; notes: number };
export type VaultEdit = {
  path: string; sha256: string; title: string; target: string; status: string; reason: string; replaces: string | null;
  changes: { name: string; before: string; after: string }[];
};
export type VaultExport = { folder: string; written: number; unchanged: number; removed: number; skipped: { path: string; reason: string }[]; left_out: Record<string, number>; map?: string };
export type VaultProposal = { path: string; target: string; id: string | null; status: string };

export const vaultStatus = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ vault: VaultStatus }> => controlRequest(vault(projectId), auth, {}, f);
export const vaultPreview = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ edits: VaultEdit[]; counts: Record<string, number> }> => controlRequest(`${vault(projectId)}/preview`, auth, {}, f);
export const exportVault = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ export: VaultExport }> => send(auth, `${vault(projectId)}/export`, {}, f);
export const importEdits = (auth: ControlAuth, projectId: string, edits: readonly VaultEdit[], f?: Fetcher): Promise<{ proposals: VaultProposal[] }> =>
  send(auth, `${vault(projectId)}/import`, { items: edits.map(({ path, sha256 }) => ({ path, sha256 })) }, f);

/** The project's notes as a ZIP. A refusal goes through ``controlRequest``, so it keeps its code and its words. */
export async function downloadNotes(auth: ControlAuth, projectId: string, f: typeof fetch = fetch): Promise<Blob> {
  const kept: { file: Blob | null } = { file: null };
  const keep: typeof fetch = async (input, init) => {
    const answer = await f(input, init);
    if (!answer.ok) return answer;
    kept.file = await answer.blob();
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  };
  await controlRequest(`${vault(projectId)}/archive`, auth, {}, keep);
  if (!kept.file) throw new Error("ARCHIVE_EMPTY");
  return kept.file;
}
