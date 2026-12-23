// SPDX-License-Identifier: AGPL-3.0-only
// Single sign-on (OIDC) in the Control Center: Unified Identity & Session phase 2
// (docs/identity/UNIFIED_IDENTITY_SESSION_DESIGN.md §4 and §3.10).
// - The sign-in section lists the providers GET /identity/v1/session reports, each with its server-made start link.
// - The server's redirect back (?sso=ok or ?sso_error=<CODE>) is read once on load, shown, and removed from the
//   address bar with history.replaceState, so a reload or a shared link never repeats it.
// - With an actor session, GET /identity/v1/me says who signed in and the per-project roles. The actor CSRF token
//   it returns stays in page memory (the caller's state) and is sent only to end that session.
// An SSO sign-in never grants the control token's authority, never pairs a browser, and never accepts a result.
// Nothing here touches browser storage, cookies (the session cookie is HttpOnly) or the console.
import { HttpError, describeFailure, requestJson } from "./http";
import { hasMessage, type MessageKey, type Translate } from "./i18n";
import { message, type Message } from "./i18n/message";
import { isLocalPage } from "./local-page";
import { CSRF_HEADER, SAME_ORIGIN_COOKIES } from "./control-auth";

export const SSO_OK_PARAM = "sso";
export const SSO_ERROR_PARAM = "sso_error";
export const SSO_RESPONSE_INVALID = "SSO_RESPONSE_INVALID";
const IDENTITY = "/identity/v1";
const START_URL = /^\/identity\/v1\/oidc\/[a-z0-9][a-z0-9-]{0,31}\/start$/;
const CLOSED_CODE = /^[A-Z][A-Z0-9_]{1,63}$/;

export type SsoProvider = { id: string; label: string; startUrl: string };
export type ProjectRoles = { projectId: string; roles: string[] };
export type ActorProfile = {
  actorId: string;
  displayName: string;
  providerId: string;
  issuer: string;
  issuerHost: string;
  projects: ProjectRoles[];
  expiresAt?: string;
  csrfToken: string;
};
/** What GET /identity/v1/session says about single sign-on. */
export type SsoState = { enabled: boolean; providers: SsoProvider[]; actorPresent: boolean };
/** The redirect back from a provider, as read from the address once. */
export type SsoReturn = { kind: "ok" } | { kind: "error"; code: string };

/** The person reads why (i18n/identity.ts, in the page's language); the closed code is in the expandable detail. */
export function ssoMessage(code: string, t: Translate): string {
  const key = `sso.code.${code}`;
  return t(hasMessage(key) ? key : "sso.generic");
}

// ---- the redirect back from the provider ----------------------------------------------------------------------

/** ``?sso=ok`` or ``?sso_error=<CODE>``; anything else (or nothing) is no return. A malformed code is not echoed. */
export function readSsoReturn(search: string): SsoReturn | null {
  const params = new URLSearchParams(search);
  const errors = params.getAll(SSO_ERROR_PARAM);
  if (errors.length) {
    const code = errors.length === 1 && CLOSED_CODE.test(errors[0]) ? errors[0] : "SSO_ERROR_UNRECOGNIZED";
    return { kind: "error", code };
  }
  return params.getAll(SSO_OK_PARAM).length === 1 && params.get(SSO_OK_PARAM) === "ok" ? { kind: "ok" } : null;
}

/** The same address without the two SSO parameters (every other parameter and the fragment are kept). */
export function addressWithoutSsoReturn(pathname: string, search: string, hash: string): string {
  const params = new URLSearchParams(search);
  params.delete(SSO_OK_PARAM);
  params.delete(SSO_ERROR_PARAM);
  const rest = params.toString();
  return `${pathname}${rest ? `?${rest}` : ""}${hash}`;
}

type AddressLike = { pathname: string; search: string; hash: string };
type HistoryLike = { state: unknown; replaceState: (data: unknown, unused: string, url?: string) => void };

/** Read the return once and clean the address bar, so a reload or a copied link never shows it again. */
export function consumeSsoReturn(address: AddressLike | undefined = globalThis.location,
                                 history: HistoryLike | undefined = globalThis.history): SsoReturn | null {
  if (!address) return null;
  const found = readSsoReturn(address.search);
  if (found && history) history.replaceState(history.state, "", addressWithoutSsoReturn(address.pathname, address.search, address.hash));
  return found;
}

export function ssoReturnMessage(found: SsoReturn, t: Translate): string {
  return found.kind === "ok" ? t("sso.ok") : ssoMessage(found.code, t);
}

// ---- response parsing (checked, not trusted) ----------------------------------------------------------------

function text(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value : undefined;
}

function invalid(what: string): Error {
  return new Error(`${SSO_RESPONSE_INVALID}: ${what}`);
}

/** Providers with a usable start link: a same-origin path of the exact /identity/v1/oidc/<id>/start shape. */
export function parseSsoProviders(value: unknown): SsoProvider[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item): SsoProvider[] => {
    if (!item || typeof item !== "object") return [];
    const record = item as Record<string, unknown>;
    const id = text(record.id);
    const startUrl = text(record.start_url);
    if (!id || !startUrl || !START_URL.test(startUrl) || startUrl !== `${IDENTITY}/oidc/${id}/start`) return [];
    return [{ id, label: text(record.display_name) ?? id, startUrl }];
  });
}

export function parseSsoState(body: unknown): SsoState {
  if (!body || typeof body !== "object") throw invalid("session");
  const record = body as Record<string, unknown>;
  if (typeof record.enabled !== "boolean") throw invalid("session.enabled");
  if (!record.enabled) return { enabled: false, providers: [], actorPresent: false };
  const actor = record.actor;
  const actorPresent = Boolean(actor && typeof actor === "object" && (actor as Record<string, unknown>).auth_method === "oidc");
  return { enabled: true, providers: parseSsoProviders(record.providers), actorPresent };
}

export function issuerHost(issuer: string): string {
  try {
    return new URL(issuer).host || issuer;
  } catch {
    return issuer;
  }
}

export function parseActorProfile(body: unknown): ActorProfile {
  const record = (body && typeof body === "object" ? body : {}) as Record<string, unknown>;
  const actorId = text(record.actor_id);
  const csrfToken = text(record.csrf_token);
  const issuer = text(record.issuer);
  if (!actorId || !csrfToken || !issuer) throw invalid("me");
  const projects = Array.isArray(record.projects) ? record.projects.flatMap((item): ProjectRoles[] => {
    if (!item || typeof item !== "object") return [];
    const entry = item as Record<string, unknown>;
    const projectId = text(entry.project_id);
    const roles = Array.isArray(entry.roles) ? entry.roles.filter((role): role is string => typeof role === "string" && role.length > 0) : [];
    return projectId ? [{ projectId, roles }] : [];
  }) : [];
  return {
    actorId,
    displayName: text(record.display_name) ?? actorId,
    providerId: text(record.provider_id) ?? "",
    issuer,
    issuerHost: issuerHost(issuer),
    projects,
    expiresAt: text(record.expires_at),
    csrfToken,
  };
}

// ---- the client ---------------------------------------------------------------------------------------------

function ssoRequest<T>(path: string, init: RequestInit, fetcher?: typeof fetch): Promise<T> {
  if (!isLocalPage()) return Promise.reject(new Error("SSO_LOCAL_ONLY: open the console on this computer (127.0.0.1)"));
  return requestJson<T>(`${IDENTITY}${path}`, { ...init, ...SAME_ORIGIN_COOKIES }, fetcher ? { fetcher } : {});
}

export async function getSsoState(fetcher?: typeof fetch): Promise<SsoState> {
  return parseSsoState(await ssoRequest<unknown>("/session", { method: "GET", headers: { Accept: "application/json" } }, fetcher));
}

/** GET /identity/v1/me: the signed-in actor, still bound; refused when there is no actor session. */
export async function getActorProfile(fetcher?: typeof fetch): Promise<ActorProfile> {
  return parseActorProfile(await ssoRequest<unknown>("/me", { method: "GET", headers: { Accept: "application/json" } }, fetcher));
}

/** POST /identity/v1/actor/logout: ends only the actor session (a paired browser session is not touched). */
export async function logoutActor(profile: ActorProfile, fetcher?: typeof fetch): Promise<void> {
  await ssoRequest<unknown>("/actor/logout", {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", [CSRF_HEADER]: profile.csrfToken },
    body: "{}",
  }, fetcher);
}

// ---- what the section shows ---------------------------------------------------------------------------------

export type SsoView =
  | { phase: "loading" }
  | { phase: "hidden" }
  | { phase: "signed-out"; providers: SsoProvider[] }
  | { phase: "signed-in"; profile: ActorProfile; providers: SsoProvider[] }
  | { phase: "unavailable"; reason: Message };

/** Read the session and, with an actor session, the actor; the section is hidden when SSO offers nothing. */
export async function loadSsoView(fetcher?: typeof fetch): Promise<SsoView> {
  if (!isLocalPage()) return { phase: "hidden" };
  let state: SsoState;
  try {
    state = await getSsoState(fetcher);
  } catch (error) {
    if (error instanceof HttpError && error.status === 404) return { phase: "hidden" };  // an older server
    return { phase: "unavailable", reason: message((t) => ssoFailure(error, t)) };
  }
  if (!state.enabled) return { phase: "hidden" };
  if (state.actorPresent) {
    try {
      return { phase: "signed-in", profile: await getActorProfile(fetcher), providers: state.providers };
    } catch (error) {
      // A session the server no longer binds (binding or provider removed) is simply not signed in.
      if (!(error instanceof HttpError) || error.status !== 403) return { phase: "unavailable", reason: message((t) => ssoFailure(error, t)) };
    }
  }
  return state.providers.length ? { phase: "signed-out", providers: state.providers } : { phase: "hidden" };
}

export function ssoFailure(error: unknown, t: Translate): string {
  if (error instanceof HttpError) return `${ssoMessage(error.code, t)} (${error.code})`;
  return describeFailure(error, t);
}

export const ROLE_LABELS: Readonly<Record<string, MessageKey>> = {
  viewer: "sso.role.viewer",
  contributor: "sso.role.contributor",
  approver: "sso.role.approver",
};
