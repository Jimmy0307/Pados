// SPDX-License-Identifier: AGPL-3.0-only
// The calls behind spending limits, exclusive mode, the model suggestion, the cloud offer and the cloud provider form.
// The server decides each of them again; an amount is always text, so that no digit of it is rounded here.
import type { MadeBy } from "./pictures-api";
import type { ChatMessage, ContextMode } from "./chat-api";
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { Provider } from "./providers-api";
import type { Capacity } from "./runtime-api";

type Fetcher = typeof fetch | undefined;
const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });
const id = (value: string) => encodeURIComponent(value);

export type SpendingRow = {
  provider_id: string; currency: string; measured: string; estimated: string; unknown: string; held: string; used: string;
  limit: string | null; left: string | null;
};
export type Spending = { month: string; providers: { provider_id: string; name: string }[]; spending: SpendingRow[] };
export type SpendingLimit = { provider_id: string; currency: string; amount: string };

export const readSpending = (auth: ControlAuth, f?: Fetcher) => controlRequest<Spending>("/control/spending-limits", auth, {}, f);
export const saveLimit = (auth: ControlAuth, limit: SpendingLimit, f?: Fetcher) =>
  controlRequest<Spending>("/control/spending-limits", auth, json("PUT", limit), f);
export const removeLimit = (auth: ControlAuth, providerId: string, f?: Fetcher) =>
  controlRequest<Spending>(`/control/spending-limits?provider_id=${id(providerId)}`, auth, { method: "DELETE" }, f);

/** The limit a form describes, or null when the server would refuse it. Zero is a limit: it stops every call. */
export function limitFrom(form: { provider: string; currency: string; amount: string }): SpendingLimit | null {
  const currency = form.currency.trim().toUpperCase();
  const amount = form.amount.trim();
  if (!form.provider || !/^[A-Z]{3}$/.test(currency) || !/^\d{1,9}(\.\d{1,6})?$/.test(amount)) return null;
  return { provider_id: form.provider, currency, amount };
}

export type ExclusiveState = "IDLE" | "STARTING" | "RUNNING" | "ENDING" | "NEEDS_RESTORE" | "UNREADABLE";
export type PausedProgram = { name: string; outcome: string };
export type Placement = { place: string; reason: string; layers_on_card: number | null; layers: number | null; card_mib: number | null; host_mib: number | null };
export type ServerDevices = { names: string[] | null; part: string | null };
export type ExclusiveStatus = {
  state: ExclusiveState; commands: { plan: string; status: string; restore: string };
  session: { started_at: string; model: string | null; endpoint: string | null; context_tokens: number | null; paused: PausedProgram[]; placement?: Placement | null } | null;
  last_receipt: { started_at: string | null; finished_at: string | null; failure: string | null; paused: PausedProgram[]; placement?: Placement | null } | null;
};
export type MemoryEstimate = { parts: number; model_mib: number; gpu_share_mib: number; ram_needed_mib: number; ram_available_mib: number; fits: boolean };
export type ExclusiveCheck = {
  plan_id: string; ready: boolean; refusals: string[]; resources: Capacity["resources"]; memory: MemoryEstimate | null; devices?: ServerDevices;
  will_pause: { name: string; rss_mib: number }[]; ai_runtimes: { name: string; processes: number; rss_mib: number }[];
  other_programs: { processes: number; rss_mib: number }; command: string | null;
};
export type ExclusivePreflight = {
  config_file: string; code: string | null; check: ExclusiveCheck | null;
  configuration: { model: string; runtime: string; context_tokens: number; allowlisted_programs: number; unload_ollama: boolean;
    min_available_ram_mib: number; min_free_vram_mib: number; ram_margin_mib: number; accept_paging: boolean } | null;
};
export const readExclusive = (auth: ControlAuth, f?: Fetcher) => controlRequest<ExclusiveStatus>("/control/exclusive-inference", auth, {}, f);
export const checkExclusive = (auth: ControlAuth, f?: Fetcher) => controlRequest<ExclusivePreflight>("/control/exclusive-inference/preflight", auth, {}, f);

export const TASKS = ["QUESTION", "SUMMARY", "EXTRACTION", "REASONING", "CODE"] as const;
export type Task = (typeof TASKS)[number];
export type ConsideredModel = {
  provider_id: string; model: string; model_ref: string; success_floor: number | null; first_token_seconds: number | null;
  loaded: boolean; fits_free_memory: boolean; context_room: number; reasons: string[]; resource_reasons: string[]; memory_basis?: string;
};
export type Suggestion = {
  task: Task; suggested: ConsideredModel | null; considered: ConsideredModel[]; resources: Capacity["resources"];
  refused: { provider_id: string; model: string; code: string }[]; advice: { tier: string; reason: string; thin_evidence: boolean };
};
export const suggestModel = (auth: ControlAuth, projectId: string, task: Task, tokens: number, f?: Fetcher) =>
  controlRequest<Suggestion>(`/control/chat/model-suggestion?project_id=${id(projectId)}&task=${task}&context_tokens=${tokens}`, auth, {}, f);

export type CloudRequest = { question: string; message_id: string | null; mode: ContextMode; documents: string[]; knowledge_documents: string[]; pictures: string[]; task: Task | null };
export type CloudOffer = {
  offer_id: string; provider_id: string; provider_name: string; model: string; destination: string;
  leaves: { earlier_turns: number; summary: boolean; estimated_tokens: number; documents: string[]; left_out: number;
    pictures?: { id: string; name: string; width: number; height: number; made_by?: MadeBy | null }[] };
  classification: { project: string; highest_that_may_leave: string; permitted: boolean };
  cost: { basis: "ESTIMATED" | "UNKNOWN"; currency: string | null; likely: string | null; most: string | null; used: string | null;
    limit: string | null; limit_currency: string | null; month: string; refusal: string | null };
};
export type CloudOffers = { offers: CloudOffer[]; reasons: string[]; refusal: string | null; local: { model: string; code: string }[]; classification: string };
export const cloudOffers = (auth: ControlAuth, conversationId: string, request: CloudRequest, f?: Fetcher) =>
  controlRequest<CloudOffers>(`/control/chat/conversations/${id(conversationId)}/cloud-offer`, auth, json("POST", request), f);
export const approveCloud = (auth: ControlAuth, conversationId: string, request: CloudRequest, offerId: string, key: string, f?: Fetcher) =>
  controlRequest<{ message: ChatMessage }>(`/control/chat/conversations/${id(conversationId)}/cloud-approval`, auth,
    json("POST", { ...request, offer_id: offerId, idempotency_key: key }), f);

export type CloudApi = {
  provider_id: string; display_name: string; base_url: string; auth_env: string; context_tokens: number; max_output_tokens: number;
  output_field: "max_tokens" | "max_completion_tokens"; send_temperature: boolean; max_classification: "PUBLIC" | "INTERNAL";
};
export const createCloudApi = (auth: ControlAuth, api: CloudApi, revision: number, f?: Fetcher) =>
  controlRequest<{ provider: Provider; setup_revision: number }>("/control/provider-templates/openai-compatible", auth,
    json("POST", { ...api, project_ids: ["*"], expected_revision: revision }), f);
