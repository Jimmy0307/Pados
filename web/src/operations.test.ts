// SPDX-License-Identifier: AGPL-3.0-only
// 維運: a paired browser never gets a delete button, the confirmation carries exactly the previewed plan, and the page
// never offers a field for a passphrase.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { LocaleContext } from "./i18n";
import {
  auditPath, backupCommands, cleanupCommand, confirmCleanup, NO_FILTER, toneOf, verifyBackup, verifyCommand, type AuditPage, type CleanupPreview, type Health,
} from "./operations";
import { AuditView } from "./operations-audit";
import { CreateHelp } from "./operations-backups";
import { CleanupView, HealthView, StorageView } from "./operations-page";

const plan: CleanupPreview = {
  generated_at: "2026-12-23T01:00:00+00:00", expires_at: "2026-12-23T01:15:00+00:00", plan_hash: "a".repeat(64), items: 1, bytes: 2048,
  classes: [{ class: "runtime_logs", items: 1, bytes: 2048 }, { class: "runtime_cache", items: 0, bytes: 0 }],
  files: [{ class: "runtime_logs", name: "api-old.err.log", bytes: 2048, age_seconds: 9 }], files_not_listed: 0, windows_seconds: { r0: 1, r1: 2 },
};
const html = (element: ReactElement, locale: "en" | "zh-TW" = "en"): string =>
  renderToStaticMarkup(createElement(LocaleContext.Provider, { value: locale }, element));

beforeAll(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });
afterAll(() => { vi.unstubAllGlobals(); });

describe("cleanup", () => {
  it("offers a paired browser the command and no button", () => {
    const text = html(createElement(CleanupView, { plan, operator: false, busy: false, onDelete: () => undefined }));
    expect(text).not.toContain("<button");
    expect(text).toContain(`--confirm ${plan.plan_hash}`);
  });

  it("starts with the button off until the list was confirmed", () => {
    const text = html(createElement(CleanupView, { plan, operator: true, busy: false, onDelete: () => undefined }));
    expect(text).toMatch(/<button[^>]*disabled/);
    expect(text).toContain("api-old.err.log");
  });

  it("sends exactly the preview's hash and time, once, with the control token", async () => {
    const calls: Array<[string, RequestInit]> = [];
    const fetcher = (async (url: RequestInfo | URL, init?: RequestInit) => {
      calls.push([String(url), init || {}]);
      return new Response(JSON.stringify({ status: "ok", result: { deleted: 1, bytes_freed: 2048, not_deleted: [] } }), { status: 200, headers: { "Content-Type": "application/json" } });
    }) as typeof fetch;
    expect((await confirmCleanup("synthetic", plan, fetcher)).deleted).toBe(1);
    expect(calls).toHaveLength(1);
    expect(calls[0][0]).toContain("/control/operations/storage/cleanup");
    expect(JSON.parse(String(calls[0][1].body))).toEqual({ plan_hash: plan.plan_hash, generated_at: plan.generated_at });
  });
});

describe("commands", () => {
  const day = new Date(2026, 11, 3);
  it("follow the folder's own separator and quote it", () => {
    expect(backupCommands("C:\\my files\\backups", true, day)[1]).toBe('pados backup --to "C:\\my files\\backups\\pados-2026-12-03.padosbak" --encrypt --recovery-key');
    expect(backupCommands("/srv/backups", false, day)).toEqual(["pados down", 'pados backup --to "/srv/backups/pados-2026-12-03"', "pados up"]);
    expect(verifyCommand("/srv/backups", "x")).toBe('pados backup --verify "/srv/backups/x"');
    expect(cleanupCommand(plan)).toContain(`--at "${plan.generated_at}"`);
  });

  it("the backup section has no field for a passphrase and says why", () => {
    const text = html(createElement(CreateHelp, { directory: "/srv/backups" }));
    expect(text.match(/<input[^>]*>/g)).toEqual([expect.stringContaining('type="checkbox"')]);
    expect(text).toContain("never passes through a browser");
    expect(html(createElement(CreateHelp, { directory: "/srv/backups" }), "zh-TW")).toContain("通行密語");
  });

  it("encode a backup's name", async () => {
    let asked = "";
    const fetcher = (async (url: RequestInfo | URL) => { asked = String(url); return new Response(JSON.stringify({ check: { name: "a b", kind: "PLAIN", result: "VERIFIED", content_checked: true } }), { headers: { "Content-Type": "application/json" } }); }) as typeof fetch;
    await verifyBackup("synthetic", "a b/../c", fetcher);
    expect(asked).toContain("/backups/a%20b%2F..%2Fc/verify");
  });
});

describe("identity audit", () => {
  it("builds only the filters that are set", () => {
    expect(auditPath(NO_FILTER)).toBe("/control/operations/identity-audit");
    const path = auditPath({ eventType: "DEVICE_REVOKED", outcome: "SUCCEEDED", subject: " dev_1&x ", since: "2026-12-01" }, 40);
    const query = new URLSearchParams(path.split("?")[1]);
    expect(query.get("subject")).toBe("dev_1&x");
    expect(query.get("before")).toBe("40");
    expect(new Date(String(query.get("since"))).getTime()).toBe(new Date("2026-12-01T00:00:00").getTime());
    expect(auditPath({ ...NO_FILTER, since: "nonsense" })).not.toContain("since");
  });

  it("does not show an empty list when the database is away", () => {
    const page: AuditPage = { available: false, events: [], waiting_bytes: 512, next_before: null };
    expect(html(createElement(AuditView, { page }))).toContain("512 B");
    expect(html(createElement(AuditView, { page }))).not.toContain("No record matches");
  });
});

describe("status", () => {
  it("shows unknown numbers as a dash and unknown states without a verdict", () => {
    const text = html(createElement(StorageView, { usage: { policy_status: "DEFAULTS", evidence_without_known_job_bytes: 0, truncated: false,
      projects: [{ project_id: "p", name: "Synthetic", document_bytes: null, evidence_bytes: 5, used_bytes: null, budget_bytes: null, state: "UNKNOWN" }],
      model_caches: [{ cache: "ollama", source: "GET /api/tags", status: "NOT_RUNNING", bytes: null }] } }));
    expect(text).toContain("<td>—</td>");
    expect(toneOf("UNKNOWN")).toBe("unknown");
    expect(toneOf("NOT_CONFIGURED")).toBe("unknown");
    expect(toneOf("NOT_READY")).toBe("error");
  });

  it("names the reason of a failed check", () => {
    const health: Health = { status: "NOT_READY", version: "1", checks: [{ name: "database", required: true, status: "FAILED", reason: "DATABASE_UNAVAILABLE", latency_ms: null }] };
    expect(html(createElement(HealthView, { health }))).toContain("DATABASE_UNAVAILABLE");
  });
});
