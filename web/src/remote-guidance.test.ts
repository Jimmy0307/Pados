// SPDX-License-Identifier: AGPL-3.0-only
// OP-007: a remote notice tells the operator what happened and what is safe to do next, not only a code.
import { describe, expect, it } from "vitest";
import { translator } from "./i18n";
import { RemoteApiError, describeRemoteFailure } from "./remote-api";

const en = translator("en");
const zh = translator("zh-TW");

describe("remote failure guidance", () => {
  it("gives distinct, actionable guidance per outcome and keeps the request id", () => {
    const texts = (["REQUEST_TIMEOUT", "WRITE_OUTCOME_UNKNOWN", "SESSION_STALE", "NETWORK_ERROR"] as const)
      .map((outcome) => describeRemoteFailure(new RemoteApiError(0, "X", "req-1", outcome), en));
    expect(new Set(texts).size).toBe(4);
    for (const text of texts) expect(text).toContain("Request req-1");
    expect(texts[1]).toMatch(/may or may not have been applied/);
    expect(texts[1]).toMatch(/Refresh/);  // check before trying again: never a blind retry of a write
    expect(texts[2]).toMatch(/[Ss]ign in again/);
  });

  it("says the same in zh-TW: a write with an unknown outcome is checked first, never blindly retried", () => {
    const text = describeRemoteFailure(new RemoteApiError(0, "X", "req-1", "WRITE_OUTCOME_UNKNOWN"), zh);
    expect(text).toContain("可能已套用，也可能沒有");
    expect(text).toContain("請先重新整理");
    expect(text).toContain("req-1");
    expect(describeRemoteFailure(new RemoteApiError(409, "STEP_UP_BINDING_MISMATCH", "req-2"), zh)).toContain("STEP_UP_BINDING_MISMATCH");
  });

  it("names a server refusal by its code, with the request id", () => {
    const text = describeRemoteFailure(new RemoteApiError(409, "STEP_UP_BINDING_MISMATCH", "req-2"), en);
    expect(text).toContain("STEP_UP_BINDING_MISMATCH");
    expect(text).toContain("Request req-2");
  });

  it("never shows raw transport text for an unexpected error", () => {
    expect(describeRemoteFailure(new TypeError("Failed to fetch at http://internal:8000"), en)).toBe("The request failed.");
  });
});

describe("whether the Home Base answered", () => {
  it("treats network loss and no answer in time as unreachable, and a refusal as an answer", async () => {
    const { RemoteApiError: ApiError, homeBaseUnreachable } = await import("./remote-api");
    expect(homeBaseUnreachable(new ApiError(0, "NETWORK_ERROR", "r1", "NETWORK_ERROR"))).toBe(true);
    expect(homeBaseUnreachable(new ApiError(0, "REQUEST_TIMEOUT", "r1", "REQUEST_TIMEOUT"))).toBe(true);
    expect(homeBaseUnreachable(new TypeError("Failed to fetch"))).toBe(true);
    expect(homeBaseUnreachable(new ApiError(403, "TASK_REFUSED", "r1", "SERVER_ERROR"))).toBe(false);
    expect(homeBaseUnreachable(new ApiError(0, "WRITE_OUTCOME_UNKNOWN", "r1", "WRITE_OUTCOME_UNKNOWN"))).toBe(false);
  });
});
