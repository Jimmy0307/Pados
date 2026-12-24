// SPDX-License-Identifier: AGPL-3.0-only
// Installing the model behind search by meaning, and measuring, registering and revoking a local model. A page names what
// the server itself offered; it never sends a path or an address. No call here authorizes a model.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";

type Fetcher = typeof fetch | undefined;
const EMBEDDING = "/control/embedding-model";
const MEASUREMENTS = "/control/model-measurements";
const post = (body: unknown = {}): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export type WorkState = "RUNNING" | "DONE" | "CANCELLED" | "FAILED" | "INTERRUPTED";
export type InstallPart = { kind: string; name: string; version: string; license: string; source: string; bytes: number; sha256: string };
export type InstallOffer = {
  offer_id: string; model: string; download_bytes: number; unfinished_bytes: number; installed_bytes: number; parts: InstallPart[];
  disk: { needed_bytes: number; free_bytes: number | null; enough: boolean | null };
};
export type Installation = { model: string; state: WorkState; code: string | null; file: string | null; done_bytes: number; size_bytes: number; updated_at: string };
export type EmbeddingModel = { state: string; offer: InstallOffer | null; install: Installation | null };

export const readEmbeddingModel = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ embedding: EmbeddingModel }>(EMBEDDING, auth, {}, f);
export const installEmbeddingModel = (auth: ControlAuth, offerId: string, f?: Fetcher) =>
  controlRequest<{ install: Installation }>(`${EMBEDDING}/install`, auth, post({ offer_id: offerId, accept_licenses: true }), f);
export const cancelEmbeddingInstall = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ install: Installation }>(`${EMBEDDING}/cancel`, auth, post(), f);

export type Measurement = {
  provider_id: string; model: string; state: WorkState; stopping: boolean; phase: string | null; phases_done: number; phases: number;
  answers: number; code: string | null; profile_id: string | null; started_at: string; updated_at: string;
};
/** ``earlier_permission``: for how many projects the model was authorized before, or ``ALL``. */
export type Registered = { model_ref: string; earlier_permission: string; add_to_env: string[] };

export const readMeasurement = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ measurement: Measurement | null; unfinished_folders?: string[] }>(MEASUREMENTS, auth, {}, f);
export const startMeasurement = (auth: ControlAuth, providerId: string, model: string, f?: Fetcher) =>
  controlRequest<{ measurement: Measurement }>(MEASUREMENTS, auth, post({ provider_id: providerId, model }), f);
export const cancelMeasurement = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ measurement: Measurement }>(`${MEASUREMENTS}/cancel`, auth, post(), f);
export const registerMeasurement = (auth: ControlAuth, profileId: string, confirmedPermission: string, f?: Fetcher) =>
  controlRequest<{ registered: Registered }>(`${MEASUREMENTS}/register`, auth, post({ profile_id: profileId, confirmed_permission: confirmedPermission }), f);
export const revokeModel = (auth: ControlAuth, modelRef: string, f?: Fetcher) =>
  controlRequest<{ revoked: { model_ref: string; registrations_changed: number } }>("/control/models/revoke", auth, post({ model_ref: modelRef }), f);
