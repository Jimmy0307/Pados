// SPDX-License-Identifier: AGPL-3.0-only
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hasMessage, translator } from "./i18n";
import { memoryEn, memoryZhTW } from "./i18n/memory";
import { confirmMemory, downloadNotes, importEdits, listMemories, type MemoryDetail, type VaultEdit } from "./memory-api";
import { CONTROL_PAGES } from "./navigation";

const session = { kind: "session", csrfToken: "csrf-1" } as const;
const answer = (body: BodyInit, type = "application/json", status = 200): Response => new Response(body, { status, headers: { "Content-Type": type } });
const calls = (reply: () => Response) => vi.fn(async (_url: RequestInfo | URL, _init?: RequestInit) => reply());

beforeEach(() => vi.stubGlobal("location", { hostname: "127.0.0.1" }));
afterEach(() => vi.unstubAllGlobals());

describe("memory calls", () => {
  it("asks with only the filters that are set", async () => {
    const f = calls(() => answer("{}"));
    await listMemories(session, "p/1", { q: "備份 規則", state: "CANDIDATE", freshness: "", offset: 30 }, f);
    const url = new URL(String(f.mock.calls[0][0]), "http://x");
    expect(url.pathname).toBe("/control/projects/p%2F1/memory");
    expect(Object.fromEntries(url.searchParams)).toEqual({ limit: "30", offset: "30", q: "備份 規則", state: "CANDIDATE" });
  });

  it("confirms exactly the versions the person saw", async () => {
    const f = calls(() => answer("{}"));
    const memory = { id: "m", version: 3, replaces: { id: "o", title: "", text: "", state: "HUMAN_CONFIRMED", version: 2 } } as MemoryDetail["memory"];
    await confirmMemory("token", "p", memory, f);
    expect(JSON.parse(String(f.mock.calls[0][1]?.body))).toEqual({ version: 3, replaced_version: 2 });
  });
});

describe("Obsidian calls", () => {
  it("imports by path and by the hash of the preview, and sends no text", async () => {
    const f = calls(() => answer("{}"));
    const edit: VaultEdit = { path: "PADOS/P/Inbox/a.md", sha256: "a".repeat(64), title: "a", target: "MEMORY_CANDIDATE", status: "READY", reason: "", replaces: null, changes: [{ name: "text", before: "", after: "person text" }] };
    await importEdits(session, "p", [edit], f);
    expect(JSON.parse(String(f.mock.calls[0][1]?.body))).toEqual({ items: [{ path: edit.path, sha256: edit.sha256 }] });
  });

  it("hands over the ZIP as it came, and a refusal with its code", async () => {
    const file = await downloadNotes(session, "p", calls(() => answer("PK-bytes", "application/zip")));
    expect(await file.text()).toBe("PK-bytes");
    await expect(downloadNotes(session, "p", calls(() => answer('{"detail":"VAULT_PROJECT_ABOVE_CEILING"}', "application/json", 403)))).rejects.toMatchObject({ code: "VAULT_PROJECT_ABOVE_CEILING" });
  });
});

describe("words", () => {
  it("has every message in both languages with the same placeholders", () => {
    const holes = (text: string): string[] => (text.match(/\{\w+\}/g) ?? []).sort();
    for (const key of Object.keys(memoryEn) as (keyof typeof memoryEn)[]) expect(holes(memoryZhTW[key]), key).toEqual(holes(memoryEn[key]));
  });
  it("needs a session or the token on both pages and names them", () => {
    expect(CONTROL_PAGES.has("memory") && CONTROL_PAGES.has("obsidian")).toBe(true);
    expect(hasMessage("nav.obsidian")).toBe(true);
    expect(translator("zh-TW")("memory.check.done", { compared: 1, marked_stale: 2, not_checked: 3 })).toBe("已比對 1 筆，2 筆標為過時，3 筆無法比對。");
  });
});
