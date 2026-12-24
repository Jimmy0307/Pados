// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { chosenFolder, LANES, levelOf, listed, lowerFiles, MAX_FILES, sendFiles, tooLarge, type FileResult, type FolderFile, type Transport } from "./folder-import";
import { HttpError } from "./http";
import type { Job } from "./knowledge-api";
import type { PlannedFile } from "./knowledge-library-api";
import { findQuote, markedPieces, quoteBoxes } from "./quote-place";

const formats = [{ label: "Markdown", extensions: [".md"], max_bytes: 100, needs_ocr: false }];

function picked(path: string, body = "x"): File {
  const file = new File([body], path.split("/").pop() ?? path);
  Object.defineProperty(file, "webkitRelativePath", { value: path });
  return file;
}
const at = (path: string): FolderFile => ({ path, file: new File(["x"], path) });
const job = (value: Partial<Job>): Job => ({ id: "j", status: "SUCCEEDED", error_code: null, warnings: [], ...value }) as Job;
const refusal = (status: number, code: string): HttpError => new HttpError("SERVER_ERROR", status, code, "r", false, "NO", null);
const target = { auth: "token", project: "p", folder: "F", levelOf: () => "INTERNAL" as const, digestOf: (path: string) => `digest of ${path}` };

async function run(files: FolderFile[], transport: Partial<Transport>, stopped = (): boolean => false, closed = stopped): Promise<{ results: FileResult[]; error: unknown }> {
  const results: FileResult[] = [];
  let error: unknown = null;
  await sendFiles(target, files, (result) => results.push(result), { stopped, closed }, { send: async () => ({ job: job({}) }), look: async () => ({ job: job({}) }), wait: async () => undefined, ...transport }).catch((caught: unknown) => { error = caught; });
  return { results, error };
}

describe("a chosen folder", () => {
  it("names files below the folder, sorted, and leaves hidden ones out", () => {
    const folder = chosenFolder([picked("Notes/b.md"), picked("Notes/sub/a.md"), picked("Notes/.git/config"), picked("Notes/a.md")]);
    expect([folder?.name, folder?.files.map((item) => item.path), folder?.hidden]).toEqual(["Notes", ["a.md", "b.md", "sub/a.md"], 1]);
    expect(chosenFolder([])).toBeNull();
    expect(tooLarge({ name: "a", hidden: 0, files: Array.from({ length: MAX_FILES + 1 }, () => at("a.md")) })).toBe(true);
  });

  it("reads only files the server would take", async () => {
    const found = await listed([at("a.md"), at("a.exe")], formats, () => undefined);
    expect(found[0].sha256).toBe("2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881");
    expect(found[1].sha256).toBe("0".repeat(64));
  });

  it("gives one result for each file and goes on after a refused one", async () => {
    const { results, error } = await run([at("a.md"), at("b.md"), at("c.md")], {
      send: async (_a, _p, _f, path) => { if (path === "b.md") throw refusal(409, "KNOWLEDGE_ALREADY_IN_PROJECT"); return { job: job({ id: path, status: "QUEUED" }) }; },
      look: async (_a, _p, id) => ({ job: id === "c.md" ? job({ status: "FAILED", error_code: "KNOWLEDGE_NO_TEXT" }) : job({}) }) });
    expect(error).toBeNull();
    expect(Object.fromEntries(results.map((item) => [item.path, item.code]))).toEqual({ "a.md": null, "b.md": "KNOWLEDGE_ALREADY_IN_PROJECT", "c.md": "KNOWLEDGE_NO_TEXT" });
  });

  it("knows the changed files whose document has a lower level than the chosen one", () => {
    const file = (path: string, state: PlannedFile["state"], classification: PlannedFile["classification"]): PlannedFile => ({ path, state, classification, same_as: null, code: null, document_id: "d", removed_before: false });
    const files = [file("low.md", "CHANGED", "INTERNAL"), file("same.md", "CHANGED", "RESTRICTED"), file("new.md", "NEW", null), file("left.md", "UNCHANGED", null)];
    const lower = lowerFiles(files, "RESTRICTED");
    expect(lower.map((item) => item.path)).toEqual(["low.md"]);
    expect(lowerFiles(files, "INTERNAL")).toEqual([]);
    const levels = (choice: "KEEP" | "RAISE"): string[] => files.map((item) => levelOf(lower, "RESTRICTED", choice)(item.path));
    expect(levels("KEEP")).toEqual(["INTERNAL", "RESTRICTED", "RESTRICTED", "RESTRICTED"]);
    expect(new Set(levels("RAISE"))).toEqual(new Set(["RESTRICTED"]));
  });

  it("waits while the queue is full and never has more than a few files on the way", async () => {
    let [refusals, active, most] = [3, 0, 0];
    const files = Array.from({ length: 30 }, (_, number) => at(`${number}.md`));
    const { results } = await run(files, { send: async () => {
      if (refusals > 0) { refusals -= 1; throw refusal(429, "KNOWLEDGE_QUEUE_FULL"); }
      active += 1; most = Math.max(most, active);
      await Promise.resolve();
      active -= 1;
      return { job: job({}) };
    } });
    expect(results).toHaveLength(30);
    expect(most).toBeLessThanOrEqual(LANES);
  });

  it("stops at a lost connection and keeps the results so far", async () => {
    const files = Array.from({ length: 20 }, (_, number) => at(`${number}.md`));
    let sent = 0;
    const { results, error } = await run(files, { send: async () => { sent += 1; if (sent > 5) throw new HttpError("NETWORK_ERROR", 0, "NETWORK_ERROR", "r", true, "NO"); return { job: job({}) }; } });
    expect(error).toBeInstanceOf(HttpError);
    expect(results).toHaveLength(5);
    expect(sent).toBeLessThan(5 + LANES + 1);
  });

  it("follows what the server has accepted to its end, also when another file stops the import", async () => {
    const { results, error } = await run([at("a.md"), at("b.md")], {
      send: async (_a, _p, _f, path) => { if (path === "b.md") throw refusal(503, "KNOWLEDGE_UNAVAILABLE"); return { job: job({ status: "QUEUED" }) }; } });
    expect(results.map((item) => item.path)).toEqual(["a.md"]);
    expect(error).toBeInstanceOf(HttpError);
  });

  it("sends each file with the digest of the preview; one that changed fails alone", async () => {
    const digests: (string | undefined)[] = [];
    const changed = at("b.md");
    Object.defineProperty(changed.file, "arrayBuffer", { value: async () => { throw new DOMException("changed", "NotReadableError"); } });
    const { results, error } = await run([at("a.md"), changed, at("c.md"), at("d.md")], { send: async (_a, _p, _f, path, _file, _level, digest) => {
      digests.push(digest);
      if (path === "c.md") throw refusal(409, "KNOWLEDGE_FILE_CHANGED");
      return { job: job({}) };
    } });
    expect(error).toBeNull();
    expect(digests.sort()).toEqual(["digest of a.md", "digest of c.md", "digest of d.md"]);
    expect(Object.fromEntries(results.map((item) => [item.path, item.code]))).toEqual({ "a.md": null, "b.md": "KNOWLEDGE_FILE_CHANGED", "c.md": "KNOWLEDGE_FILE_CHANGED", "d.md": null });
  });

  it("sends nothing after it was stopped", async () => {
    expect((await run([at("a.md")], {}, () => true)).results).toEqual([]);
  });
});

describe("the place of a quotation", () => {
  it("is found although spaces and line ends differ", () => {
    const text = "# Title\r\n\r\nThe  quick\r\nfox jumps.";
    const [found] = findQuote(text, "The quick fox");
    expect(text.slice(found.start, found.end)).toBe("The  quick\r\nfox");
    expect(findQuote(text, "nothing like it")).toEqual([]);
    expect(findQuote(text, " ")).toEqual([]);
  });

  it("falls back to the lines that are there", () => {
    const text = "first line of the page\nFOOTER\nsecond line of the page";
    expect(findQuote(text, "first line of the page\nsecond line of the page").map(({ start, end }) => text.slice(start, end))).toEqual(["first line of the page", "second line of the page"]);
  });

  it("shows a bounded part around the mark", () => {
    const text = `${"a".repeat(1000)}QUOTE${"b".repeat(1000)}`;
    const pieces = markedPieces(text, findQuote(text, "QUOTE"), 100);
    expect(pieces.map((piece) => piece.text).join("")).toHaveLength(100);
    expect(pieces.filter((piece) => piece.marked)).toEqual([{ text: "QUOTE", marked: true }]);
    expect(markedPieces("plain", [], 100)).toEqual([{ text: "plain", marked: false }]);
  });

  it("covers the words of a PDF page", () => {
    const item = (str: string, x: number, y: number) => ({ str, transform: [10, 0, 0, 10, x, y], width: str.length * 5, height: 10 });
    const boxes = quoteBoxes([item("Alpha beta", 0, 700), item("", 0, 0), item("gamma delta", 0, 680)], "beta gamma");
    expect(boxes).toEqual([{ left: 30, bottom: 698, width: 20, height: 12 }, { left: 0, bottom: 678, width: 25, height: 12 }]);
  });
});
