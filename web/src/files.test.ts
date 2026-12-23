// SPDX-License-Identifier: AGPL-3.0-only
// The viewer's own rules: which types are shown in the page, how a table is read, and what a refused download becomes.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { attachmentName, fetchFile, fileKind, parseCsv, prettyJson, sha256Of } from "./files";
import { HttpError } from "./http";

beforeEach(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });
afterEach(() => { vi.unstubAllGlobals(); });

const session = { kind: "session", csrfToken: "synthetic-csrf" } as const;

describe("the kind of a file", () => {
  it("comes from a closed list of media types; a page or a drawing with scripts is only a download", () => {
    expect(["text/plain; charset=utf-8", "text/markdown", "application/json", "text/csv", "image/png", "application/pdf"].map(fileKind))
      .toEqual(["text", "markdown", "json", "csv", "image", "pdf"]);
    expect(["text/html", "image/svg+xml", "application/octet-stream", "", "constructor"].map(fileKind)).toEqual(Array(5).fill("other"));
  });
});

describe("a CSV table", () => {
  it("reads quotes, commas and line ends inside a field, and both line endings", () => {
    expect(parseCsv('a,b\r\n"1,5","say ""hi""\nthere"\n,\n').rows).toEqual([["a", "b"], ["1,5", 'say "hi"\nthere'], ["", ""]]);
    expect(parseCsv("")).toEqual({ rows: [], cut: false });
  });
  it("stops after the limit and says so", () => {
    expect(parseCsv("a\nb\nc", 2)).toEqual({ rows: [["a"], ["b"]], cut: true });
    expect(parseCsv("a\nb\n", 2).cut).toBe(false);
  });
});

describe("other helpers", () => {
  it("indent JSON and leave broken JSON as it is", () => {
    expect(prettyJson('{"a":[1]}')).toBe('{\n  "a": [\n    1\n  ]\n}');
    expect(prettyJson("{broken")).toBe("{broken");
  });
  it("take the file name without a path", () => {
    expect(attachmentName("attachment; filename=\"_.csv\"; filename*=UTF-8''%E8%A1%A8.csv")).toBe("表.csv");
    expect(attachmentName("attachment; filename=\"a.csv\"; filename*=UTF-8''..%2F..%2Fx.csv")).toBe("x.csv");
    expect(attachmentName("attachment; filename=\"a.csv\"; filename*=UTF-8''%E8")).toBe("a.csv");
    expect(attachmentName(null)).toBe("file");
  });
  it("compute a SHA-256", async () => {
    expect(await sha256Of(new TextEncoder().encode("abc"))).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });
});

describe("a download", () => {
  it("uses the session, is not cached, and carries the name, type and digest that the server sent", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    const file = await fetchFile(session, "/control/x", async (url, init) => {
      calls.push({ url: String(url), init });
      return new Response("a,b", { headers: { "Content-Type": "text/csv", "X-PADOS-SHA256": "a".repeat(64), "Content-Disposition": 'attachment; filename="t.csv"' } });
    });
    expect({ ...file, data: new TextDecoder().decode(file.data) }).toEqual({ name: "t.csv", mediaType: "text/csv", sha256: "a".repeat(64), data: "a,b" });
    expect(calls[0].init).toMatchObject({ credentials: "same-origin", cache: "no-store" });
    expect(new Headers(calls[0].init?.headers).get("X-PADOS-Control-Token")).toBeNull();
  });
  it("keeps the server's refusal code in both of its shapes", async () => {
    const refused = (status: number, body: unknown): Promise<unknown> =>
      fetchFile(session, "/x", async () => Response.json(body, { status })).catch((error: unknown) => error);
    expect(await refused(409, { error: { code: "ARTIFACT_INTEGRITY_MISMATCH", request_id: "srv-1" } })).toMatchObject({ code: "ARTIFACT_INTEGRITY_MISMATCH", requestId: "srv-1", status: 409 });
    expect(await refused(404, { detail: { code: "FILE_NOT_FOUND", message: "the batch has no such file" } })).toMatchObject({ code: "FILE_NOT_FOUND" });
    expect(await refused(502, "not an object")).toBeInstanceOf(HttpError);
  });
  it("never leaves a copy of the page that is served from another host", async () => {
    vi.stubGlobal("location", { hostname: "pados.example.com" });
    const fetcher = vi.fn();
    await expect(fetchFile(session, "/x", fetcher)).rejects.toThrow("LOCAL_ONLY");
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("tells a lost connection from a refusal", async () => {
    await expect(fetchFile(session, "/x", async () => { throw new TypeError("offline"); })).rejects.toMatchObject({ outcome: "NETWORK_ERROR" });
  });
});
