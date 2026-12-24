// SPDX-License-Identifier: AGPL-3.0-only
// Downloads of models: what a publisher offers, the running and finished downloads, and the command for the terminal.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";

type Fetcher = typeof fetch | undefined;
const ROOT = "/control/model-downloads";
const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export type Wanted = { model: string } | { url: string; sha256: string | null };
export type DownloadOffer = {
  offer_id: string; kind: "OLLAMA" | "GGUF_FILE"; name: string; source: string; digest: string;
  digest_basis: "GIVEN_BY_THE_PERSON" | "STATED_BY_THE_PUBLISHER" | "REGISTRY_MANIFEST"; size_bytes: number; licence: string | null;
  licence_text: string | null; has_projector: boolean | null; files: number;
  /** ``enough`` is null when Ollama keeps its models in a folder that PADOS does not find. */
  disk: { needed_bytes: number; free_bytes: number | null; spare_bytes: number; enough: boolean | null };
};
export type Download = {
  id: string; kind: DownloadOffer["kind"]; name: string; digest: string; licence: string | null; size_bytes: number; done_bytes: number;
  state: "RUNNING" | "DONE" | "CANCELLED" | "FAILED" | "INTERRUPTED"; code: string | null; source: string; updated_at: string;
};

export const listDownloads = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ downloads: Download[] }>(ROOT, auth, {}, f);
export const offerDownload = (auth: ControlAuth, wanted: Wanted, f?: Fetcher) => controlRequest<{ offer: DownloadOffer }>(`${ROOT}/offer`, auth, post(wanted), f);
export const startDownload = (auth: ControlAuth, wanted: Wanted, offerId: string, f?: Fetcher) =>
  controlRequest<{ download: Download }>(ROOT, auth, post({ ...wanted, offer_id: offerId }), f);
export const cancelDownload = (auth: ControlAuth, downloadId: string, f?: Fetcher) =>
  controlRequest<{ download: Download }>(`${ROOT}/${encodeURIComponent(downloadId)}/cancel`, auth, { method: "POST" }, f);

/** An https address is a GGUF file, anything else the name of an Ollama model. */
export function wantedFrom(source: string, sha256: string): Wanted | null {
  const text = source.trim();
  if (!text) return null;
  return /^https?:/i.test(text) ? { url: text, sha256: sha256.trim() || null } : { model: text };
}

const PLAIN = /^[A-Za-z0-9._:/+-]+$/;

/** The same download at the terminal, or null when the text does not belong in a command line. */
export function pullCommand(wanted: Wanted | null): string | null {
  if (!wanted) return null;
  const source = "model" in wanted ? wanted.model : wanted.url;
  const sha = "url" in wanted ? wanted.sha256 : null;
  if (!PLAIN.test(source) || (sha !== null && !PLAIN.test(sha))) return null;
  return `pados model pull ${source}${sha ? ` --sha256 ${sha}` : ""}`;
}
