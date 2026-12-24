// SPDX-License-Identifier: AGPL-3.0-only
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ControlAuth } from "./control-auth";
import { listDevices, mayWorkFor, ruleFrom, ruleValue, setTargetRule, type Device, type DeviceWork } from "./devices-api";
import { DevicesBody, deviceTone } from "./devices-page";
import { onAnotherComputer } from "./providers-view";

const auth: ControlAuth = { kind: "session", csrfToken: "csrf", deviceId: "dev" };
const device: Device = {
  node_id: "lcn-0123456789abcdef0123", name: "Second", address: "https://192.0.2.20:8765", encrypted: true, authorized: true,
  projects: ["p1"], allowed_models: ["ollama/m@1"], highest_classification: "INTERNAL", state: "STALE", reasons: [],
  last_checked: "2026-12-24T00:00:00+00:00", last_seen: "2026-12-24T00:00:00+00:00", platform: "WINDOWS", capabilities: ["SUMMARIZATION"],
  models: [{ model_id: "ollama/m@1", availability: "READY" }], load: { running: 0, queued: 0 },
  measured_resources: { measured_at: "2026-12-24T00:00:00+00:00", logical_cores: 8, ram_total_mb: 32768, ram_available_mb: 16384, gpu_status: "OK", gpus: [{ name: "GPU", vram_total_mb: 8192, vram_free_mb: null }] },
  last_receipt: null,
};
const work: DeviceWork = {
  work_id: "j1", kind: "WORKER_JOB", node_id: device.node_id, node_name: "Second", model_id: "ollama/m@1", project_id: "p1", state: "WAITING_DEVICE",
  created_at: "2026-12-24T00:00:00+00:00", updated_at: "2026-12-24T00:00:00+00:00", waiting_since: "2026-12-24T00:00:00+00:00", code: "NODE_OFFLINE", receipt_hash: null, can_cancel: true,
};
const body = (devices: Device[], jobs: DeviceWork[]): string => renderToStaticMarkup(createElement(DevicesBody, {
  view: { devices, work: jobs, rule: null, wait_seconds: 300 }, auth, names: new Map([["p1", "Project one"]]), onChanged: () => undefined }));

beforeEach(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });

describe("devices", () => {
  it("shows an old answer as old, never as connected", () => {
    const html = body([device], []);
    expect(html).toContain("近期未檢查");
    expect(html).not.toContain("已連線");
    expect(deviceTone("STALE")).toBe("warning");
  });

  it("says that the connection is lost and offers to cancel", () => {
    const html = body([device], [work]);
    expect(html).toContain("連線中斷，等待裝置");
    expect(html).toContain("取消這項工作");
    expect(body([device], [{ ...work, state: "SUCCEEDED", can_cancel: false }])).not.toContain("取消這項工作");
  });

  it("offers no button that authorizes: it shows the terminal command", () => {
    const html = body([{ ...device, authorized: false, projects: [] }], []);
    expect(html).toContain(`pados node authorize ${device.node_id} --project p1`);
    expect(html).not.toContain("收回授權");
    expect(body([], [])).toContain("pados node init");
  });

  it("shows measured memory and an unknown value as unknown", () => {
    expect(body([device], [])).toContain("RAM 可用 16.0 / 32.0 GB");
    expect(body([device], [])).toContain("GPU：可用 ? / 8.0 GB");
  });

  it("keeps the named device inside the choice", () => {
    expect(ruleFrom(ruleValue({ mode: "DEVICE_ONLY", node_id: device.node_id }))).toEqual({ mode: "DEVICE_ONLY", node_id: device.node_id });
    expect(ruleFrom("DEVICE_FIRST")).toEqual({ mode: "DEVICE_FIRST", node_id: null });
    expect(ruleFrom("anything")).toEqual({ mode: "LOCAL_ONLY", node_id: null });
    expect(mayWorkFor(device, "p1") && !mayWorkFor(device, "p2") && !mayWorkFor({ ...device, authorized: false }, "p1")).toBe(true);
  });

  it("asks for one project and writes a rule", async () => {
    vi.stubGlobal("window", { location: { hostname: "127.0.0.1" }, setTimeout, clearTimeout });
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ status: "ok", devices: [], work: [], rule: null, wait_seconds: 300 }), { status: 200 }));
    await listDevices(auth, "p 1", fetcher as unknown as typeof fetch);
    await setTargetRule(auth, "p1", "DEVICE_FIRST", null, fetcher as unknown as typeof fetch);
    const calls = fetcher.mock.calls as unknown as [string, RequestInit][];
    expect(calls[0][0]).toContain("/control/devices?project_id=p%201");
    expect(JSON.parse(String(calls[1][1].body))).toEqual({ project_id: "p1", mode: "DEVICE_FIRST", node_id: null });
    vi.unstubAllGlobals();
  });

  it("tells an address on another computer from one here", () => {
    expect(["http://192.0.2.5:1234", "http://198.51.100.2:8000/"].every(onAnotherComputer)).toBe(true);
    expect(["http://127.0.0.1:1234", "http://localhost:1", "http://[::1]:1", "", "192.168"].some(onAnotherComputer)).toBe(false);
  });
});
