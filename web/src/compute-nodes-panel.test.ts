// SPDX-License-Identifier: AGPL-3.0-only
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ComputeNodesVisibility } from "./api";
import { LocaleContext } from "./i18n";
import { ComputeNodesPanel } from "./compute-nodes-panel";

/** The existing English assertions render with the English locale; the zh-TW default has its own test below. */
function renderEn(element: ReactElement): string {
  return renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
}


const computeNodes: ComputeNodesVisibility = {
  status: "COMPUTE_NODES_CONFIGURED", projection_only: true,
  nodes: [
    { node_id: "lcn-0123456789abcdef0123", node_name: "windows-dev-node", state: "ONLINE", stale: false, authorized: true,
      platform: "WINDOWS", architecture: "amd64", capabilities: ["LOCAL_INFERENCE"],
      models: [{ model_id: "ollama/local-model@abc123def456", availability: "AVAILABLE" }],
      current_load: { running: 0, queued: 0, max_concurrent_jobs: 1, max_queue_depth: 2 },
      last_successful_check: "2026-09-30T00:00:00+00:00",
      last_execution: { run_id: "12345678-1234-1234-1234-123456789abc", model_id: "m", status: "SUCCEEDED", finished_at: "x" },
      execution_class: "LOCAL" },
    { node_id: "lcn-ffffffffffffffffffff", node_name: "mac-node", state: "OFFLINE", stale: true, authorized: false,
      capabilities: [], models: [], execution_class: "LOCAL", reason: "NODE_OFFLINE" },
  ],
};

describe("Compute nodes panel", () => {
  it("renders nothing without registered nodes", () => {
    expect(renderEn(createElement(ComputeNodesPanel, {}))).toBe("");
  });

  it("shows state, platform, capabilities, models, load, last check, last execution and reasons", () => {
    const html = renderEn(createElement(ComputeNodesPanel, { computeNodes }));
    expect(html).toContain("windows-dev-node");
    expect(html).toContain("WINDOWS amd64 · On this computer · LOCAL_INFERENCE");
    expect(html).toContain("ollama/local-model@abc123def456 (Available)");
    expect(html).toContain("load 0/1 running, 0 queued");
    expect(html).toContain("last execution run 12345678…789abc · Succeeded");
    expect(html).toContain('data-code="OFFLINE" title="OFFLINE">Offline</span>');
    expect(html).toContain('data-code="STALE" title="STALE">Out of date</span>');
    expect(html).toContain('title="NODE_OFFLINE">This computer does not answer</span>');
    const localized = renderToStaticMarkup(createElement(ComputeNodesPanel, { computeNodes }));
    expect(localized).toContain(">離線</span>");
    expect(localized).toContain("負載 執行中 0/1，排隊中 0");
    expect(localized).toContain("必須通過驗證與 CAS 才會被接受");
  });
});
