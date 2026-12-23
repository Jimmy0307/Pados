// SPDX-License-Identifier: AGPL-3.0-only
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { EnterpriseVisibility } from "./api";
import { LocaleContext } from "./i18n";
import { EnterprisePanel } from "./enterprise-panel";

/** The existing English assertions render with the English locale; the zh-TW default has its own test below. */
function renderEn(element: ReactElement): string {
  return renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
}


const enterprise: EnterpriseVisibility = {
  status: "ENTERPRISE_EXTENSION_READY",
  core: "CORE_READY",
  capabilities: [{ capability_id: "knowledge.local", capability_type: "KNOWLEDGE_RETRIEVAL", version: "1",
    execution_mode: "IN_PROCESS", max_classification: "RESTRICTED", health: "READY", state: "ENTERPRISE_CAPABILITY_READY" }],
  recent_evidence: [{ run_id: "12345678-1234-1234-1234-123456789abc", project_id: "p", provider_id: "PADOS_FILE_DIRECT_MAKER",
    execution_class: "LOCAL", package_hash: "a".repeat(64), source_ids: ["sha256:1", "sha256:2"],
    classifications: ["INTERNAL", "PUBLIC"], backends: [], reranker: {},
    authorization: { decision: "ALLOW", ceiling: "CONFIDENTIAL", withheld_count: 1 } }],
  authorization_failures: [{ kind: "EVIDENCE_WITHHELD", run_id: "12345678-1234-1234-1234-123456789abc", count: 1 }],
  projection_only: true,
  semantic_authority: "NONE",
};

describe("Enterprise panel", () => {
  it("renders nothing when the extension block is absent", () => {
    expect(renderEn(createElement(EnterprisePanel, {}))).toBe("");
  });

  it("shows capability health, provenance, provider, execution class and authorization failures", () => {
    const html = renderEn(createElement(EnterprisePanel, { enterprise }));
    expect(html).toContain("Enterprise capabilities");
    expect(html).toContain("knowledge.local");
    expect(html).toContain("PADOS_FILE_DIRECT_MAKER · On this computer · 2 sources (Internal, Public)");
    expect(html).toContain('title="EVIDENCE_WITHHELD">Evidence held back</span>');
    expect(html).toContain("Core ready");
    const localized = renderToStaticMarkup(createElement(EnterprisePanel, { enterprise }));
    expect(localized).toContain("PADOS_FILE_DIRECT_MAKER · 在這台電腦上 · 2 個來源（內部、公開）");
    expect(localized).toContain("Evidence 不等於事實");
  });
});
