// SPDX-License-Identifier: AGPL-3.0-only
// The Knowledge page's rules and calls: refusals before an upload, honest job and warning texts, the raw-body upload
// with either proof, and one message for every code the server can answer.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { hasMessage, translator } from "./i18n";
import { classifyDocument, importFile, removeDocument, searchKnowledge, type Embedding, type Evidence, type Job, type KnowledgeFormat } from "./knowledge-api";
import { acceptList, allowedLevels, indexOffer, isLower, isOpen, jobText, parseTags, quoteParts, refusedFile, warningText, withEmptyPages } from "./knowledge-view";

beforeEach(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });

const t = translator("en");
const formats: KnowledgeFormat[] = [
  { label: "PDF", extensions: [".pdf"], max_bytes: 10, needs_ocr: false }, { label: "JPEG", extensions: [".jpg", ".jpeg"], max_bytes: 5, needs_ocr: true }];
const job = (value: Partial<Job>): Job => ({ id: "j", kind: "IMPORT", status: "RUNNING", stage: "EMBEDDING", progress: { done: 0, total: 0 }, file_name: "a.pdf", size_bytes: 1,
  document_id: null, outcome: null, warnings: [], error_code: null, retryable: false, attempts: 1, created_by: "p", created_at: "", finished_at: null, ...value });
const answering = (body: unknown = {}) => vi.fn<typeof fetch>(() => Promise.resolve(new Response(JSON.stringify(body), { status: 200 })));

describe("knowledge rules", () => {
  it("refuses a file the server would refuse, before sending it", () => {
    expect(acceptList(formats)).toBe(".pdf,.jpg,.jpeg");
    expect(refusedFile({ name: "A.PDF", size: 10 }, formats)).toBeNull();
    expect(refusedFile({ name: "a.pdf", size: 11 }, formats)).toBe("error.KNOWLEDGE_FILE_TOO_LARGE");
    expect(refusedFile({ name: "a.pdf", size: 0 }, formats)).toBe("error.KNOWLEDGE_FILE_EMPTY");
    expect(refusedFile({ name: "a.pdf.exe", size: 1 }, formats)).toBe("error.KNOWLEDGE_FORMAT_UNSUPPORTED");
  });

  it("names what to do with a drawing that is not read", () => {
    expect(["A.DWG", "a.dwt", "a.step", "a.STP"].map((name) => refusedFile({ name, size: 1 }, formats))).toEqual([
      "error.KNOWLEDGE_DWG_NOT_READ", "error.KNOWLEDGE_DWG_NOT_READ", "error.KNOWLEDGE_STEP_NOT_READ", "error.KNOWLEDGE_STEP_NOT_READ"]);
    expect(t("error.KNOWLEDGE_DWG_NOT_READ")).toContain("DXF");
    expect(warningText("DRAWING_TEXT_DAMAGED:3", t)).toBe("Texts with characters that could not be read (3)");
  });

  it("offers a reindex only when the usable model has not read every passage", () => {
    const embedding = (value: Partial<Embedding>): Embedding => ({ model: "m", state: "READY", component: null, index: { passages: 5, indexed: 5, other_model: 0 }, ...value });
    expect(indexOffer(embedding({}))).toBeNull();
    expect(indexOffer(embedding({ index: null }))).toBeNull();
    expect(indexOffer(embedding({ index: { passages: 5, indexed: 1, other_model: 0 } }))).toBe("knowledge.meaning.incomplete");
    expect(indexOffer(embedding({ index: { passages: 5, indexed: 1, other_model: 4 } }))).toBe("knowledge.meaning.otherModel");
    expect(indexOffer(embedding({ state: "MODEL_DIR_MISSING", index: { passages: 5, indexed: 0, other_model: 5 } }))).toBeNull();
  });

  it("offers no level below the project's", () => {
    expect(allowedLevels("CONFIDENTIAL")).toEqual(["CONFIDENTIAL", "RESTRICTED"]);
    expect([isLower("PUBLIC", "INTERNAL"), isLower("INTERNAL", "INTERNAL")]).toEqual([true, false]);
  });

  it("describes each job by its real state", () => {
    expect(jobText(job({ progress: { done: 3, total: 9 } }), t)).toBe("Indexing 3/9");
    expect(jobText(job({ status: "FAILED", error_code: "KNOWLEDGE_NO_TEXT" }), t)).toBe("No text was found in the file.");
    expect(jobText(job({ status: "FAILED", error_code: "SOMETHING_NEW" }), t)).toBe(t("error.generic"));
    expect(jobText(job({ status: "SUCCEEDED", outcome: "NEW_VERSION" }), t)).toBe("Added as a new version.");
    expect(jobText(job({ kind: "IMPORT", status: "CANCELLED", outcome: null }), t)).toContain("No document was added");
    expect(jobText(job({ kind: "IMPORT", status: "CANCELLED", outcome: "NEW_DOCUMENT" }), t)).toContain("already saved and stays");
    expect(jobText(job({ kind: "REINDEX", status: "CANCELLED", outcome: null }), t)).toContain("indexed before stays");
    expect(jobText(job({ status: "FAILED", error_code: "KNOWLEDGE_DISK_FULL" }), t)).toContain("Make room");
    expect([isOpen(job({ status: "QUEUED" })), isOpen(job({ status: "FAILED" }))]).toEqual([true, false]);
    expect(warningText("PAGES_WITHOUT_TEXT:3", t)).toBe("Pages without readable text (3)");
    expect(warningText("UNKNOWN_CODE", t)).toBe("UNKNOWN_CODE");
  });

  it("names the pages without text as a fact, and the font only where the reader saw it", () => {
    expect(warningText("NO_TEXT_ON_PAGES:1:3", t)).toBe("No text found on page 3");
    expect(warningText("NO_TEXT_ON_PAGES:3:3,7-8", t)).toBe("No text found on 3 pages: 3, 7-8");
    expect(warningText("PAGE_FONTS_MISSING:1:3", t)).toContain("Likely reason on page 3");
    expect([withEmptyPages([job({ warnings: ["TEXT_FROM_OCR"] })]), withEmptyPages([job({ warnings: ["NO_TEXT_ON_PAGES:1:3"] })])]).toEqual([0, 1]);
  });

  it("splits tags and marks the quotation by code points", () => {
    expect(parseTags("a, b，a、 ,c")).toEqual(["a", "b", "c"]);
    const evidence = { text: "😀 before quote after", start: 9, end: 14 } as Evidence;
    expect(quoteParts(evidence)).toEqual({ before: "😀 before ", quote: "quote", after: " after" });
  });

  it("has a message for every error code of the server", () => {
    const source = readFileSync(new URL("../../src/pados/project_knowledge/errors.py", import.meta.url), "utf8");
    const codes = [...source.matchAll(/^ {4}"([A-Z_]+)": \(\d{3}/gm)].map((match) => match[1]);
    expect(codes.length).toBeGreaterThan(35);
    expect(codes.filter((code) => !hasMessage(`error.${code}`))).toEqual([]);
  });
});

describe("knowledge calls", () => {
  it("sends the file as the raw body, with the control token or the session proof", async () => {
    const file = new File(["abc"], "報告.pdf");
    const fetcher = answering({ job: {} });
    await importFile("token-value", "p/1", file, { title: " T ", classification: "RESTRICTED" }, fetcher);
    const [url, init] = fetcher.mock.calls[0];
    const parsed = new URL(String(url), "http://127.0.0.1");
    expect(parsed.pathname).toBe("/control/projects/p%2F1/knowledge/imports");
    expect(Object.fromEntries(parsed.searchParams)).toEqual({ file_name: "報告.pdf", title: "T", classification: "RESTRICTED" });
    expect(init?.body).toBe(file);
    expect(init?.headers).toMatchObject({ "Content-Type": "application/octet-stream", "X-PADOS-Control-Token": "token-value" });
    await importFile({ kind: "session", csrfToken: "c" }, "p", file, { documentId: "d" }, fetcher);
    const headers = fetcher.mock.calls[1][1]?.headers as Record<string, string>;
    expect(headers["X-PADOS-CSRF"]).toBe("c");
    expect(headers["X-PADOS-Control-Token"]).toBeUndefined();
  });

  it("sends the preview's confirmation, the level and the ceiling as they are", async () => {
    const fetcher = answering();
    await removeDocument("k", "p", { document_id: "d", title: "", confirmation: "f".repeat(64), removes: { versions: 1, units: 1, evidence: 1, relationships: 0 } }, fetcher);
    await classifyDocument("k", "p", "d", "RESTRICTED", fetcher);
    await searchKnowledge("k", "p", "q", "INTERNAL", fetcher);
    expect(fetcher.mock.calls.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { confirm: true, confirmation: "f".repeat(64) }, { classification: "RESTRICTED" }, { query: "q", max_classification: "INTERNAL" }]);
  });
});
