// SPDX-License-Identifier: AGPL-3.0-only
// The person's security keys and the decision about a result, both on this computer (/identity/v1). Only a paired
// browser can call these; the server checks every answer of the key. A new key counts only after a terminal of this
// computer (the first one) or a key that counts already (every other one) let it. Nothing here is kept in browser storage.
import { authorizedInit, isSessionAuth, type ControlAuth } from "./control-auth";
import { HttpError, requestJson } from "./http";
import { IDENTITY_LOCAL_ONLY, IDENTITY_PATH } from "./identity";
import { isLocalPage } from "./local-page";
import { base64UrlToBytes, browserAuthenticator, bytesToBase64Url, RemoteApiError, type PresenceAssertion, type StepUpChallenge } from "./remote-api";

export type KeyStatus = "PENDING" | "ACTIVE" | "REVOKED";
export type SecurityKey = {
  key_id: string; label: string; status: KeyStatus; synced: boolean; registered_at: string; confirmed_at: string | null; revoked_at: string | null;
  /** Only for a key that counts: the way without a key at hand. */
  revoke_command?: string;
  /** Only for a key that waits. */
  registered_here?: boolean; expires_at?: string;
};
/** The answer to a registration: the only place that ever has the code. The page keeps it in memory. */
export type NewKey = SecurityKey & { check_code: string; confirm_command?: string };
/** A key that waits for another address or person (the Remote console). */
export type KeyElsewhere = SecurityKey & { actor_id: string; used_at: string };
/** What lets a waiting key count: the terminal, a key that counts already, or first a reset at the terminal. */
export type ConfirmWith = "TERMINAL" | "KEY" | "RESET";
export type KeyList = { keys: SecurityKey[]; elsewhere: KeyElsewhere[]; confirm_with: ConfirmWith; origin: string; rp_id: string; localhost_ours: boolean };
export type ResultAction = "APPROVE" | "REJECT";
export type ResultOutcome = { outcome: string; candidate_id: string; candidate_digest: string };
export type RegistrationOptions = {
  challenge: string; rp: { id: string; name: string }; user: { id: string; name: string; displayName: string };
  pubKeyCredParams: { type: "public-key"; alg: number }[]; timeout: number; excludeCredentials: { type: "public-key"; id: string }[];
};
export type Registration = { client_data_json: string; attestation_object: string };
type Fetcher = typeof fetch;

/** Recording a decision reads the result again and commits it; this is longer than a normal call. */
const DECISION_TIMEOUT_MS = 60_000;

const keyError = (code: string): HttpError => new HttpError("SERVER_ERROR", 0, code, "", true, "NO");

function call<T>(auth: ControlAuth, path: string, body?: unknown, fetcher?: Fetcher, timeoutMs?: number): Promise<T> {
  if (!isLocalPage()) return Promise.reject(new Error(IDENTITY_LOCAL_ONLY));
  if (!isSessionAuth(auth)) return Promise.reject(keyError("KEY_NEEDS_PAIRING"));
  const init: RequestInit = body === undefined ? {} : { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } };
  return requestJson<T>(`${IDENTITY_PATH}${path}`, authorizedInit(auth, init), { ...(fetcher ? { fetcher } : {}), ...(timeoutMs ? { timeoutMs } : {}) });
}

export const listKeys = (auth: ControlAuth, f?: Fetcher): Promise<KeyList> => call(auth, "/keys", undefined, f);
/** Only a key that waits; one that counts needs ``changeKey``. */
export const renameKey = (auth: ControlAuth, id: string, label: string, f?: Fetcher): Promise<{ key: SecurityKey }> =>
  call(auth, `/keys/${encodeURIComponent(id)}/rename`, { label }, f);
/** Drop a key that waits, wherever it was made. */
export const discardKey = (auth: ControlAuth, id: string, f?: Fetcher): Promise<unknown> => call(auth, `/keys/${encodeURIComponent(id)}/discard`, {}, f);

/** The browser's refusals as codes with a message; its own words are not shown. */
export function keyFailure(error: unknown): unknown {
  if (error instanceof RemoteApiError) return keyError(error.detail === "WEBAUTHN_UNAVAILABLE" ? "WEBAUTHN_UNAVAILABLE" : "WEBAUTHN_CANCELLED");
  if (!(error instanceof DOMException)) return error;
  if (error.name === "InvalidStateError") return keyError("KEY_ALREADY_REGISTERED");
  if (error.name === "SecurityError") return keyError("KEY_NEEDS_LOCALHOST");
  if (error.name === "NotSupportedError" || error.name === "ConstraintError") return keyError("WEBAUTHN_NO_USER_VERIFICATION");
  return keyError("WEBAUTHN_CANCELLED");
}

export async function browserRegistration(options: RegistrationOptions): Promise<Registration> {
  if (typeof navigator === "undefined" || navigator.credentials === undefined || typeof PublicKeyCredential === "undefined") throw keyError("WEBAUTHN_UNAVAILABLE");
  const made = await navigator.credentials.create({ publicKey: {
    challenge: base64UrlToBytes(options.challenge), rp: options.rp, user: { ...options.user, id: base64UrlToBytes(options.user.id) },
    pubKeyCredParams: options.pubKeyCredParams, excludeCredentials: options.excludeCredentials.map((item) => ({ type: "public-key", id: base64UrlToBytes(item.id) })),
    authenticatorSelection: { userVerification: "required", residentKey: "preferred" }, attestation: "none", timeout: options.timeout,
  } }) as PublicKeyCredential | null;
  if (!made) throw keyError("WEBAUTHN_CANCELLED");
  const response = made.response as AuthenticatorAttestationResponse;
  return { client_data_json: bytesToBase64Url(response.clientDataJSON), attestation_object: bytesToBase64Url(response.attestationObject) };
}

/** Make a key with Windows Hello, a passkey or a USB key. It is PENDING and gives nothing yet. */
export async function registerKey(auth: ControlAuth, label: string, make: (options: RegistrationOptions) => Promise<Registration> = browserRegistration, f?: Fetcher): Promise<NewKey> {
  const { public_key: options } = await call<{ public_key: RegistrationOptions }>(auth, "/keys/registration-options", {}, f);
  const registration = await make(options).catch((error: unknown) => { throw keyFailure(error); });
  return (await call<{ key: NewKey }>(auth, "/keys", { registration, challenge: options.challenge, label }, f)).key;
}

type Sign = (options: StepUpChallenge["public_key"]) => Promise<PresenceAssertion>;
export type KeyChange = { action: "REVOKE" } | { action: "RENAME"; label: string };

/** One act on exactly one key, signed with a key that counts already. */
async function signedForKey(auth: ControlAuth, id: string, route: "approval" | "change", act: Record<string, string>, sign: Sign, f?: Fetcher): Promise<SecurityKey> {
  const path = `/keys/${encodeURIComponent(id)}/${route}`;
  const issued = await call<{ challenge_id: string; key_id: string; public_key: StepUpChallenge["public_key"] }>(auth, `${path}/challenge`, act, f);
  if (issued.key_id !== id) throw keyError("KEY_CHALLENGE_INVALID");
  const assertion = await sign(issued.public_key).catch((error: unknown) => { throw keyFailure(error); });
  return (await call<{ key: SecurityKey }>(auth, path, { ...act, challenge_id: issued.challenge_id, assertion }, f)).key;
}

/** Let a waiting key count. */
export const approveKey = (auth: ControlAuth, id: string, checkCode: string, sign: Sign = browserAuthenticator, f?: Fetcher): Promise<SecurityKey> =>
  signedForKey(auth, id, "approval", { check_code: checkCode }, sign, f);
/** Rename or revoke a key that counts. */
export const changeKey = (auth: ControlAuth, id: string, change: KeyChange, sign: Sign = browserAuthenticator, f?: Fetcher): Promise<SecurityKey> =>
  signedForKey(auth, id, "change", change, sign, f);

/** Decide about exactly the result that the page shows: the server refuses when it is another one by now. */
export async function decideResult(auth: ControlAuth, result: { id: string; digest: string }, action: ResultAction,
  sign: (options: StepUpChallenge["public_key"]) => Promise<PresenceAssertion> = browserAuthenticator, f?: Fetcher): Promise<ResultOutcome> {
  const path = `/results/${encodeURIComponent(result.id)}`;
  const target = { action, candidate_digest: result.digest };
  const issued = await call<StepUpChallenge>(auth, `${path}/challenge`, target, f);
  if (issued.binding.candidate_id !== result.id || issued.binding.candidate_digest !== result.digest || issued.binding.action !== action) throw keyError("RESULT_CHANGED");
  const assertion = await sign(issued.public_key).catch((error: unknown) => { throw keyFailure(error); });
  return call<ResultOutcome>(auth, `${path}/decision`, { ...target, challenge_id: issued.challenge_id, assertion }, f, DECISION_TIMEOUT_MS);
}

/** What stands between this page and the use of a key, in the order in which a person solves it. */
export type KeyBlock = "PAIR" | "LOCALHOST" | "NAME_TAKEN" | "WEBAUTHN" | "NONE_CONFIRMED" | "NO_KEY";
export type Browser = { origin: string; hostname: string; webauthn: boolean };

export const thisBrowser = (): Browser => ({ origin: window.location.origin, hostname: window.location.hostname, webauthn: typeof PublicKeyCredential !== "undefined" });

/** Why this page cannot make a key; ``null`` when it can. */
export function placeBlock(list: KeyList | null, browser: Browser): KeyBlock | null {
  if (!list) return "PAIR";
  if (browser.hostname !== list.rp_id) return "LOCALHOST";
  if (!list.localhost_ours) return "NAME_TAKEN";
  return browser.webauthn ? null : "WEBAUTHN";
}

export function decisionBlock(list: KeyList | null, browser: Browser): KeyBlock | null {
  const place = placeBlock(list, browser);
  if (place || !list) return place;
  if (list.keys.some((key) => key.status === "ACTIVE")) return null;
  return list.keys.some((key) => key.status === "PENDING") ? "NONE_CONFIRMED" : "NO_KEY";
}

/** The same page under the name localhost: a key belongs to a name, and a number address is none. */
export function localhostHref(list: KeyList, location: Pick<Location, "pathname" | "search" | "hash">): string {
  return `${list.origin}${location.pathname}${location.search}${location.hash}`;
}
