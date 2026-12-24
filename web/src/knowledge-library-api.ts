// SPDX-License-Identifier: AGPL-3.0-only
// The calls for keeping a collection: folders, original files, review dates, old versions, documents without a project.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import { fetchFile, type ViewerFile } from "./files";
import type { Job, KnowledgeDocument } from "./knowledge-api";
import type { Classification } from "./providers-api";

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const base = (projectId: string): string => `/control/projects/${id(projectId)}/knowledge`;
const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export type ListedFile = { path: string; size: number; sha256: string };
export type FileState = "NEW" | "CHANGED" | "UNCHANGED" | "OLDER" | "KNOWN" | "COPY" | "REFUSED";
export type PlannedFile = { path: string; state: FileState; same_as: string | null; code: string | null; document_id: string | null; removed_before: boolean; classification: Classification | null };
export type FolderPlan = { folder: string; known_folder: boolean; files: PlannedFile[]; counts: Record<FileState, number>; gone: { path: string; document_id: string }[] };
export type Originals = { keep: boolean; files: number; bytes: number; limit_bytes: number; changed_by: string | null; changed_at: string | null };
export type OldVersion = { document_id: string; title: string; version: number; file_name: string; imported_at: string; size_bytes: number };
export type OldVersions = { keep: number; older_than_days: number; removes: OldVersion[]; kept_named: OldVersion[]; kept_named_count: number; more: boolean; confirmation: string };
export type Unlinked = { id: string; title: string; file_name: string; versions: number; pages: number; stored_at: string; recorded_project_id: string | null };

export const planFolder = (auth: ControlAuth, project: string, folder: string, files: readonly ListedFile[], f?: Fetcher): Promise<{ plan: FolderPlan }> =>
  controlRequest(`${base(project)}/folder/plan`, auth, post({ folder, files }), f);
export const linkFolder = (auth: ControlAuth, project: string, folder: string, files: readonly ListedFile[], f?: Fetcher): Promise<{ linked: number }> =>
  controlRequest(`${base(project)}/folder/links`, auth, post({ folder, files }), f);

export function importFolderFile(auth: ControlAuth, project: string, folder: string, path: string, file: Blob, classification: Classification, sha256: string, f?: Fetcher): Promise<{ job: Job }> {
  const query = new URLSearchParams({ file_name: path.split("/").pop() ?? path, folder, folder_path: path, classification, sha256 });
  return controlRequest(`${base(project)}/imports?${query.toString()}`, auth, { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } }, f);
}
export const getJob = (auth: ControlAuth, project: string, job: string, f?: Fetcher): Promise<{ job: Job }> =>
  controlRequest(`${base(project)}/jobs/${id(job)}`, auth, {}, f);

export const getOriginals = (auth: ControlAuth, project: string, f?: Fetcher): Promise<{ originals: Originals }> => controlRequest(`${base(project)}/originals`, auth, {}, f);
export const keepOriginals = (auth: ControlAuth, project: string, keep: boolean, f?: Fetcher): Promise<{ originals: Originals }> => controlRequest(`${base(project)}/originals`, auth, post({ keep }), f);
export const deleteOriginals = (auth: ControlAuth, project: string, f?: Fetcher): Promise<{ deleted: { files: number; bytes: number } }> =>
  controlRequest(`${base(project)}/originals/delete`, auth, post({ confirm: true }), f);
export const originalFile = (auth: ControlAuth, project: string, document: string, version: number): Promise<ViewerFile> =>
  fetchFile(auth, `${base(project)}/documents/${id(document)}/versions/${version}/original`);

export const setReview = (auth: ControlAuth, project: string, document: string, day: string | null, f?: Fetcher): Promise<{ document: KnowledgeDocument }> =>
  controlRequest(`${base(project)}/documents/${id(document)}/review`, auth, post({ review_on: day }), f);

export const previewOldVersions = (auth: ControlAuth, project: string, keep: number, days: number, f?: Fetcher): Promise<{ preview: OldVersions }> =>
  controlRequest(`${base(project)}/versions/cleanup?keep=${keep}&older_than_days=${days}`, auth, {}, f);
export const removeOldVersions = (auth: ControlAuth, project: string, seen: OldVersions, f?: Fetcher): Promise<{ removed: { versions: number; documents: number } }> =>
  controlRequest(`${base(project)}/versions/cleanup`, auth, post({ confirm: true, keep: seen.keep, older_than_days: seen.older_than_days, confirmation: seen.confirmation }), f);

export const listUnlinked = (auth: ControlAuth, f?: Fetcher): Promise<{ documents: Unlinked[]; total: number }> => controlRequest("/control/knowledge/unlinked", auth, {}, f);
export const linkDocument = (auth: ControlAuth, project: string, document: string, classification: Classification, f?: Fetcher): Promise<{ document_id: string }> =>
  controlRequest(`${base(project)}/unlinked/${id(document)}/link`, auth, post({ classification }), f);
