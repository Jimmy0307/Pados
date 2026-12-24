// SPDX-License-Identifier: AGPL-3.0-only
// Schedules (pados.schedules): what the server stores, and the form as it is sent. When a schedule is due is worked out
// on the server only; the page shows the times it gets.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { KindInputs, Label } from "./work-kinds";

export type Repeat = "DAILY" | "WEEKLY" | "ONCE";
export type Trigger = "TIME" | "DOCUMENT";
export type Late = "RUN_ONCE" | "SKIP";
export type TimeRule = { repeat: Repeat; at: string; zone: string; weekdays: number[]; on: string | null };
export type ScheduleRun = {
  id: string; due_at: string; document_version: number | null; state: string; code: string | null; missed: number; request_id: string | null; approved: boolean | null;
  created_at: string; settled_at: string | null; expires_at: string | null; loop_id: string | null; loop_status: string | null;
};
export type Schedule = {
  id: string; project_id: string; project_name: string; project_archived: boolean; title: string; text: string; work_kind: string; kind_label: Label | null; input_lines: string[];
  trigger: Trigger; rule: TimeRule | null; document_id: string | null; document_title: string | null; document_seen: number | null; late: Late; wait_hours: number; ends_on: string | null;
  max_requests: number | null; asked: number; next_run_at: string | null; upcoming: string[]; status: "ACTIVE" | "PAUSED" | "ENDED"; status_code: string | null; revision: number; created_at: string; history: ScheduleRun[];
};
export type Runner = { state: string; error: string | null };
export type ScheduleList = { schedules: Schedule[]; runner: Runner };

export type ScheduleForm = {
  title: string; text: string; kind: string; trigger: Trigger; repeat: Repeat; at: string; weekdays: number[]; on: string; zone: string;
  document: string; late: Late; wait: string; ends: string; max: string;
};
export type ScheduleBody = {
  title: string; text: string; work_kind: string; inputs: KindInputs; trigger: Trigger; repeat: string; at: string; weekdays: number[]; on: string | null;
  time_zone: string; document_id: string | null; late: Late; wait_hours: number; ends_on: string | null; max_requests: number | null;
};

export const ownZone = (): string => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
export const newForm = (kind: string, zone: string = ownZone()): ScheduleForm =>
  ({ title: "", text: "", kind, trigger: "TIME", repeat: "DAILY", at: "08:00", weekdays: [], on: "", zone, document: "", late: "RUN_ONCE", wait: "24", ends: "", max: "" });

/** Only what belongs to the chosen trigger is sent; the server refuses a mixture. */
export function scheduleBody(form: ScheduleForm, inputs: KindInputs): ScheduleBody {
  const timed = form.trigger === "TIME";
  return { title: form.title.trim(), text: form.text.trim(), work_kind: form.kind, inputs, trigger: form.trigger, repeat: timed ? form.repeat : "", at: timed ? form.at : "",
    weekdays: timed && form.repeat === "WEEKLY" ? [...form.weekdays].sort((a, b) => a - b) : [], on: timed && form.repeat === "ONCE" ? form.on || null : null,
    time_zone: timed ? form.zone.trim() : "", document_id: timed ? null : form.document || null, late: form.late, wait_hours: Number(form.wait), ends_on: form.ends || null, max_requests: form.max ? Number(form.max) : null };
}

const whole = (value: string, low: number, high: number): boolean => /^\d+$/.test(value) && Number(value) >= low && Number(value) <= high;

export function formReady(form: ScheduleForm): boolean {
  const when = form.trigger === "DOCUMENT" ? Boolean(form.document)
    : Boolean(form.at && form.zone.trim()) && (form.repeat !== "WEEKLY" || form.weekdays.length > 0) && (form.repeat !== "ONCE" || Boolean(form.on));
  return Boolean(form.title.trim() && form.kind) && when && whole(form.wait, 1, 720) && (!form.max || whole(form.max, 1, 10_000));
}

/** Requests that wait first, then the next times: what the today and monitor pages show. */
export function soon(schedules: readonly Schedule[], most = 5): Schedule[] {
  const waits = (item: Schedule): boolean => item.history[0]?.state === "ASKED";
  return schedules.filter((item) => !item.project_archived && (waits(item) || (item.status === "ACTIVE" && item.next_run_at !== null)))
    .sort((a, b) => Number(waits(b)) - Number(waits(a)) || String(a.next_run_at ?? "").localeCompare(String(b.next_run_at ?? ""))).slice(0, most);
}

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const list = (found: Partial<ScheduleList>): ScheduleList => ({ schedules: found.schedules ?? [], runner: found.runner ?? { state: "NOT_STARTED", error: null } });

export const allSchedules = (auth: ControlAuth, f?: Fetcher): Promise<ScheduleList> => controlRequest<Partial<ScheduleList>>("/control/schedules", auth, {}, f).then(list);
export const projectSchedules = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<ScheduleList> =>
  controlRequest<Partial<ScheduleList>>(`/control/projects/${id(projectId)}/schedules`, auth, {}, f).then(list);
export const createSchedule = (auth: ControlAuth, projectId: string, body: ScheduleBody, key: string, f?: Fetcher): Promise<{ schedule: Schedule }> =>
  controlRequest(`/control/projects/${id(projectId)}/schedules`, auth, { method: "POST", body: JSON.stringify({ ...body, idempotency_key: key }) }, f);
export const changeSchedule = (auth: ControlAuth, schedule: Pick<Schedule, "id" | "revision">, verb: "pause" | "resume" | "delete", f?: Fetcher): Promise<unknown> =>
  controlRequest(`/control/schedules/${id(schedule.id)}/${verb}`, auth, { method: "POST", body: JSON.stringify({ expected_revision: schedule.revision }) }, f);
