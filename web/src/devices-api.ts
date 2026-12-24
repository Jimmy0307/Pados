// SPDX-License-Identifier: AGPL-3.0-only
// The devices (compute nodes) of the owner: what each is, and where a project's model work may run.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";

type Fetcher = typeof fetch | undefined;
export const TARGET_MODES = ["LOCAL_FIRST", "DEVICE_FIRST", "DEVICE_ONLY", "LOCAL_ONLY"] as const;
export type TargetMode = (typeof TARGET_MODES)[number];
export type TargetRule = { mode: TargetMode; node_id: string | null };
export type MeasuredGpu = { name: string; vram_total_mb: number; vram_free_mb: number | null };
export type MeasuredResources = {
  measured_at: string; logical_cores: number | null; ram_total_mb: number | null; ram_available_mb: number | null;
  gpu_status: string; gpus: MeasuredGpu[];
};
export type DeviceModel = { model_id: string; availability: string };
export type Device = {
  node_id: string; name: string | null; address: string; encrypted: boolean; authorized: boolean; projects: string[];
  allowed_models: string[]; highest_classification: string; state: string; reasons: string[];
  last_checked: string | null; last_seen: string | null; platform: string | null; capabilities: string[];
  models: DeviceModel[]; load: { running: number; queued: number } | null; measured_resources: MeasuredResources | null;
  last_receipt: { receipt_hash: string; status: string; model_id: string; finished_at: string } | null;
};
export type DeviceWork = {
  work_id: string; kind: string; node_id: string; node_name: string; model_id: string; project_id: string; state: string;
  created_at: string; updated_at: string; waiting_since: string | null; code: string | null; receipt_hash: string | null;
  can_cancel: boolean;
};
export type DevicesView = { devices: Device[]; work: DeviceWork[]; rule: TargetRule | null; wait_seconds: number };

const segment = (value: string): string => encodeURIComponent(value);
const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export const listDevices = (auth: ControlAuth, projectId: string | null = null, f?: Fetcher): Promise<DevicesView> =>
  controlRequest<DevicesView>(`/control/devices${projectId ? `?project_id=${segment(projectId)}` : ""}`, auth, {}, f);
export const checkDevice = (auth: ControlAuth, nodeId: string, f?: Fetcher): Promise<{ device: Device }> =>
  controlRequest<{ device: Device }>(`/control/devices/${segment(nodeId)}/check`, auth, post({}), f);
export const revokeDevice = (auth: ControlAuth, nodeId: string, f?: Fetcher): Promise<{ node_id: string }> =>
  controlRequest<{ node_id: string }>(`/control/devices/${segment(nodeId)}/revoke`, auth, post({}), f);
export const setTargetRule = (auth: ControlAuth, projectId: string, mode: TargetMode, nodeId: string | null, f?: Fetcher): Promise<{ rule: TargetRule }> =>
  controlRequest<{ rule: TargetRule }>("/control/devices/rule", auth, post({ project_id: projectId, mode, node_id: nodeId }), f);
export const cancelWork = (auth: ControlAuth, workId: string, f?: Fetcher): Promise<unknown> =>
  controlRequest<unknown>(`/control/jobs/${segment(workId)}/cancel`, auth, post({}), f);

/** The device that ``DEVICE_ONLY`` names is part of the choice, so one select offers all of it. */
export const ruleValue = (rule: TargetRule | null): string => rule?.mode === "DEVICE_ONLY" ? `DEVICE_ONLY:${rule.node_id ?? ""}` : rule?.mode ?? "LOCAL_FIRST";
export function ruleFrom(value: string): TargetRule {
  const [name, nodeId] = value.split(":");
  const mode = TARGET_MODES.find((item) => item === name) ?? "LOCAL_ONLY";
  return { mode, node_id: mode === "DEVICE_ONLY" ? nodeId || null : null };
}
export const mayWorkFor = (device: Device, projectId: string): boolean => device.authorized && (device.projects.includes("*") || device.projects.includes(projectId));
export const gib = (megabytes: number | null): string => megabytes === null ? "?" : (megabytes / 1024).toFixed(1);

/** Authorizing is done at the terminal; the page only shows the words to type. */
export const authorizeCommand = (node: string, project?: string): string => `pados node authorize ${node} --project ${project ?? "<project-id>"}`;
