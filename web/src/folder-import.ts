// SPDX-License-Identifier: AGPL-3.0-only
// A folder chosen in the browser: which files it has, their digests, and sending the ones that are missing, a few at a time.
// The browser gives the files of the folder once; nothing is watched. After an interruption the same folder is chosen
// again, and the comparison finds what is still missing.
import type { ControlAuth } from "./control-auth";
import { sha256Of } from "./files";
import { HttpError } from "./http";
import { isSessionLost } from "./identity";
import type { Job, KnowledgeFormat } from "./knowledge-api";
import { getJob, importFolderFile, type ListedFile, type PlannedFile } from "./knowledge-library-api";
import { isLower, isOpen, refusedFile } from "./knowledge-view";
import type { Classification } from "./providers-api";

export const MAX_FILES = 2000;
export const MAX_TOTAL_BYTES = 4096 * 1024 * 1024;
export const LANES = 4;
const NO_DIGEST = "0".repeat(64);  // of a file that is refused by its name or size, so it is not read
const WAIT_MS = 400;
const FULL_WAIT_MS = 3000;

export type FolderFile = { path: string; file: File };
export type Folder = { name: string; files: FolderFile[]; hidden: number };
export type FileResult = { path: string; state: "DONE" | "FAILED"; code: string | null; warnings: string[] };
/** ``stopped``: send nothing more. ``closed``: the page is gone, so nobody waits for results. */
export type Control = { stopped: () => boolean; closed: () => boolean };
type Target = { auth: ControlAuth; project: string; folder: string; levelOf: (path: string) => Classification; digestOf: (path: string) => string };
export type Transport = { send: typeof importFolderFile; look: typeof getJob; wait: (ms: number) => Promise<void> };

const REAL: Transport = { send: importFolderFile, look: getJob, wait: (ms) => new Promise((done) => { setTimeout(done, ms); }) };

/** ``webkitRelativePath`` is ``chosen folder/sub/name``. Hidden files (.git, .obsidian) are counted and left out. */
export function chosenFolder(files: readonly File[]): Folder | null {
  if (!files.length) return null;
  const name = files[0].webkitRelativePath.split("/")[0];
  const all = files.map((file) => ({ path: file.webkitRelativePath.split("/").slice(1).join("/").normalize("NFC"), file }));
  const shown = all.filter((item) => item.path && !item.path.split("/").some((part) => part.startsWith(".")));
  return { name, files: shown.sort((a, b) => (a.path < b.path ? -1 : 1)), hidden: all.length - shown.length };
}

export function tooLarge(folder: Folder): boolean {
  return folder.files.length > MAX_FILES || folder.files.reduce((sum, item) => sum + item.file.size, 0) > MAX_TOTAL_BYTES;
}

export async function listed(files: readonly FolderFile[], formats: KnowledgeFormat[], progress: (done: number) => void): Promise<ListedFile[]> {
  const found: ListedFile[] = [];
  for (const { path, file } of files) {
    const sha256 = refusedFile(file, formats) ? NO_DIGEST : await sha256Of(new Uint8Array(await file.arrayBuffer()));
    found.push({ path, size: file.size, sha256 });
    progress(found.length);
  }
  return found;
}

/** Changed files whose document has a lower level than the chosen one. The person decides, because the level says where a text may go. */
export type LowerChoice = "RAISE" | "KEEP";
export const lowerFiles = (files: readonly PlannedFile[], level: Classification): PlannedFile[] =>
  files.filter((item) => item.state === "CHANGED" && item.classification !== null && isLower(item.classification, level));

/** The level to send with each file: the chosen one, or the document's own where the person keeps it. */
export function levelOf(lower: readonly PlannedFile[], level: Classification, choice: LowerChoice | null): (path: string) => Classification {
  const kept = new Map(choice === "KEEP" ? lower.map((item) => [item.path, item.classification]) : []);
  return (path) => kept.get(path) ?? level;
}

/** A failure that is about the connection or the sign-in, not about this file: everything stops and can go on later. */
function stops(error: unknown): boolean {
  return isSessionLost(error) || !(error instanceof HttpError) || error.status === 0 || error.status >= 500 || error.status === 401 || error.status === 403;
}

/** The bytes are read before the request. A browser refuses a chosen file that changed since, and during an upload that looks like a lost connection. */
async function currentBytes(file: File): Promise<Blob | null> {
  try {
    return new Blob([await file.arrayBuffer()]);
  } catch {
    return null;
  }
}

async function one(target: Target, item: FolderFile, transport: Transport, control: Control): Promise<FileResult | null> {
  const bytes = await currentBytes(item.file);
  if (!bytes) return { path: item.path, state: "FAILED", code: "KNOWLEDGE_FILE_CHANGED", warnings: [] };
  let job: Job | null = null;
  while (!job) {
    if (control.stopped()) return null;
    try {
      job = (await transport.send(target.auth, target.project, target.folder, item.path, bytes, target.levelOf(item.path), target.digestOf(item.path))).job;
    } catch (error) {
      if (!(error instanceof HttpError)) throw error;
      if (error.code === "KNOWLEDGE_QUEUE_FULL") await transport.wait(FULL_WAIT_MS);
      else if (stops(error)) throw error;
      else return { path: item.path, state: "FAILED", code: error.code, warnings: [] };
    }
  }
  while (isOpen(job)) {
    await transport.wait(WAIT_MS);
    if (control.closed()) return null;
    job = (await transport.look(target.auth, target.project, job.id)).job;
  }
  return { path: item.path, state: job.status === "SUCCEEDED" ? "DONE" : "FAILED", code: job.error_code, warnings: job.warnings };
}

/** Sends the files in ``LANES`` lanes. Rejects with the failure that stopped it. What the server has accepted is followed to its end. */
export async function sendFiles(target: Target, files: readonly FolderFile[], onResult: (result: FileResult) => void, control: Control, transport: Transport = REAL): Promise<void> {
  const waiting = [...files];
  let failure: { error: unknown } | null = null;
  const lane = async (): Promise<void> => {
    for (let item = waiting.shift(); item && !failure && !control.stopped(); item = waiting.shift()) {
      try {
        const result = await one(target, item, transport, { ...control, stopped: () => control.stopped() || failure !== null });
        if (result) onResult(result);
      } catch (error) {
        failure ??= { error };
      }
    }
  };
  await Promise.all(Array.from({ length: LANES }, lane));
  const found = failure as { error: unknown } | null;
  if (found) throw found.error;
}
