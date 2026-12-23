// SPDX-License-Identifier: AGPL-3.0-only
// Pictures and downloads: the page keeps the server's limits, says plainly what does not work, and builds no command
// from text that does not belong in one.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ChatForm } from "./chat-form";
import type { ChatModel } from "./chat-api";
import { CSRF_HEADER, type SessionAuth } from "./control-auth";
import { LocaleContext } from "./i18n";
import { KindFields } from "./kind-form";
import { Offer } from "./model-downloads";
import { pullCommand, wantedFrom, type DownloadOffer } from "./model-downloads-api";
import { FeatureRows } from "./picture-features";
import { attachPicture, pictureTokens, shrunkSize, type ChatPicture, type Feature, type Sight } from "./pictures-api";
import { formFrom, updateFrom } from "./providers-view";
import type { ProviderSettings } from "./providers-api";
import { inputsReady, sentInputs, type WorkKindView } from "./work-kinds";

const html = (element: ReactElement) => renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
const nothing = async () => undefined;

describe("a picture", () => {
  it("counts like on the server and is only made smaller", () => {
    expect([pictureTokens(64, 64), pictureTokens(2048, 2048)]).toEqual([768, 5476]);
    expect(shrunkSize(4000, 3000)).toEqual({ width: 2048, height: 1536 });
    expect(shrunkSize(10, 20)).toEqual({ width: 10, height: 20 });
  });

  it("travels as bytes with the session's CSRF header", async () => {
    vi.stubGlobal("location", { hostname: "127.0.0.1" });
    const fetcher = vi.fn(async () => new Response("{}", { status: 200 }));
    const session: SessionAuth = { kind: "session", csrfToken: "csrf-1" };
    await attachPicture(session, "c1", new Blob(["x"]), "幫浦 1.png", "", fetcher as typeof fetch);
    const [url, init] = (fetcher.mock.calls as unknown as [string, RequestInit][])[0];
    expect(url).toBe(`/control/chat/conversations/c1/pictures?file_name=${encodeURIComponent("幫浦 1.png")}`);
    expect(init.body).toBeInstanceOf(Blob);
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/octet-stream");
    expect(new Headers(init.headers).get(CSRF_HEADER)).toBe("csrf-1");
  });
});

describe("the question form with a picture", () => {
  const picture: ChatPicture = { id: "i1", name: "pump.png", origin: "MODEL", made_by: { provider_id: "p", model: "sd-turbo", prompt: "a pump", size: "256x256" }, media_type: "image/png", width: 64, height: 64, size_bytes: 9, sha256: "a" };
  const model = (pictures: Sight | null): ChatModel => ({ provider_id: "p", provider_kind: "ollama", provider_name: "Ollama", model: "m", model_ref: "r", usable: true, code: null, reasons: [], measured: true, pictures });
  const form = (pictures: Sight | null) => html(createElement(ChatForm, { auth: "t", projectId: "p", classification: "INTERNAL", models: [model(pictures)], busy: false, blocked: false, onSend: async () => true, onChoice: () => undefined,
    onOpenModels: () => undefined, onCloud: () => undefined, usedPictures: [], onChecked: () => undefined,
    pictures: { chosen: ["i1"], shown: [picture], busy: false, error: null, redrawn: "", add: nothing, addFiles: nothing, toggle: () => undefined, remove: nothing, clear: () => undefined } }));

  it("says that a model made it, and that it goes once", () => {
    const shown = form({ supported: true, basis: "RUNTIME", checked_at: null, code: null });
    expect(shown).toContain("Made by a model: sd-turbo");
    expect(shown).toContain("go with the next question only");
    expect(shown).not.toContain("picture-blocked");
  });
  it("offers a check only when nobody knows, and never when the runtime said no", () => {
    expect(form({ supported: null, basis: "UNKNOWN", checked_at: null, code: "MODEL_SIGHT_UNKNOWN" })).toContain("Check whether it sees pictures");
    const no = form({ supported: false, basis: "RUNTIME", checked_at: null, code: "MODEL_CANNOT_SEE_PICTURES" });
    expect(no).toContain("This model cannot look at pictures.");
    expect(no).not.toContain("Check whether it sees pictures");
  });
});

describe("a download", () => {
  const sha = "a".repeat(64);
  it("is an address or a model name, and only plain text becomes a command", () => {
    expect(pullCommand(wantedFrom(" qwen3-vl:2b-instruct ", sha))).toBe("pados model pull qwen3-vl:2b-instruct");
    expect(pullCommand(wantedFrom("https://example.com/m.gguf", sha))).toBe(`pados model pull https://example.com/m.gguf --sha256 ${sha}`);
    expect(wantedFrom("  ", "")).toBeNull();
    for (const text of ["m; rm -rf x", "$(x)", "https://example.com/m.gguf?a=1&b", "a`b"]) expect(pullCommand(wantedFrom(text, ""))).toBeNull();
  });
  const offer: DownloadOffer = { offer_id: "o", kind: "OLLAMA", name: "m:1b", source: "https://registry.example", digest: sha, digest_basis: "REGISTRY_MANIFEST", size_bytes: 2_000_000, licence: null, licence_text: null, has_projector: true, files: 4,
    disk: { needed_bytes: 2_000_000, free_bytes: 9_000_000, spare_bytes: 0, enough: true } };
  const shown = (change: Partial<DownloadOffer> = {}) => html(createElement(Offer, { offer: { ...offer, ...change }, busy: false, onStart: () => undefined, onClose: () => undefined }));
  it("shows size and licence, and starts only after a person agreed", () => {
    expect(shown()).toContain("the publisher states none");
    expect(shown()).toMatch(/disabled=""[^>]*>Download</);
  });
  it("cannot be agreed to without room on the disk", () => {
    const tight = shown({ disk: { ...offer.disk, enough: false } });
    expect(tight).toContain("not enough free space");
    expect(tight).not.toContain('type="checkbox"');
    const unknown = shown({ disk: { ...offer.disk, free_bytes: null, enough: null } });
    expect(unknown).toContain("check yourself that the disk has room");
    expect(unknown).toContain('type="checkbox"');
  });
});

it("says plainly what works and why the rest does not", () => {
  const off = (code: string): Feature => ({ state: "NOT_HERE", code, with: [] });
  const shown = html(createElement(FeatureRows, { features: { CHAT_PICTURES: { state: "WORKS", code: null, with: ["seeing:1b"] }, PICTURE_DRAFTS: off("SEEING_MODEL_NOT_AUTHORIZED"),
    OLLAMA_DOWNLOADS: off("OLLAMA_NOT_REACHABLE"), FILE_DOWNLOADS: { state: "WORKS", code: null, with: [], folder: "~/models" }, MAKE_PICTURES: off("NO_IMAGE_PROVIDER") } }));
  expect(shown).toContain("With: seeing:1b");
  expect(shown).toContain("not measured and authorized yet");
  expect(shown).toContain("No connection makes pictures.");
});

it("a kind of work with pictures sends only their paths", () => {
  const kind = { id: "DESCRIBE_PICTURE", inputs: [{ name: "pictures", kind: "PICTURES", label: { zh: "圖片", en: "Pictures" }, maximum: 4, help: null, required: true, formats: [], choices: [], columns: [] }] } as unknown as WorkKindView;
  expect(inputsReady(kind, { pictures: [] })).toBe(false);
  expect(sentInputs(kind, { pictures: [{ path: "a.png" }] })).toEqual({ pictures: [{ path: "a.png" }] });
  expect(html(createElement(KindFields, { auth: "t", projectId: "", kind, values: {}, onValues: () => undefined }))).toContain("Pictures");
});

it("the picture model is a setting of an OpenAI-compatible server only", () => {
  const settings: ProviderSettings = { provider_id: "p", kind: "openai_compatible", display_name: "", enabled: false, endpoint: "http://127.0.0.1:8080", contract_path: null, timeout_seconds: 60, context_window: null, capability_requirement: null,
    project_ids: ["*"], max_classification: "INTERNAL", limits: { max_concurrent_calls: 1, max_output_tokens: 1024 }, auth_env: null, image_model: "sd-turbo" };
  expect(updateFrom("openai_compatible", formFrom(settings))).toMatchObject({ update: { image_model: "sd-turbo" } });
  expect(updateFrom("ollama", formFrom(settings))).not.toHaveProperty("update.image_model");
});
