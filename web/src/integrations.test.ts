// SPDX-License-Identifier: AGPL-3.0-only
// 外部整合: the page reads one route and writes nothing, nothing looks "passed", and a template keeps the mark of every
// value that is missing or wrong.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LocaleContext } from "./i18n";
import { fill, fits, readIntegrations, toneOfIntegration, type InputField, type Integration, type Integrations, type Values } from "./integrations";
import { IntegrationsPage, IntegrationsView } from "./integrations-page";
import { SETTINGS_SECTIONS } from "./settings-sections";

const field = (name: string, pattern: string, value = ""): InputField => ({ name, example: "example-1", pattern, value });
const item = (changes: Partial<Integration> = {}): Integration => ({
  integration_id: "entra", label: "SIMULATED_PASS", live: "NOT_LIVE_VALIDATED", evidence: ["tests/x.py::test_a"], runbook: "docs/setup.md", acceptance: "python accept.py oidc",
  templates: [{ template_id: "oidc.json", format: "json", text: '{"id": "<client_id>", "keep": "<two words>"}' }], fields: [field("client_id", "[!-~]{1,20}")], edited_on: null,
  state: "NOT_CONFIGURED", entries: [{ entry_id: "entra", state: "NOT_CONFIGURED", code: null, reason: null, missing: [{ code: "SETTING_NOT_SET", name: "PADOS_IDENTITY_OIDC_CONFIG" }], facts: {} }], ...changes,
});
const html = (element: ReactElement, locale: "en" | "zh-TW" = "en"): string => renderToStaticMarkup(createElement(LocaleContext.Provider, { value: locale }, element));
const view = (data: Integration, locale: "en" | "zh-TW" = "en"): string =>
  html(createElement(IntegrationsView, { data: { runbook: "docs/runbook.md", integrations: [data] }, onOpenModels: () => undefined }), locale);

describe("templates", () => {
  const json = { template_id: "a", format: "json", text: '{"path": "<folder>"}' };
  const folder = field("folder", "[^\"]{2,40}");

  it("escape a value for JSON and leave it alone in a settings file", () => {
    expect(JSON.parse(fill(json, [folder], { folder: "C:\\pados\\files" }))).toEqual({ path: "C:\\pados\\files" });
    expect(fill({ ...json, format: "env", text: "A=<folder>/x" }, [folder], { folder: "C:\\pados" })).toBe("A=C:\\pados/x");
  });

  it("keep the mark of an empty, wrong or unknown value", () => {
    for (const values of [{} as Values, { folder: "" }, { folder: 'a"b' }]) expect(fill(json, [folder], values)).toBe(json.text);
    expect(fill({ ...json, text: "<other> <two words>" }, [folder], { other: "x" })).toBe("<other> <two words>");
    expect(fill(json, [{ ...folder, value: "/srv" }], {})).toBe('{"path": "/srv"}');
  });

  it("check the whole value against the pattern", () => {
    expect([fits(field("a", "a|b"), "a"), fits(field("a", "a|b"), "ab"), fits(field("a", "a"), "")]).toEqual([true, false, true]);
  });
});

describe("the page", () => {
  it("reads one route with GET", async () => {
    const calls: Array<[string, string]> = [];
    const answer: Integrations = { runbook: "r", integrations: [] };
    const fetcher = (async (url: RequestInfo | URL, init?: RequestInit) => {
      calls.push([String(url), init?.method ?? "GET"]);
      return new Response(JSON.stringify(answer), { status: 200, headers: { "Content-Type": "application/json" } });
    }) as typeof fetch;
    vi.stubGlobal("location", { hostname: "127.0.0.1" });
    try { expect(await readIntegrations("synthetic", fetcher)).toEqual(answer); } finally { vi.unstubAllGlobals(); }
    expect(calls).toHaveLength(1);
    expect(calls[0][0]).toContain("/control/integrations");
    expect(calls[0][1]).toBe("GET");
  });

  it("names what is missing, the label, its evidence and the documents", () => {
    const text = view(item());
    for (const part of ["PADOS_IDENTITY_OIDC_CONFIG", "This setting is empty.", "SIMULATED_PASS", "NOT_LIVE_VALIDATED", "tests/x.py::test_a", "docs/setup.md", "docs/runbook.md", "python accept.py oidc"]) expect(text).toContain(part);
    expect(view(item(), "zh-TW")).toContain("此設定是空的。");
  });

  it("shows nothing as passed, whatever the state is", () => {
    for (const state of ["CONFIGURED", "NOT_CONFIGURED", "INVALID"]) expect(view(item({ state }))).not.toContain("control-status-ok");
    expect(["CONFIGURED", "SIMULATED_PASS", "ADAPTER_READY", "NOT_LIVE_VALIDATED", "INVALID"].map(toneOfIntegration)).toEqual(["unknown", "unknown", "unknown", "warning", "error"]);
  });

  it("shows the code and the reason of a refused configuration, also one it does not know", () => {
    const text = view(item({ state: "INVALID", entries: [{ entry_id: "x", state: "INVALID", code: "OIDC_CONFIG_INVALID", reason: "schema", missing: [{ code: "NEW_CODE", name: "" }], facts: { stand_in: true } }] }));
    for (const part of ["OIDC_CONFIG_INVALID", "schema", "NEW_CODE", "yes"]) expect(text).toContain(part);
  });

  it("links to the page that edits a connection only when a browser may edit it", () => {
    expect(view(item({ edited_on: "providers" }))).toContain("Open AI models &amp; connections");
    expect(view(item())).not.toContain("Open AI models");
  });

  it("is linked from the settings and asks for access first", () => {
    expect(SETTINGS_SECTIONS.find((section) => section.page === "integrations")?.title).toBe("nav.integrations");
    expect(html(createElement(IntegrationsPage, { auth: "", onOpenModels: () => undefined }))).not.toContain("data-testid=\"integrations\"");
  });
});
