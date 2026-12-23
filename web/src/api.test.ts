// SPDX-License-Identifier: AGPL-3.0-only
import { afterEach, describe, expect, it, vi } from "vitest";
import { authorizeBatch, createBatch, getBatch, getJson, ingestBatch, retryBatch, reviewBatch, scanBatch } from "./api";

const SESSION = { kind: "session", csrfToken: "csrf-1" } as const;

afterEach(() => vi.restoreAllMocks());

describe("operator API client", () => {
  it("uploads files as multipart without exposing local paths", async () => {
    const response = { batch: { batch_id: "batch" }, manifest_sha256: "a".repeat(64) };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(response), { status: 201 }));
    const file = new File(["pdf"], "paper.pdf", { type: "application/pdf" });
    const result = await createBatch(SESSION, "project/id", [file]);
    expect(result).toEqual({ ...response, batch: { ...response.batch, manifest_sha256: response.manifest_sha256 } });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/project%2Fid/corpus/batches");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeInstanceOf(FormData);
    expect((init?.body as FormData).get("files")).toBeInstanceOf(File);
    // The browser writes the multipart boundary; a Content-Type of ours would break the upload.
    expect(init?.headers).toMatchObject({ "X-PADOS-CSRF": "csrf-1" });
    expect(init?.headers).not.toHaveProperty("Content-Type");
  });

  it("sends the server manifest and selected hashes for human authorization", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ status: "ok" }), { status: 200 }));
    await authorizeBatch(SESSION, "project", { batch_id: "batch", manifest_sha256: "a".repeat(64), selected_file_hashes: { "paper.pdf": "b".repeat(64) }, project_id: "project", status: "PENDING_HUMAN_AUTHORIZATION" });
    const init = fetchMock.mock.calls[0][1];
    expect(JSON.parse(String(init?.body))).toEqual({ manifest_sha256: "a".repeat(64), selected_file_hashes: { "paper.pdf": "b".repeat(64) } });
  });

  it("proves the caller on every batch write", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ batch: {} }), { status: 200 }));
    await scanBatch(SESSION, "p", "b");
    await reviewBatch(SESSION, "p", "b", []);
    await ingestBatch(SESSION, "p", "b");
    await retryBatch("typed-token", "p", "b");
    const headers = fetchMock.mock.calls.map(([, init]) => init?.headers as Record<string, string>);
    expect(headers.slice(0, 3).map((item) => item["X-PADOS-CSRF"])).toEqual(["csrf-1", "csrf-1", "csrf-1"]);
    expect(headers[3]["X-PADOS-Control-Token"]).toBe("typed-token");
  });

  it("sends the typed control token with a read, and nothing of the kind without one", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("{}", { status: 200 }));
    await getJson("/api/projects", "typed-token");
    await getJson("/api/projects");
    expect(fetchMock.mock.calls[0][1]?.headers).toMatchObject({ "X-PADOS-Control-Token": "typed-token" });
    expect(fetchMock.mock.calls[1][1]?.headers).not.toHaveProperty("X-PADOS-Control-Token");
  });

  it("binds envelope manifest metadata to the batch returned by getBatch", async () => {
    const response = {
      status: "ok",
      batch: { batch_id: "batch", project_id: "project", status: "PENDING_HUMAN_AUTHORIZATION" },
      manifest_sha256: "a".repeat(64),
    };
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(response), { status: 200 }));

    const result = await getBatch("project", "batch");

    expect(result.batch.manifest_sha256).toBe("a".repeat(64));
  });
});
