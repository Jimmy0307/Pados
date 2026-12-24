// SPDX-License-Identifier: AGPL-3.0-only
// The first steps come from the server's answers: nothing is "done" without one, and an unanswered question says so.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { firstSteps, NOTHING_KNOWN, readFacts, type Facts } from "./first-steps";

beforeEach(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });
afterEach(() => { vi.unstubAllGlobals(); });

const session = { kind: "session", csrfToken: "synthetic-csrf" } as const;
const states = (facts: Facts): Record<string, string> => Object.fromEntries(firstSteps(facts).map((step) => [step.id, step.state]));

function server(answers: Record<string, unknown>): { fetcher: typeof fetch; asked: string[] } {
  const asked: string[] = [];
  const fetcher: typeof fetch = async (input) => {
    const path = String(input).split("?")[0];
    asked.push(path);
    return path in answers ? Response.json(answers[path]) : Response.json({ detail: "NOT_CONFIGURED" }, { status: 404 });
  };
  return { fetcher, asked };
}

describe("the first steps", () => {
  it("ask for pairing first and call nothing else done or open before it", async () => {
    const { fetcher, asked } = server({});
    expect(await readFacts("", undefined, fetcher)).toEqual(NOTHING_KNOWN);
    expect(asked).toEqual([]);
    expect(states(NOTHING_KNOWN)).toEqual({ pair: "open", key: "unknown", project: "unknown", document: "unknown", model: "unknown", goal: "unknown" });
  });

  it("are open on an empty installation", async () => {
    const { fetcher } = server({ "/control/projects": { projects: [] }, "/control/models": { models: [] }, "/identity/v1/keys": { keys: [{ status: "PENDING" }, { status: "REVOKED" }] } });
    expect(states(await readFacts(session, undefined, fetcher))).toEqual({ pair: "done", key: "open", project: "open", document: "open", model: "open", goal: "open" });
  });

  it("find a document and a goal in any project, and keep an unanswered question unknown", async () => {
    const { fetcher } = server({
      "/control/projects": { projects: [{ id: "a" }, { id: "b" }] }, "/control/models": { models: [{ next: { step: "MEASURE" } }, { next: { step: "AUTHORIZE" } }] },
      "/identity/v1/keys": { keys: [{ status: "ACTIVE" }] },
      "/control/projects/a/goals": { goals: [] }, "/control/projects/b/goals": { goals: [{}] },
    });
    const facts = await readFacts(session, "b", fetcher);
    expect(states(facts)).toEqual({ pair: "done", key: "done", project: "done", document: "unknown", model: "open", goal: "done" });
    expect(firstSteps(facts).find((step) => step.id === "model")?.detail).toBe("first.model.AUTHORIZE");
  });

  it("do not ask for keys with the control token, which can use none", async () => {
    const { fetcher, asked } = server({ "/control/projects": { projects: [] } });
    expect(states(await readFacts("synthetic-token", undefined, fetcher)).key).toBe("unknown");
    expect(asked).not.toContain("/identity/v1/keys");
  });

  it("count a model only when it is ready to work", () => {
    expect(states({ ...NOTHING_KNOWN, models: ["READY", "MEASURE"] }).model).toBe("done");
    expect(states({ ...NOTHING_KNOWN, models: ["BLOCKED"] }).model).toBe("open");
  });
});
