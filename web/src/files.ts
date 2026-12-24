// SPDX-License-Identifier: AGPL-3.0-only
// Files that the viewer shows: how one is fetched, what may be shown in the page, and how a table is read. The kind comes
// from the media type that PADOS sends (a closed list), never from the content.
import { authorizedInit, type ControlAuth } from "./control-auth";
import { HttpError, newRequestId, REQUEST_ID_HEADER } from "./http";
import { isLocalPage } from "./local-page";

export type ViewerFile = { name: string; mediaType: string; sha256: string; data: Uint8Array<ArrayBuffer>; sourceSha256?: string };
export type FileKind = "text" | "markdown" | "json" | "csv" | "image" | "pdf" | "other";
export type CsvTable = { rows: string[][]; cut: boolean };

/** What is shown at most; the download always has the whole file. */
export const SHOWN_CHARACTERS = 200_000;
export const SHOWN_ROWS = 500;
const DOWNLOAD_TIMEOUT_MS = 60_000;
const IMAGES: ReadonlySet<string> = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);
const KINDS: Readonly<Record<string, FileKind>> = {
  "text/plain": "text", "text/markdown": "markdown", "application/json": "json", "text/csv": "csv", "application/pdf": "pdf",
};

export function fileKind(mediaType: string): FileKind {
  const type = mediaType.split(";")[0].trim().toLowerCase();
  return IMAGES.has(type) ? "image" : Object.hasOwn(KINDS, type) ? KINDS[type] : "other";
}

export function textFile(name: string, content: string, sha256: string): ViewerFile {
  return { name, mediaType: "text/markdown", sha256, data: new TextEncoder().encode(content) };
}

/** RFC 4180: commas, quoted fields with commas, line ends and doubled quotes. Stops after ``limit`` rows. */
export function parseCsv(text: string, limit: number = SHOWN_ROWS): CsvTable {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let at = 0; at < text.length; at += 1) {
    const char = text[at];
    if (quoted) {
      if (char !== '"') field += char;
      else if (text[at + 1] === '"') { field += '"'; at += 1; }
      else quoted = false;
    } else if (char === '"' && field === "") quoted = true;
    else if (char === ",") { row = [...row, field]; field = ""; }
    else if (char === "\n" || char === "\r") {
      if (char === "\r" && text[at + 1] === "\n") at += 1;
      rows.push([...row, field]);
      row = [];
      field = "";
      if (rows.length >= limit) return { rows, cut: at + 1 < text.length };
    } else field += char;
  }
  if (field !== "" || row.length > 0) rows.push([...row, field]);
  return { rows, cut: false };
}

/** JSON with indents, or the text as it is when it is not valid JSON. */
export function prettyJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

/** The name in Content-Disposition (RFC 6266 ``filename*``), without any path. */
export function attachmentName(header: string | null): string {
  const encoded = /filename\*=UTF-8\'\'([^;]+)/i.exec(header ?? "")?.[1];
  const plain = /filename="([^"]*)"/i.exec(header ?? "")?.[1];
  let name = plain ?? "";
  try {
    if (encoded) name = decodeURIComponent(encoded);
  } catch {
    name = plain ?? "";
  }
  return name.split(/[\\/]/).pop() || "file";
}

export async function sha256Of(data: Uint8Array<ArrayBuffer>): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/**
 * An SVG chart that a kind of work made, as the source of an <img>, where no script runs. A data: address has no origin,
 * so nothing inside could act as this page. SVG from anywhere else stays a download (``fileKind``).
 */
export function chartAddress(data: Uint8Array<ArrayBuffer>): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new TextDecoder().decode(data))}`;
}

type Refusal = { detail?: unknown; error?: { code?: string; request_id?: string } };

function refusalOf(response: Response, body: Refusal, requestId: string): HttpError {
  const detail = typeof body.detail === "object" && body.detail !== null ? (body.detail as { code?: string }).code : body.detail;
  const code = body.error?.code ?? (typeof detail === "string" ? detail : `HTTP_${response.status}`);
  return new HttpError("SERVER_ERROR", response.status, code, body.error?.request_id ?? requestId, false, "NO", body.detail);
}

/** One file from an authenticated route of this server. Nothing is kept in the browser's cache or storage. */
export async function fetchFile(auth: ControlAuth, url: string, fetcher: typeof fetch = (input, init) => fetch(input, init)): Promise<ViewerFile> {
  // As for every control call: a copy of this page on another host must never carry the token or session anywhere.
  if (!isLocalPage()) throw new Error("CONTROL_TOKEN_LOCAL_ONLY: open the console on this computer (127.0.0.1)");
  const requestId = newRequestId();
  const init = authorizedInit(auth, { headers: { Accept: "*/*", [REQUEST_ID_HEADER]: requestId } });
  let response: Response;
  let data: Uint8Array<ArrayBuffer>;
  try {
    response = await fetcher(url, { ...init, cache: "no-store", signal: AbortSignal.timeout(DOWNLOAD_TIMEOUT_MS) });
    if (!response.ok) throw refusalOf(response, await response.json().catch(() => ({})) as Refusal, requestId);
    data = new Uint8Array(await response.arrayBuffer());
  } catch (error) {
    if (error instanceof HttpError) throw error;
    const outcome = error instanceof DOMException && error.name === "TimeoutError" ? "REQUEST_TIMEOUT" : "NETWORK_ERROR";
    throw new HttpError(outcome, 0, outcome, requestId, true, "NO");
  }
  return { name: attachmentName(response.headers.get("Content-Disposition")), mediaType: response.headers.get("Content-Type") ?? "",
    sha256: response.headers.get("X-PADOS-SHA256") ?? "", sourceSha256: response.headers.get("X-PADOS-SOURCE-SHA256") ?? undefined, data };
}

export const artifactFile = (auth: ControlAuth, jobId: string, type: string, sha256: string): Promise<ViewerFile> =>
  fetchFile(auth, `/control/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(type)}/file?sha256=${encodeURIComponent(sha256)}`);

/** A file that a run made; the server checks its digest before it sends it. */
export const outputFile = (auth: ControlAuth, jobId: string, name: string): Promise<ViewerFile> =>
  fetchFile(auth, `/control/jobs/${encodeURIComponent(jobId)}/outputs/${encodeURIComponent(name)}`);

export const stagedPdf = (auth: ControlAuth, projectId: string, batchId: string, path: string): Promise<ViewerFile> =>
  fetchFile(auth, `/api/corpus/batches/${encodeURIComponent(batchId)}/file?${new URLSearchParams({ project_id: projectId, path }).toString()}`);
