// SPDX-License-Identifier: AGPL-3.0-only
// The page's side of the security keys: what it sends, what it refuses, and what it says when a key cannot be used.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HttpError } from "./http";
import { approveKey, changeKey, decideResult, decisionBlock, keyFailure, listKeys, localhostHref, registerKey, type Browser, type KeyList, type KeyStatus } from "./keys-api";
import { RemoteApiError } from "./remote-api";

beforeEach(() => { vi.stubGlobal("location", { hostname: "localhost" }); });
afterEach(() => { vi.unstubAllGlobals(); });

const session = { kind: "session", csrfToken: "synthetic-csrf" } as const;
const digest = "a".repeat(64);
const result = { id: "candidate:one", digest };
const assertion = { credential_id: "id", client_data_json: "c", authenticator_data: "a", signature: "s" };
const code = (error: unknown): string => (error instanceof HttpError ? error.code : String(error));

type Call = { path: string; body: Record<string, unknown>; headers: Headers };

function server(answers: Record<string, unknown>): { fetcher: typeof fetch; calls: Call[] } {
  const calls: Call[] = [];
  const fetcher: typeof fetch = async (input, init) => {
    const path = String(input);
    calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : {}, headers: new Headers(init?.headers) });
    return Response.json(answers[path] ?? { detail: "NOT_FOUND" }, { status: path in answers ? 200 : 404 });
  };
  return { fetcher, calls };
}

const challenge = (changed: Record<string, unknown> = {}): Record<string, unknown> => ({ challenge_id: "ch", public_key: { challenge: "AA" },
  binding: { action: "APPROVE", candidate_id: "candidate:one", candidate_digest: digest, ...changed } });
const path = "/identity/v1/results/candidate%3Aone";

describe("a decision with a key", () => {
  it("names the shown content twice and sends the answer of the key", async () => {
    const { fetcher, calls } = server({ [`${path}/challenge`]: challenge(), [`${path}/decision`]: { outcome: "COMMITTED" } });
    expect(await decideResult(session, result, "APPROVE", async () => assertion, fetcher)).toEqual({ outcome: "COMMITTED" });
    expect(calls.map((call) => call.path)).toEqual([`${path}/challenge`, `${path}/decision`]);
    expect(calls[0].body).toEqual({ action: "APPROVE", candidate_digest: digest });
    expect(calls[1].body).toEqual({ action: "APPROVE", candidate_digest: digest, challenge_id: "ch", assertion });
    expect(calls[1].headers.get("X-PADOS-CSRF")).toBe("synthetic-csrf");
  });

  it.each([{ candidate_digest: "b".repeat(64) }, { candidate_id: "candidate:two" }, { action: "REJECT" }])("does not ask the key about something else: %o", async (changed) => {
    const { fetcher, calls } = server({ [`${path}/challenge`]: challenge(changed) });
    const sign = vi.fn();
    expect(code(await decideResult(session, result, "APPROVE", sign, fetcher).catch((error: unknown) => error))).toBe("RESULT_CHANGED");
    expect(sign).not.toHaveBeenCalled();
    expect(calls).toHaveLength(1);
  });

  it("sends nothing when the prompt was closed", async () => {
    const { fetcher, calls } = server({ [`${path}/challenge`]: challenge() });
    const closed = async (): Promise<never> => { throw new DOMException("x", "NotAllowedError"); };
    expect(code(await decideResult(session, result, "APPROVE", closed, fetcher).catch((error: unknown) => error))).toBe("WEBAUTHN_CANCELLED");
    expect(calls).toHaveLength(1);
  });

  it("is never tried with the control token or from another host", async () => {
    const { fetcher, calls } = server({});
    expect(code(await listKeys("synthetic-token", fetcher).catch((error: unknown) => error))).toBe("KEY_NEEDS_PAIRING");
    vi.stubGlobal("location", { hostname: "pados.example" });
    await expect(listKeys(session, fetcher)).rejects.toThrow("IDENTITY_LOCAL_ONLY");
    expect(calls).toEqual([]);
  });
});

describe("letting a key count with another one", () => {
  const at = "/identity/v1/keys/key_1/approval";

  it("signs for exactly this key and names its code twice", async () => {
    const { fetcher, calls } = server({ [`${at}/challenge`]: { challenge_id: "ch", key_id: "key_1", public_key: { challenge: "AA" } }, [at]: { key: { key_id: "key_1", status: "ACTIVE" } } });
    expect(await approveKey(session, "key_1", "ABCD-2345", async () => assertion, fetcher)).toMatchObject({ status: "ACTIVE" });
    expect(calls.map((call) => call.body)).toEqual([{ check_code: "ABCD-2345" }, { check_code: "ABCD-2345", challenge_id: "ch", assertion }]);
  });

  it("does not ask the key about another one", async () => {
    const { fetcher } = server({ [`${at}/challenge`]: { challenge_id: "ch", key_id: "key_2", public_key: { challenge: "AA" } } });
    const sign = vi.fn();
    expect(code(await approveKey(session, "key_1", "ABCD-2345", sign, fetcher).catch((error: unknown) => error))).toBe("KEY_CHALLENGE_INVALID");
    expect(sign).not.toHaveBeenCalled();
  });
});

describe("changing a key that counts", () => {
  const at = "/identity/v1/keys/key_1/change";

  it("signs for exactly the act that it names twice", async () => {
    const { fetcher, calls } = server({ [`${at}/challenge`]: { challenge_id: "ch", key_id: "key_1", public_key: { challenge: "AA" } }, [at]: { key: { key_id: "key_1", status: "REVOKED" } } });
    expect(await changeKey(session, "key_1", { action: "REVOKE" }, async () => assertion, fetcher)).toMatchObject({ status: "REVOKED" });
    expect(calls.map((call) => call.body)).toEqual([{ action: "REVOKE" }, { action: "REVOKE", challenge_id: "ch", assertion }]);
  });

  it("changes nothing when the prompt was closed", async () => {
    const { fetcher, calls } = server({ [`${at}/challenge`]: { challenge_id: "ch", key_id: "key_1", public_key: { challenge: "AA" } } });
    const closed = async (): Promise<never> => { throw new DOMException("x", "NotAllowedError"); };
    expect(code(await changeKey(session, "key_1", { action: "RENAME", label: "Desk" }, closed, fetcher).catch((error: unknown) => error))).toBe("WEBAUTHN_CANCELLED");
    expect(calls).toHaveLength(1);
  });
});

describe("registering a key", () => {
  it("answers the challenge of the server and returns the waiting key", async () => {
    const { fetcher, calls } = server({ "/identity/v1/keys/registration-options": { public_key: { challenge: "CC" } }, "/identity/v1/keys": { key: { key_id: "key_1", status: "PENDING" } } });
    const made = { client_data_json: "c", attestation_object: "o" };
    expect(await registerKey(session, "Laptop", async () => made, fetcher)).toMatchObject({ status: "PENDING" });
    expect(calls[1].body).toEqual({ registration: made, challenge: "CC", label: "Laptop" });
  });

  it("says in codes what the browser refused", () => {
    const named = (name: string): string => code(keyFailure(new DOMException("x", name)));
    expect(["InvalidStateError", "SecurityError", "ConstraintError", "AbortError"].map(named)).toEqual(
      ["KEY_ALREADY_REGISTERED", "KEY_NEEDS_LOCALHOST", "WEBAUTHN_NO_USER_VERIFICATION", "WEBAUTHN_CANCELLED"]);
    expect(code(keyFailure(new RemoteApiError(412, "WEBAUTHN_UNAVAILABLE")))).toBe("WEBAUTHN_UNAVAILABLE");
  });
});

describe("what is missing before a key can be used", () => {
  const list = (...states: KeyStatus[]): KeyList => ({ origin: "http://localhost:8088", rp_id: "localhost", localhost_ours: true, elsewhere: [], confirm_with: "TERMINAL",
    keys: states.map((status, index) => ({ key_id: String(index), label: "k", status, synced: false, registered_at: "", confirmed_at: null, revoked_at: null })) });
  const browser: Browser = { origin: "http://localhost:8088", hostname: "localhost", webauthn: true };

  it("is named one step at a time", () => {
    expect(decisionBlock(null, browser)).toBe("PAIR");
    expect(decisionBlock(list("ACTIVE"), { ...browser, hostname: "127.0.0.1" })).toBe("LOCALHOST");
    expect(decisionBlock({ ...list("ACTIVE"), localhost_ours: false }, browser)).toBe("NAME_TAKEN");
    expect(decisionBlock(list("ACTIVE"), { ...browser, webauthn: false })).toBe("WEBAUTHN");
    expect(decisionBlock(list("REVOKED"), browser)).toBe("NO_KEY");
    expect(decisionBlock(list("PENDING"), browser)).toBe("NONE_CONFIRMED");
    expect(decisionBlock(list("PENDING", "ACTIVE"), browser)).toBeNull();
  });

  it("leads to the same page at localhost", () => {
    expect(localhostHref(list(), { pathname: "/ui/operator.html", search: "", hash: "#/decisions" })).toBe("http://localhost:8088/ui/operator.html#/decisions");
  });
});
