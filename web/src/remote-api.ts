// SPDX-License-Identifier: AGPL-3.0-only
/** Remote Operations client. Sends intents, reads projections. Holds no context. */

import { actionKey, createSingleFlight, HttpError, requestJson, type RequestOutcome } from "./http";
import { hasMessage, type Translate } from "./i18n";
export type Bucket = "WAITING_APPROVAL" | "FAILED" | "STOPPED" | "RUNNING" | "COMPLETED" | "CANCELLED";
/** What the console may ask of a run. There is no resume: a stopped run goes on at the home computer only. */
export type RunAction = "pause" | "cancel";
/** Project id to its name, for the projects of this actor. */
export type ProjectNames = Readonly<Record<string, string | null>>;  // null: the level of the project keeps the name at home

export interface RemoteRun {
  run_id: string;
  project_id: string;
  goal?: string | null;
  status?: string | null;
  progress_status?: string | null;
  semantic_commit_status?: string | null;
  human_action_required?: boolean | null;
  started_at?: string | null;
  finished_at?: string | null;
  approval_ref?: string | null;
  /** The actions the Home Base accepts from this actor now. */
  controls?: RunAction[];
  bucket: Bucket;
}

export interface AttentionProjection {
  needs_attention: RemoteRun[];
  running: RemoteRun[];
  waiting_approval: RemoteRun[];
  failed: RemoteRun[];
  stopped?: RemoteRun[];
  completed: RemoteRun[];
  cancelled?: RemoteRun[];
  project_names?: ProjectNames;
  projection: string;
}

export type NotificationKind = "APPROVAL_REQUIRED" | "JOB_FAILED" | "JOB_COMPLETED" | "JOB_STOPPED" | "UPLOAD_QUARANTINED";
export interface RemoteNotification {
  notification_id: string;
  kind: NotificationKind;
  project_id: string;
  subject_id: string;
  detail: { title?: string | null };
  created_at: string;
}

/** What is newer than the last look. ``seen`` is a time, never an id, project or title. */
export function unseen(items: RemoteNotification[], seen: string): RemoteNotification[] {
  return items.filter((item) => item.created_at > seen);
}

/** One job of a sent task, as it is stored. ``step`` is null when the level of the project keeps its title at home. */
export interface RemoteJob {
  job_id: string;
  step: string | null;
  worker_id: string;
  worker_type: string;
  capability: string;
  status: string;
  error_code: string | null;
  queued_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface RemoteTaskProjection {
  request_id: string;
  task_id: string;
  project_id: string;
  /** The words that were sent; null when the level of the project keeps them at home. */
  original_intent: string | null;
  classification: string;
  priority: "LOW" | "NORMAL" | "HIGH";
  deadline: string | null;
  created_at: string;
  /** Where the task stands: DRAFT, WAITING_APPROVAL, the status of its run, RESULT_WAITING, RESULT_ACCEPTED, … */
  stage: string;
  work_kind: { id: string; label: { en: string; "zh-TW": string } } | null;
  run_id: string | null;
  assignments: RemoteJob[];
  /** Names and digests of the files a job made. Their content stays at the home computer. */
  artifacts: { name: string | null; sha256: string }[];
  receipts: { receipt_id: string }[];
  /** There are more jobs, files or receipts than are listed. */
  more_not_listed?: boolean;
}

export interface WorkMapProjection {
  projects: string[];
  project_names?: ProjectNames;
  tasks: RemoteTaskProjection[];
  runs: RemoteRun[];
  projection: string;
  semantic_authority: string;
}

export interface RemoteNode {
  node_id: string;
  node_name?: string | null;
  state: string;
  stale: boolean;
  authorized: boolean;
}

export interface RemoteNodes {
  status: string;
  nodes: RemoteNode[];
  model_endpoints_exposed: false;
}

export interface IntentOutcome {
  intent_id: string;
  outcome: string;
  run_id?: string;
  ledger_entry_hash: string;
}

export interface RemoteSignIn {
  actor: string;
  proof: string;
}

/** Server-derived binding the human is approving (shown next to the authenticator prompt). */
export interface StepUpBinding {
  action: "APPROVE" | "REJECT";
  project_id: string;
  task_id: string;
  goal_id: string | null;
  candidate_id: string;
  candidate_digest: string;
  classification: string;
  expected_scope_version: number;
  kind: string;
}

export interface StepUpChallenge {
  challenge_id: string;
  expires_at: string;
  binding_digest: string;
  binding: StepUpBinding;
  public_key: { challenge: string; rpId: string; timeout: number; userVerification: string;
    allowCredentials: { type: "public-key"; id: string }[] };
}

/** WebAuthn assertion fields (base64url), produced by the platform authenticator. */
export interface PresenceAssertion {
  credential_id: string;
  client_data_json: string;
  authenticator_data: string;
  signature: string;
  user_handle?: string;
}

export type PresenceAuthenticator = (options: StepUpChallenge["public_key"]) => Promise<PresenceAssertion>;
export type ConfirmBinding = (binding: StepUpBinding) => boolean | Promise<boolean>;

export function base64UrlToBytes(value: string): Uint8Array<ArrayBuffer> {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((value.length + 3) % 4);
  const raw = atob(padded);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let index = 0; index < raw.length; index += 1) out[index] = raw.charCodeAt(index);
  return out;
}

export function bytesToBase64Url(value: ArrayBuffer | Uint8Array): string {
  const bytes = value instanceof Uint8Array ? value : new Uint8Array(value);
  let raw = "";
  for (const byte of bytes) raw += String.fromCharCode(byte);
  return btoa(raw).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Browser WebAuthn: user verification is required; the private key never leaves the authenticator. */
export const browserAuthenticator: PresenceAuthenticator = async (options) => {
  if (typeof navigator === "undefined" || navigator.credentials === undefined || typeof PublicKeyCredential === "undefined") {
    throw new RemoteApiError(412, "WEBAUTHN_UNAVAILABLE");
  }
  const signed = await navigator.credentials.get({
    publicKey: {
      challenge: base64UrlToBytes(options.challenge),
      rpId: options.rpId,
      timeout: options.timeout,
      userVerification: "required",
      allowCredentials: options.allowCredentials.map((item) => ({ type: "public-key", id: base64UrlToBytes(item.id) })),
    },
  }) as PublicKeyCredential | null;
  if (!signed) throw new RemoteApiError(401, "WEBAUTHN_CANCELLED");
  const response = signed.response as AuthenticatorAssertionResponse;
  const assertion: PresenceAssertion = {
    credential_id: bytesToBase64Url(signed.rawId),
    client_data_json: bytesToBase64Url(response.clientDataJSON),
    authenticator_data: bytesToBase64Url(response.authenticatorData),
    signature: bytesToBase64Url(response.signature),
  };
  if (response.userHandle) assertion.user_handle = bytesToBase64Url(response.userHandle);
  return assertion;
};

/** The public description of a new key; ``key`` when the Home Base keeps it and waits for its confirmation. */
export type EnrolledDevice = { actor_id: string; descriptor: Record<string, unknown>; key?: { confirm_command?: string; check_code?: string } };

export class RemoteApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
    readonly requestId = "",
    readonly outcome: RequestOutcome = "SERVER_ERROR",
  ) {
    super(`${status} ${detail}`);
  }
}

/**
 * Whether a failed request means the Home Base was not reached (network loss or no answer in time). Since OP-007 such
 * failures also arrive as RemoteApiError, so the type alone no longer says whether the Home Base answered.
 */
export function homeBaseUnreachable(error: unknown): boolean {
  return !(error instanceof RemoteApiError) || error.outcome === "NETWORK_ERROR" || error.outcome === "REQUEST_TIMEOUT";
}

/** A write whose answer never came: it may have been applied, so it is neither a success nor a failure. */
export function answerLost(error: unknown): boolean {
  return error instanceof RemoteApiError && error.outcome === "WRITE_OUTCOME_UNKNOWN";
}

/** The outcomes that did what was asked. Every other outcome is said as what it is, never as a success. */
const DONE_OUTCOMES: ReadonlySet<string> = new Set(["SUBMITTED", "PAUSED", "CANCEL_COMPLETED", "COMMITTED", "REJECTED"]);
export const outcomeDone = (outcome: string): boolean => DONE_OUTCOMES.has(outcome);
export function outcomeText(outcome: string, t: Translate): string {
  const key = `remote.outcome.${outcome}`;
  return hasMessage(key) ? t(key) : t("remote.outcome.other", { code: outcome });
}

/**
 * What a remote operator is told about a failed request (OP-007): the outcome, what is safe to do next, the server's
 * code for a refusal, and the request id for support. Raw transport text never reaches the notice.
 */
export function describeRemoteFailure(error: unknown, t: Translate): string {
  if (!(error instanceof RemoteApiError)) return t("remote.failure.generic");
  const reference = error.requestId ? t("failure.reference", { id: error.requestId }) : "";
  const refusal = `remote.refusal.${error.detail}`;
  switch (error.outcome) {
    case "REQUEST_TIMEOUT":
      return `${t("remote.failure.timeout")}${reference}`;
    case "WRITE_OUTCOME_UNKNOWN":
      return `${t("remote.failure.writeUnknown")}${reference}`;
    case "SESSION_STALE":
      return `${t("remote.failure.sessionStale")}${reference}`;
    case "NETWORK_ERROR":
      return `${t("remote.failure.network")}${reference}`;
    default:
      return `${hasMessage(refusal) ? t(refusal) : t("remote.failure.refused", { code: error.detail || `HTTP ${error.status}` })}${reference}`;
  }
}

const PREFIX = "/remote/v1";

function newIntentId(): string {
  const bytes = new Uint8Array(12);
  globalThis.crypto.getRandomValues(bytes);
  return `ri-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

export class RemoteClient {
  // Wrapped so the browser fetch is never invoked with a foreign `this`.
  private readonly baseUrl: string;
  // Server-issued session handle: binding context for step-up, kept in memory only.
  private sessionHandle: string | null = null;
  // Duplicate-write protection scoped to this client: never shared with another sign-in or session.
  private readonly singleFlight = createSingleFlight();
  // A task whose answer was lost keeps its intent id: sent again unchanged, it is the same task and not a second one.
  private readonly unanswered = new Map<string, string>();

  constructor(
    private readonly signIn: RemoteSignIn,
    private readonly fetcher: typeof fetch = (input, init) => fetch(input, init),
    remoteEndpoint = "",
  ) {
    const value = remoteEndpoint.trim();
    if (!value) {
      this.baseUrl = "";
    } else {
      const parsed = new URL(value);
      const localHttp = parsed.protocol === "http:" && ["localhost", "127.0.0.1", "::1"].includes(parsed.hostname);
      if ((parsed.protocol !== "https:" && !localHttp) || parsed.username || parsed.href.includes("@") ||
          parsed.pathname !== "/" || parsed.search || parsed.hash) {
        throw new Error("REMOTE_ENDPOINT_INVALID");
      }
      this.baseUrl = parsed.origin;
    }
  }

  private async call<T>(path: string, init: RequestInit = {}): Promise<T> {
    const url = `${this.baseUrl}${PREFIX}${path}`;
    const send = () => requestJson<T>(url, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        "X-PADOS-Remote-Actor": this.signIn.actor,
        "X-PADOS-Remote-Proof": this.signIn.proof,
        ...(init.headers || {}),
      },
    }, { fetcher: this.fetcher }).catch((error: unknown) => {
      // OP-007: keep RemoteApiError for callers, with the request id and the distinct outcome.
      if (!(error instanceof HttpError)) throw error;
      const detail = typeof error.detail === "string" ? error.detail
        : error.detail !== undefined ? JSON.stringify(error.detail) : error.code;
      throw new RemoteApiError(error.status, detail, error.requestId, error.outcome);
    });
    const method = (init.method || "GET").toUpperCase();
    return method !== "GET" && typeof init.body === "string"
      ? this.singleFlight(actionKey(method, url, init.body), send) : send();
  }

  attention(): Promise<AttentionProjection> {
    return this.call("/attention");
  }

  async notifications(): Promise<RemoteNotification[]> {
    const answer = await this.call<{ notifications?: RemoteNotification[] }>("/notifications");
    return Array.isArray(answer.notifications) ? answer.notifications : [];  // an unexpected answer is no news, not a crash
  }

  workMap(): Promise<WorkMapProjection> {
    return this.call("/work-map");
  }

  connectivity(): Promise<ConnectivityProjection> {
    return this.call("/connectivity");
  }

  nodes(): Promise<RemoteNodes> {
    return this.call("/nodes");
  }

  /** START_TASK carries a short human message only; PADOS rebuilds context server-side. */
  async startTask(
    projectId: string,
    message: string,
    priority: "LOW" | "NORMAL" | "HIGH" = "NORMAL",
    deadline?: string,
  ): Promise<IntentOutcome> {
    const body: Record<string, unknown> = { project_id: projectId, intent_type: "START_TASK", human_message: message };
    if (priority !== "NORMAL") body.priority = priority;
    if (deadline) body.deadline = deadline;
    const key = JSON.stringify(body);
    const intent = this.unanswered.get(key) ?? newIntentId();
    this.unanswered.set(key, intent);
    try {
      const answer = await this.call<IntentOutcome>("/intents", { method: "POST", body: JSON.stringify({ intent_id: intent, ...body }) });
      this.unanswered.delete(key);
      return answer;
    } catch (error) {
      if (!answerLost(error)) this.unanswered.delete(key);
      throw error;
    }
  }

  private async session(): Promise<Record<string, string>> {
    if (!this.sessionHandle) {
      const opened = await this.call<{ session_handle: string }>("/sessions", { method: "POST" });
      this.sessionHandle = opened.session_handle;
    }
    return { "X-PADOS-Remote-Session": this.sessionHandle };
  }

  /**
   * A consequential decision needs a fresh, user-verified step-up for exactly this candidate:
   * server challenge -> authenticator (biometric / PIN) -> single-use proof -> decision intent.
   * The client chooses no binding field; the proof is used once and never stored.
   */
  async decide(
    run: RemoteRun,
    decision: "approve" | "reject",
    authenticator: PresenceAuthenticator = browserAuthenticator,
    confirm: ConfirmBinding = () => true,
  ): Promise<IntentOutcome> {
    if (!run.approval_ref) throw new RemoteApiError(409, "APPROVAL_REF_MISSING");
    const ref = encodeURIComponent(run.approval_ref);
    const headers = await this.session();
    const challenge = await this.call<StepUpChallenge>(`/approvals/${ref}/step-up`, {
      method: "POST", headers, body: JSON.stringify({ action: decision.toUpperCase() }),
    });
    if (challenge.binding.candidate_id !== run.run_id && challenge.binding.task_id !== run.run_id) {
      throw new RemoteApiError(409, "STEP_UP_BINDING_MISMATCH");
    }
    if (!(await confirm(challenge.binding))) throw new RemoteApiError(409, "STEP_UP_DECLINED");
    const assertion = await authenticator(challenge.public_key);
    const verified = await this.call<{ proof_ref: string }>(
      `/approvals/${ref}/step-up/${encodeURIComponent(challenge.challenge_id)}/verify`,
      { method: "POST", headers, body: JSON.stringify({ assertion }) },
    );
    return this.call(`/approvals/${ref}/${decision}`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        intent_id: newIntentId(), project_id: run.project_id, target_run_id: run.run_id,
        step_up_proof: verified.proof_ref,
      }),
    });
  }

  /** Register this device's authenticator: returns a public descriptor for the operator to enrol. */
  async presenceDescriptor(label: string): Promise<EnrolledDevice> {
    const options = await this.call<{ public_key: { challenge: string; rp: { id: string; name: string };
      user: { id: string; name: string; displayName: string }; pubKeyCredParams: { type: "public-key"; alg: number }[];
      timeout: number } }>("/presence/enrollment-options", { method: "POST" });
    const key = options.public_key;
    const created = await navigator.credentials.create({ publicKey: {
      challenge: base64UrlToBytes(key.challenge), rp: key.rp,
      user: { ...key.user, id: base64UrlToBytes(key.user.id) }, pubKeyCredParams: key.pubKeyCredParams,
      authenticatorSelection: { userVerification: "required", residentKey: "preferred" }, attestation: "none",
      timeout: key.timeout,
    } }) as PublicKeyCredential | null;
    if (!created) throw new RemoteApiError(401, "WEBAUTHN_CANCELLED");
    const response = created.response as AuthenticatorAttestationResponse;
    return this.call("/presence/enrollment-descriptor", { method: "POST", body: JSON.stringify({
      challenge: key.challenge, label,
      registration: { client_data_json: bytesToBase64Url(response.clientDataJSON),
        attestation_object: bytesToBase64Url(response.attestationObject) } }) });
  }

  control(run: RemoteRun, action: RunAction): Promise<IntentOutcome> {
    return this.call(`/jobs/${encodeURIComponent(run.run_id)}/${action}`, {
      method: "POST",
      body: JSON.stringify({ intent_id: newIntentId(), project_id: run.project_id }),
    });
  }
}

/** Every run once, those that go on first. */
export function runsOf(view: AttentionProjection): RemoteRun[] {
  return [...view.running, ...(view.stopped ?? []), ...view.waiting_approval, ...view.failed, ...view.completed, ...(view.cancelled ?? [])];
}

const NO_RUNS: Readonly<Record<Bucket, number>> = { WAITING_APPROVAL: 0, FAILED: 0, STOPPED: 0, RUNNING: 0, COMPLETED: 0, CANCELLED: 0 };

/** ``projects``: those of the actor, so that one without runs is there too. */
export function projectsOf(view: AttentionProjection, projects: readonly string[] = []): { project_id: string; counts: Record<Bucket, number> }[] {
  const runs = runsOf(view);
  const nameOf = (id: string): string => view.project_names?.[id] ?? id;
  return [...new Set([...projects, ...runs.map((run) => run.project_id)])]
    .map((id) => ({ project_id: id, counts: runs.filter((run) => run.project_id === id)
      .reduce<Record<Bucket, number>>((counts, run) => ({ ...counts, [run.bucket]: counts[run.bucket] + 1 }), { ...NO_RUNS }) }))
    .sort((a, b) => nameOf(a.project_id).localeCompare(nameOf(b.project_id)));
}

export interface LinkStatus {
  link: string;
  state: "CONNECTED" | "INTERMITTENT" | "OFFLINE" | "RECOVERING" | "UNKNOWN";
  last_connected?: string | null;
  last_disconnected?: string | null;
  recovered_at?: string | null;
}

export interface ConnectivityProjection {
  status?: string;
  home_base: string;
  links?: Record<string, LinkStatus>;
}

export type BannerKind = "online" | "wan-offline" | "reconnecting" | "disconnected";

export interface Banner {
  kind: BannerKind;
  text: string;
}

/**
 * Connectivity banner. Transport loss is never presented as Home Base failure:
 * - this browser offline            -> DISCONNECTED
 * - Home Base unreachable from here -> RECONNECTING (Home Base keeps running locally)
 * - reachable, WAN down at the base -> HOME BASE RUNNING / WAN OFFLINE
 */
export function deriveBanner(input: { browserOnline: boolean; reachable: boolean; connectivity?: ConnectivityProjection | null },
                             t: Translate): Banner {
  if (!input.browserOnline) return { kind: "disconnected", text: t("remote.banner.disconnected") };
  if (!input.reachable) return { kind: "reconnecting", text: t("remote.banner.reconnecting") };
  const wan = input.connectivity?.links?.WAN?.state;
  if (wan === "OFFLINE" || wan === "INTERMITTENT") return { kind: "wan-offline", text: t("remote.banner.wan", { state: wan }) };
  return { kind: "online", text: t("remote.banner.online") };
}
