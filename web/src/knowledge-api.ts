// SPDX-License-Identifier: AGPL-3.0-only
// The project knowledge calls (/control/projects/{id}/knowledge). Every call names one project; the server answers only
// from that project's own documents. Nothing is decided here.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { Classification } from "./providers-api";

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const base = (projectId: string): string => `/control/projects/${id(projectId)}/knowledge`;
const post = (body: unknown = {}): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

/** Who asks, about which project. */
export type KnowledgeAccess = { auth: ControlAuth; project: string; onSessionLost?: (error: unknown) => void };
export type KnowledgeFormat = { label: string; extensions: string[]; max_bytes: number; needs_ocr: boolean };
export type SemanticPart = { kind: string; name: string; version: string; license: string; source: string; bytes: number };
/** The optional download behind search by meaning. */
export type SemanticComponent = { model: string; state: string; command: string; download_bytes: number; installed_bytes: number; parts: SemanticPart[] };
/** ``other_model``: passages that only an earlier model has read. They are not found by meaning until a reindex. */
export type Embedding = {
  model: string; state: string; component: SemanticComponent | null;
  index: { passages: number; indexed: number; other_model: number } | null;
};
export type KnowledgeStatus = {
  state: "READY" | "NOT_CONFIGURED"; reason: string; next_step: string | null; command: string | null;
  project_classification: Classification;
  embedding: Embedding; ocr: { engine: string; state: string; live_validation: string };
  malware_scanner: "CONFIGURED" | "NOT_CONFIGURED" | "INVALID"; reranker: { mode: string; applied: boolean };
  formats: KnowledgeFormat[];
};
export type Version = {
  id: string; ordinal: number; file_name: string; format: string; size_bytes: number; content_hash: string | null;
  parser_version: string; text_status: "READY" | "NO_TEXT"; units: number; chunks: number; embedded_chunks: number;
  warnings: string[]; malware_scan: string; imported_by: string; imported_at: string; original_kept?: boolean;
};
export type KnowledgeDocument = {
  id: string; title: string; original_title: string; title_override: string | null; tags: string[]; notes: string;
  classification: Classification; status: "ACTIVE" | "ARCHIVED"; created_by: string; created_at: string;
  review_on?: string | null; updated_by: string; updated_at: string; version_count: number; latest_version: Version | null; versions?: Version[];
};
export type Job = {
  id: string; kind: "IMPORT" | "REINDEX"; status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED"; stage: string;
  progress: { done: number; total: number }; file_name: string | null; size_bytes: number | null; document_id: string | null;
  outcome: string | null; warnings: string[]; error_code: string | null; retryable: boolean; attempts: number;
  created_by: string; created_at: string; finished_at: string | null;
};
export type Hit = {
  evidence_id: string; document_id: string; title: string; classification: Classification; version: number;
  file_name: string; unit: number; section: string | null; anchor_label: string; quote: string; score: number;
  keyword_score: number | null; similarity: number | null;
};
export type SearchAnswer = {
  query: string; mode: "HYBRID" | "KEYWORD"; semantic_unavailable: string | null; ceiling: Classification;
  withheld_documents: number; candidates_truncated: boolean; question_limited?: boolean; results: Hit[];
};
export type Evidence = {
  id: string; document_id: string; title: string; classification: Classification; version: number;
  is_latest_version: boolean; file_name: string; content_hash: string | null; unit: number; section: string | null;
  original_kept?: boolean; page_notes?: string[]; anchor?: { kind: string; page?: number };
  anchor_label: string; start: number; end: number; quote: string; text: string;
};
export type RelationshipType = "RELATED" | "CITES" | "SUPPORTS" | "CONTRADICTS" | "SAME_WORK" | "DUPLICATE_OF" | "SUPERSEDES";
export type Relationship = {
  id: string; type: RelationshipType; status: "PROPOSED" | "CONFIRMED" | "REJECTED"; origin: "PERSON" | "DETERMINISTIC" | "LEGACY";
  signal: string | null; note: string; evidence: Array<{ evidence_id: string; document_id: string }>;
  left: { id: string; title: string }; right: { id: string; title: string };
  created_by: string; created_at: string; decided_by: string | null; decided_at: string | null;
};
export type RemovalPreview = {
  document_id: string; title: string; confirmation: string;
  removes: { versions: number; units: number; evidence: number; relationships: number };
};
export type Metadata = { title: string | null; tags: string[]; notes: string; archived: boolean };
export type ImportOptions = { title?: string; classification?: Classification; documentId?: string };
export type NewRelationship = { left_document_id: string; right_document_id: string; type: RelationshipType; evidence_ids: string[]; note: string };

export const getKnowledge = (auth: ControlAuth, project: string, fetcher?: Fetcher): Promise<{ knowledge: KnowledgeStatus }> =>
  controlRequest(base(project), auth, {}, fetcher);

export const listDocuments = (auth: ControlAuth, project: string, archived: boolean, offset = 0, limit = 50, fetcher?: Fetcher, { title = "", reviewDue = false }: { title?: string; reviewDue?: boolean } = {}): Promise<{ documents: KnowledgeDocument[]; total: number; limit: number }> => {
  const query = new URLSearchParams({ archived: String(archived), offset: String(offset), limit: String(limit) });
  if (title) query.set("title", title);
  if (reviewDue) query.set("review_due", "true");
  return controlRequest(`${base(project)}/documents?${query.toString()}`, auth, {}, fetcher);
};

export const getDocument = (auth: ControlAuth, project: string, document: string, fetcher?: Fetcher): Promise<{ document: KnowledgeDocument }> =>
  controlRequest(`${base(project)}/documents/${id(document)}`, auth, {}, fetcher);

export const listJobs = (auth: ControlAuth, project: string, fetcher?: Fetcher): Promise<{ jobs: Job[] }> =>
  controlRequest(`${base(project)}/jobs`, auth, {}, fetcher);

/** The file itself is the request body; the browser streams it from disk and the server stops at the format's limit. */
export function importFile(auth: ControlAuth, project: string, file: File, options: ImportOptions = {}, fetcher?: Fetcher): Promise<{ job: Job }> {
  const query = new URLSearchParams({ file_name: file.name });
  if (options.title?.trim()) query.set("title", options.title.trim());
  if (options.classification) query.set("classification", options.classification);
  if (options.documentId) query.set("document_id", options.documentId);
  return controlRequest(`${base(project)}/imports?${query.toString()}`, auth,
    { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } }, fetcher);
}

export const jobAction = (auth: ControlAuth, project: string, job: string, verb: "retry" | "cancel", fetcher?: Fetcher): Promise<{ job: Job }> =>
  controlRequest(`${base(project)}/jobs/${id(job)}/${verb}`, auth, post(), fetcher);

export const reindex = (auth: ControlAuth, project: string, document: string | null, fetcher?: Fetcher): Promise<{ job: Job }> =>
  controlRequest(`${base(project)}/reindex`, auth, post({ document_id: document }), fetcher);

export const saveMetadata = (auth: ControlAuth, project: string, document: string, value: Metadata, fetcher?: Fetcher): Promise<{ document: KnowledgeDocument }> =>
  controlRequest(`${base(project)}/documents/${id(document)}/metadata`, auth, post(value), fetcher);

export const classifyDocument = (auth: ControlAuth, project: string, document: string, classification: Classification, fetcher?: Fetcher): Promise<{ document: KnowledgeDocument }> =>
  controlRequest(`${base(project)}/documents/${id(document)}/classification`, auth, post({ classification }), fetcher);

export const previewRemoval = (auth: ControlAuth, project: string, document: string, fetcher?: Fetcher): Promise<{ preview: RemovalPreview }> =>
  controlRequest(`${base(project)}/documents/${id(document)}/removal-preview`, auth, {}, fetcher);

export const removeDocument = (auth: ControlAuth, project: string, preview: RemovalPreview, fetcher?: Fetcher): Promise<unknown> =>
  controlRequest(`${base(project)}/documents/${id(preview.document_id)}/remove`, auth, post({ confirm: true, confirmation: preview.confirmation }), fetcher);

export const searchKnowledge = (auth: ControlAuth, project: string, query: string, ceiling: Classification, fetcher?: Fetcher): Promise<SearchAnswer> =>
  controlRequest(`${base(project)}/search`, auth, post({ query, max_classification: ceiling }), fetcher);

export const getEvidence = (auth: ControlAuth, project: string, evidence: string, fetcher?: Fetcher): Promise<{ evidence: Evidence }> =>
  controlRequest(`${base(project)}/evidence/${id(evidence)}`, auth, {}, fetcher);

export const listRelationships = (auth: ControlAuth, project: string, fetcher?: Fetcher): Promise<{ relationships: Relationship[] }> =>
  controlRequest(`${base(project)}/relationships`, auth, {}, fetcher);

export const createRelationship = (auth: ControlAuth, project: string, value: NewRelationship, fetcher?: Fetcher): Promise<{ relationship: Relationship }> =>
  controlRequest(`${base(project)}/relationships`, auth, post(value), fetcher);

export const proposeRelationships = (auth: ControlAuth, project: string, fetcher?: Fetcher): Promise<{ created: number }> =>
  controlRequest(`${base(project)}/relationships/proposals`, auth, post(), fetcher);

export const relationshipAction = (auth: ControlAuth, project: string, relationship: string, verb: "confirm" | "reject" | "delete", fetcher?: Fetcher): Promise<unknown> =>
  controlRequest(`${base(project)}/relationships/${id(relationship)}/${verb}`, auth, post(), fetcher);
