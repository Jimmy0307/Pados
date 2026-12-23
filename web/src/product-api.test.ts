// SPDX-License-Identifier: AGPL-3.0-only
// The product work loop's client calls the existing control routes with the session (CSRF, no token) or the token,
// and the page states render with plain words and technical codes.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CONTROL_TOKEN_HEADER, CSRF_HEADER, type SessionAuth } from "./control-auth";
import { HttpError } from "./http";
import { LocaleContext } from "./i18n";
import {
  createProject, decide, loadEvidence, submitCandidate, writeDocument,
} from "./product-api";
import { Blocked, Disabled, Failed, MarkdownPreview } from "./product-ui";
import { askAgain, askForWork, requestRun, startRequest } from "./work-kinds";

type Sent = { url: string; init: RequestInit };
const session: SessionAuth = { kind: "session", csrfToken: "csrf-1", deviceId: "dev_1" };

function router(routes: Record<string, unknown>, status: Record<string, number> = {}): { sent: Sent[]; fetcher: typeof fetch } {
  const sent: Sent[] = [];
  const fetcher = (async (url: string, init: RequestInit) => {
    sent.push({ url, init });
    const match = Object.keys(routes).find((prefix) => url.startsWith(prefix)) || "";
    return new Response(JSON.stringify(routes[match] ?? {}), { status: status[match] ?? 200, headers: { "Content-Type": "application/json" } });
  }) as unknown as typeof fetch;
  return { sent, fetcher };
}

const header = (init: RequestInit, name: string) => (init.headers as Record<string, string>)[name];
const body = (sent: Sent) => JSON.parse(String(sent.init.body));

beforeEach(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });
afterEach(() => { vi.unstubAllGlobals(); });

describe("product API client", () => {
  it("creates a project with a name only, through the session (CSRF, no token)", async () => {
    const { sent, fetcher } = router({ "/control/projects": { project: { id: "p1", name: "示範" }, replayed: false } });
    await createProject(session, "示範", "說明", "web-project-1", fetcher);
    expect(sent[0].url).toBe("/control/projects");
    expect(body(sent[0])).toEqual({ name: "示範", description: "說明", idempotency_key: "web-project-1" });
    expect(header(sent[0].init, CSRF_HEADER)).toBe("csrf-1");
    expect(header(sent[0].init, CONTROL_TOKEN_HEADER)).toBeUndefined();
    expect(sent[0].init).toMatchObject({ credentials: "same-origin" });
  });

  it("writes a document; a replace carries the SHA-256 it read", async () => {
    const { sent, fetcher } = router({ "/control/projects/p1/documents": { document: { path: "guide.md" } } });
    await writeDocument("tok", "p1", { path: "guide.md", content: "# x" }, "k1", fetcher);
    await writeDocument("tok", "p1", { path: "guide.md", content: "# y", replace: true, expectedSha256: "a".repeat(64) }, "k2", fetcher);
    expect(body(sent[0])).toEqual({ path: "guide.md", content: "# x", replace: false, expected_sha256: null, idempotency_key: "k1" });
    expect(body(sent[1])).toMatchObject({ replace: true, expected_sha256: "a".repeat(64) });
    expect(header(sent[0].init, CONTROL_TOKEN_HEADER)).toBe("tok");
  });

  it("asks for work once: the kind, its typed inputs and the key of this content", async () => {
    const { sent, fetcher } = router({ "/control/projects/p1/work-requests": { run: { id: "r1", state: "WAITING_APPROVAL" } } });
    const inputs = { documents: [{ document_id: "d1", version: 2 }] };
    const { run } = await askForWork(session, "p1", { title: "檢查", text: "請檢查", work_kind: "DOCUMENT_TO_MARKDOWN", inputs }, "web-work-1", fetcher);
    expect(run.state).toBe("WAITING_APPROVAL");
    expect(sent.map((s) => [s.init.method, s.url])).toEqual([["POST", "/control/projects/p1/work-requests"]]);
    expect(body(sent[0])).toEqual({ title: "檢查", text: "請檢查", work_kind: "DOCUMENT_TO_MARKDOWN", inputs, idempotency_key: "web-work-1" });
    expect(header(sent[0].init, CSRF_HEADER)).toBe("csrf-1");
  });

  it("decides with the approval's version and a fresh key", async () => {
    const { sent, fetcher } = router({ "/control/approvals/a1/approve": { approval: { id: "a1", status: "APPROVED" } } });
    await decide(session, { id: "a1", status: "PENDING", version: 2 }, "approve", "", fetcher);
    expect(sent[0].url).toBe("/control/approvals/a1/approve");
    expect(body(sent[0])).toMatchObject({ version: 2, reason: "" });
    expect(body(sent[0]).idempotency_key).toMatch(/^web-approve-[0-9a-f]{24}$/);
  });

  it("starts, reads and asks again for a request by its id alone; the page sends no plan", async () => {
    const { sent, fetcher } = router({ "/control/work-requests/r1/start": { run: { id: "r1", state: "STARTED", loop_id: "l1", loop_status: "RUNNING" } }, "/control/work-requests/r1": { run: { id: "r1" } } });
    const { run } = await startRequest(session, "r1", fetcher);
    expect(run).toMatchObject({ loop_id: "l1", loop_status: "RUNNING" });
    await requestRun(session, "r1", fetcher);
    await askAgain(session, "r1", fetcher);
    expect(sent.map((s) => [s.init.method ?? "GET", s.url])).toEqual([["POST", "/control/work-requests/r1/start"], ["GET", "/control/work-requests/r1/run"], ["POST", "/control/work-requests/r1/plan"]]);
    expect([body(sent[0]), body(sent[2])]).toEqual([{}, {}]);
  });

  it("loads the latest job's artifacts and verified texts as evidence", async () => {
    const { sent, fetcher } = router({
      "/control/loops/l1/iterations": { iterations: [{ id: "i1", iteration_number: 1, job_id: "j1", status: "DECIDED" }] },
      "/control/jobs/j1/artifacts/stderr/content": { artifact: { artifact_type: "stderr", content: "{\"broken\":[]}", integrity: "VERIFIED", sha256: "b" } },
      "/control/jobs/j1/artifacts/stdout/content": { artifact: { artifact_type: "stdout", content: "{}", integrity: "VERIFIED", sha256: "c" } },
      "/control/jobs/j1/artifacts": { artifacts: [{ artifact_type: "stderr", sha256: "b" }] },
    });
    const evidence = await loadEvidence(session, "l1", fetcher);
    expect(evidence?.jobId).toBe("j1");
    expect(evidence?.stderr?.integrity).toBe("VERIFIED");
    expect(sent.every((s) => (s.init.method || "GET") === "GET")).toBe(true);
  });

  it("keeps the server's refusal of a candidate and of a decision as closed codes", async () => {
    const { fetcher } = router({ "/control/loops/l1/result-candidate": { detail: "RESULT_CANDIDATE_REQUIRES_COMPLETED_TASKLOOP" } },
      { "/control/loops/l1/result-candidate": 403 });
    await expect(submitCandidate(session, "l1", fetcher)).rejects.toMatchObject({ code: "RESULT_CANDIDATE_REQUIRES_COMPLETED_TASKLOOP", status: 403 });
  });
});

describe("product states", () => {
  const render = (element: ReturnType<typeof createElement>, locale: "zh-TW" | "en" = "zh-TW") =>
    renderToStaticMarkup(createElement(LocaleContext.Provider, { value: locale }, element));

  it("shows a failure in plain words with the technical code on demand", () => {
    const html = render(createElement(Failed, { error: new HttpError("SERVER_ERROR", 403, "RESULT_ACCEPTANCE_REQUIRES_STEP_UP", "req-9", false, "NO") }));
    expect(html).toContain("接受結果需要 Remote WebAuthn step-up");
    expect(html).toContain("<code>RESULT_ACCEPTANCE_REQUIRES_STEP_UP</code>");
    expect(html).toContain("req-9");
  });

  it("shows blocked and disabled states with their reason and next step", () => {
    const blocked = render(createElement(Blocked, { message: "等待", next: "修正文件" }), "en");
    expect(blocked).toContain("Blocked");
    expect(blocked).toContain("Next step");
    expect(render(createElement(Disabled, { reason: "only completed loops" }))).toContain("目前無法使用");
  });

  it("previews Markdown as text, never as HTML", () => {
    const html = render(createElement(MarkdownPreview, { source: "# T\n<img src=x onerror=alert(1)>\n[a](missing.md)" }));
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;img");
    expect(html).toContain("missing.md");
  });
});
