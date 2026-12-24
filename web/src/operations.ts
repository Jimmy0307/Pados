// SPDX-License-Identifier: AGPL-3.0-only
// 維運 (Operations): what the /control/operations routes return, and the exact terminal commands the page shows for what
// a browser does not do (create, encrypt, restore a backup) or may not do with a paired session (delete files).
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";

type Fetcher = typeof fetch;

export type HealthCheck = { name: string; required: boolean; status: string; reason: string | null; latency_ms: number | null };
export type Health = { status: string; version: string; checks: HealthCheck[] };
export type OperationsSummary = {
  logs: { directory: string; max_bytes: number; max_files: number; limit_per_component_bytes: number; earlier_files: number;
    components: Array<{ component: string; files: number; bytes: number }>; settings: string[] };
  metrics: { endpoint: string; format: string; declared: number; samples: number; rejected: number };
};
export type ProjectUsage = { project_id: string; name: string; document_bytes: number | null; original_bytes?: number | null; evidence_bytes: number | null;
  used_bytes: number | null; budget_bytes: number | null; state: string };
export type ModelCache = { cache: string; source: string; status: string; bytes: number | null };
export type StorageUsage = { policy_status: string; projects: ProjectUsage[]; evidence_without_known_job_bytes: number | null;
  truncated: boolean; model_caches: ModelCache[] };
export type CleanupPreview = { generated_at: string; expires_at: string; plan_hash: string; items: number; bytes: number;
  classes: Array<{ class: string; items: number; bytes: number }>;
  files: Array<{ class: string; name: string; bytes: number; age_seconds: number }>; files_not_listed: number;
  windows_seconds: { r0: number; r1: number } };
export type CleanupResult = { deleted: number; bytes_freed: number; not_deleted: Array<{ class: string; name: string; status: string }> };
export type BackupSet = { name: string; kind: "PLAIN" | "ENCRYPTED"; bytes: number; modified_at: string };
export type Backups = { directory: string; cold_storage_configured: boolean;
  listing: { status: string; sets: BackupSet[]; unfinished: string[]; truncated: boolean } };
export type BackupCheck = { name: string; kind: string; result: string; content_checked: boolean };
export type Duplicates = { files_compared: number; complete: boolean; groups_found: number; extra_bytes: number };
export type AuditEvent = { seq: number; occurred_at: string; event_type: string; outcome: string; reason: string | null;
  subject_kind: string | null; subject_id: string | null; provider_id: string | null; surface: string; occurrences: number };
export type AuditPage = { available: boolean; events: AuditEvent[]; waiting_bytes: number; next_before: number | null };
export type AuditFilter = { eventType: string; outcome: string; subject: string; since: string };

export const AUDIT_EVENT_TYPES = ["PAIRING_CODE_CREATED", "DEVICE_PAIRED", "DEVICE_REVOKED", "SESSION_CREATED", "SESSION_REVOKED",
  "SESSION_EXPIRED", "SSO_SIGN_IN", "REMOTE_SIGN_IN", "REMOTE_SESSION_CREATED", "REMOTE_JOB_CONTROL", "STEP_UP_REQUESTED", "STEP_UP_VERIFIED",
  "ENROLLMENT_STARTED", "ENROLLMENT_DESCRIBED", "AUDIT_SPOOL_DAMAGED"] as const;
export const AUDIT_OUTCOMES = ["SUCCEEDED", "REFUSED", "FAILED"] as const;
export const NO_FILTER: AuditFilter = { eventType: "", outcome: "", subject: "", since: "" };

const BASE = "/control/operations";

export const operationsHealth = (auth: ControlAuth, f?: Fetcher): Promise<Health> =>
  controlRequest<{ health: Health }>(`${BASE}/health`, auth, {}, f).then((body) => body.health);
export const operationsSummary = (auth: ControlAuth, f?: Fetcher): Promise<OperationsSummary> =>
  controlRequest<OperationsSummary>(`${BASE}/summary`, auth, {}, f);
export const storageUsage = (auth: ControlAuth, f?: Fetcher): Promise<StorageUsage> =>
  controlRequest<StorageUsage>(`${BASE}/storage`, auth, {}, f);
export const storageDuplicates = (auth: ControlAuth, f?: Fetcher): Promise<Duplicates> =>
  controlRequest<Duplicates>(`${BASE}/storage/duplicates`, auth, {}, f);
export const cleanupPreview = (auth: ControlAuth, f?: Fetcher): Promise<CleanupPreview> =>
  controlRequest<{ plan: CleanupPreview }>(`${BASE}/storage/cleanup`, auth, {}, f).then((body) => body.plan);
export const listBackups = (auth: ControlAuth, f?: Fetcher): Promise<Backups> =>
  controlRequest<Backups>(`${BASE}/backups`, auth, {}, f);
export const verifyBackup = (auth: ControlAuth, name: string, f?: Fetcher): Promise<BackupCheck> =>
  controlRequest<{ check: BackupCheck }>(`${BASE}/backups/${encodeURIComponent(name)}/verify`, auth, { method: "POST" }, f)
    .then((body) => body.check);

/** Deletes exactly the previewed files. The server refuses when the preview is old or anything changed since. */
export const confirmCleanup = (auth: ControlAuth, plan: CleanupPreview, f?: Fetcher): Promise<CleanupResult> =>
  controlRequest<{ result: CleanupResult }>(`${BASE}/storage/cleanup`, auth,
    { method: "POST", body: JSON.stringify({ plan_hash: plan.plan_hash, generated_at: plan.generated_at }) }, f)
    .then((body) => body.result);

export function auditPath(filter: AuditFilter, before: number | null = null): string {
  const query = new URLSearchParams();
  if (filter.eventType) query.set("event_type", filter.eventType);
  if (filter.outcome) query.set("outcome", filter.outcome);
  if (filter.subject.trim()) query.set("subject", filter.subject.trim());
  // The field holds this computer's date; the server compares instants.
  const since = filter.since ? new Date(`${filter.since}T00:00:00`) : null;
  if (since && !Number.isNaN(since.getTime())) query.set("since", since.toISOString());
  if (before !== null) query.set("before", String(before));
  const text = query.toString();
  return `${BASE}/identity-audit${text ? `?${text}` : ""}`;
}

export const identityAudit = (auth: ControlAuth, filter: AuditFilter, before: number | null = null, f?: Fetcher): Promise<AuditPage> =>
  controlRequest<AuditPage>(auditPath(filter, before), auth, {}, f);

const command = (...words: string[]): string => words.join(" ");
const quoted = (path: string): string => `"${path}"`;

export function backupCommands(directory: string, encrypted: boolean, today: Date): string[] {
  const day = [today.getFullYear(), today.getMonth() + 1, today.getDate()].map((part) => String(part).padStart(2, "0")).join("-");
  const separator = directory.includes("\\") ? "\\" : "/";
  const target = quoted(`${directory}${separator}pados-${day}${encrypted ? ".padosbak" : ""}`);
  return [command("pados", "down"), command("pados", "backup", "--to", target, ...(encrypted ? ["--encrypt", "--recovery-key"] : [])),
    command("pados", "up")];
}

export const cleanupCommand = (plan: CleanupPreview): string =>
  command("pados", "storage", "cleanup", "--confirm", plan.plan_hash, "--at", quoted(plan.generated_at));

export const verifyCommand = (directory: string, name: string): string =>
  command("pados", "backup", "--verify", quoted(`${directory}${directory.includes("\\") ? "\\" : "/"}${name}`));

export type Tone = "ok" | "warning" | "error" | "unknown";

export function toneOf(status: string): Tone {
  if (/^(OK|ALIVE|WITHIN_BUDGET|SUCCEEDED|VERIFIED|MEASURED|REPORTED_BY_RUNTIME)$/.test(status)) return "ok";
  if (/^(FAILED|NOT_READY|OVER_BUDGET|UNREADABLE)$/.test(status)) return "error";
  if (/^(DEGRADED|NEAR_BUDGET|REFUSED|PARTIAL)$/.test(status)) return "warning";
  return "unknown";
}
