// SPDX-License-Identifier: AGPL-3.0-only
// Models, capacity, usage and prices: the read calls and the few control-token writes of the AI runtime plane.
import type { Basis } from "./chat-api";
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { Sight } from "./pictures-api";
import type { ProviderModel, RegistrationRow } from "./providers-api";

type Fetcher = typeof fetch | undefined;
const id = (value: string) => encodeURIComponent(value);

export type ModelStep = "MEASURE" | "REGISTER" | "AUTHORIZE" | "READY" | "BLOCKED";
/** `basis` says what kind of number `mib` is; WHOLE_CARD is an old measurement with the memory of other programs in it. */
export type ModelMemory = { mib: number; basis: "OWN_MEMORY" | "OWN_MEMORY_RANGE" | "PROCESSOR_ONLY" | "WHOLE_CARD"; at_least_mib: number | null; measure_again: boolean; command: string | null };
export type ModelRow = ProviderModel & {
  provider_id: string; provider_kind: string; provider_name: string; identity: string; checked_at: string | null; pictures?: Sight; memory?: ModelMemory | null;
  next: { step: ModelStep; command: string | null; code: string | null; profile_id?: string; earlier_permission?: string | null; earlier_permission_id?: string | null };
};
export type RuntimeStatus = { managed: boolean; state: "RUNNING" | "STARTING" | "STOPPED" | null; started_at: number | null; model: string | null };
export type ModelsOverview = { models: ModelRow[]; runtimes: Record<string, RuntimeStatus>; authorizations: { status: string; registrations: RegistrationRow[] } };
export type WorkerSummary = { worker_type: string; availability: string; version: string | null; reason: string };
/** A program that only the development factory runs. */
export type DevelopmentProgram = WorkerSummary & { display_name: string; used_by: "DEVELOPMENT_FACTORY" };
export type Ticket = { ticket_id: string; provider_id: string; model: string; purpose: string; gpu: string | null; state: "ACTIVE" | "WAITING"; queued_at: number; exclusive: boolean };
export type Capacity = {
  limits: { per_gpu: number; queue_length: number; wait_seconds: number }; exclusive_session: boolean; tickets: Ticket[];
  resources: { ram_total_mib: number; ram_available_mib: number; vram_total_mib: number | null; vram_free_mib: number | null; gpu_utilization_percent: number | null };
};
export type UsageTotal = {
  provider_id?: string; model_name?: string; project_id?: string | null; name?: string | null; calls: number; succeeded: number;
  input_tokens: number | null; output_tokens: number | null; duration_ms: number | null; unknown_calls: number; unpriced_calls: number;
  tokens_basis: Basis; costs: { currency: string; cost: string; basis: Basis }[];
};
export type UsageCall = {
  id: string; recorded_at: string; provider_id: string; model_name: string; purpose: string; outcome: string; error_code: string | null;
  input_tokens: number | null; input_basis: Basis; output_tokens: number | null; output_basis: Basis; duration_ms: number | null;
  cost: string | null; currency: string | null; cost_basis: Basis;
};
export type Usage = { days: number; by_model: UsageTotal[]; by_project: UsageTotal[]; recent: UsageCall[] };
export type Price = { provider_id: string; model_name: string; currency: string; input_per_million: number | string; output_per_million: number | string };

export const listModels = (auth: ControlAuth, f?: Fetcher) => controlRequest<ModelsOverview>("/control/models", auth, {}, f);
export const listWorkers = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ workers: WorkerSummary[]; development_programs: DevelopmentProgram[] }>("/control/workers", auth, {}, f);
export const switchRuntime = (auth: ControlAuth, providerId: string, verb: "start" | "stop", f?: Fetcher) =>
  controlRequest<{ runtime: RuntimeStatus }>(`/control/providers/${id(providerId)}/${verb}`, auth, { method: "POST" }, f);
export const readCapacity = (auth: ControlAuth, f?: Fetcher) => controlRequest<Capacity>("/control/model-capacity", auth, {}, f);
export const readUsage = (auth: ControlAuth, days: number, f?: Fetcher) => controlRequest<Usage>(`/control/model-usage?days=${days}`, auth, {}, f);
export const listPrices = (auth: ControlAuth, f?: Fetcher) => controlRequest<{ prices: Price[] }>("/control/model-prices", auth, {}, f);
export const savePrice = (auth: ControlAuth, price: Price, f?: Fetcher) =>
  controlRequest<{ prices: Price[] }>("/control/model-prices", auth, { method: "PUT", body: JSON.stringify(price) }, f);
export const removePrice = (auth: ControlAuth, price: Price, f?: Fetcher) =>
  controlRequest<{ prices: Price[] }>(`/control/model-prices?provider_id=${id(price.provider_id)}&model_name=${id(price.model_name)}`, auth, { method: "DELETE" }, f);

/** The price a form describes, or null when the server would refuse it. Nothing is filled in for the owner. */
export function priceFrom(form: { provider: string; model: string; currency: string; input: string; output: string }): Price | null {
  const amount = /^\d{1,7}(\.\d{1,6})?$/;
  const currency = form.currency.trim().toUpperCase();
  if (!form.provider.trim() || !form.model.trim() || !/^[A-Z]{3}$/.test(currency)) return null;
  if (!amount.test(form.input.trim()) || !amount.test(form.output.trim())) return null;
  return { provider_id: form.provider.trim(), model_name: form.model.trim(), currency, input_per_million: form.input.trim(), output_per_million: form.output.trim() };
}
