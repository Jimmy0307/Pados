// SPDX-License-Identifier: AGPL-3.0-only
// The development factory: its types, its calls, and the plan form as text. The server checks every plan again and answers
// each change with the draft or run as it is stored; approving and deciding have no call, because a terminal does them.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { FactoryRunDetail } from "./work-types";

export type FactoryCheck = { name: string; argv: string[]; timeout_seconds: number };
export type FactoryTaskPlan = { task_id: string; objective: string; depends_on: string[]; paths: string[]; checks: string[]; risk: string; worker: string; reviewer?: string };
export type FactoryPlan = { goal: string; repository: string; base: string; classification: string; max_repairs: number; max_agent_calls: number; checks: FactoryCheck[]; tasks: FactoryTaskPlan[] };
export type FactoryDraft = {
  id: string; status: string; code?: string; project_id?: string; revision?: number; written_by?: "PERSON" | "MODEL" | "ISSUE"; model?: string | null; created_at?: string; changed_at?: string;
  run_id?: string | null; refusal?: string | null; command?: string | null; plan?: FactoryPlan;
};
export type FactoryFinding = { severity: string; file: string; problem: string };
export type FactoryReceipt = {
  kind: "CHECK" | "REVIEW"; name: string; passed: boolean; file: string; sha256: string; task_id: string; attempt: string; tree: string; export_sha256: string;
  exit_code?: number | null; sources_unchanged?: boolean; stopped?: string | null; output?: string; verdict?: string | null; failure?: string | null; findings?: FactoryFinding[];
};
export type FactoryTaskState = FactoryTaskPlan & { status: string; attempts: number; problem: string | null; asks_person: boolean; commit: string | null };
export type FactoryNext = { code: string; reason?: string; actions: string[]; commands: string[] };
export type FactoryRunPage = Omit<FactoryRunDetail, "tasks"> & {
  tasks: FactoryTaskState[]; receipts: FactoryReceipt[]; skills?: Array<{ name: string; sha256: string }>; plan_digest: string; base: string; limits: { max_agent_calls: number; max_attempts_per_task: number };
  started_from?: "ISSUE" | null; wanted: string; refusal: string | null; drive: string | null; next: FactoryNext; pull_request: { url: string; repository: string; branch: string; commit: string } | null;
};
export type FactoryDiff = { files: string[]; commit: string; tree: string; characters: number; truncated: boolean; withheld: string | null; sha256: string; text: string };
export type RunAnswer = { run: FactoryRunPage; supervisor: string };

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const post = <T>(auth: ControlAuth, path: string, body: unknown, f?: Fetcher): Promise<T> => controlRequest<T>(path, auth, { method: "POST", body: JSON.stringify(body) }, f);
const runPath = (runId: string): string => `/control/factory-runs/${id(runId)}`;
const draftPath = (draftId: string): string => `/control/factory-drafts/${id(draftId)}`;

export const readRun = (auth: ControlAuth, runId: string, f?: Fetcher): Promise<RunAnswer> => controlRequest(runPath(runId), auth, {}, f);
export const readDiff = (auth: ControlAuth, runId: string, decisionId: string | null, f?: Fetcher): Promise<{ diff: FactoryDiff }> =>
  controlRequest(`${runPath(runId)}/diff${decisionId ? `?decision_id=${id(decisionId)}` : ""}`, auth, {}, f);
export type RunVerb = "start" | "stop" | "discard";
export const changeRun = (auth: ControlAuth, runId: string, verb: RunVerb, f?: Fetcher): Promise<RunAnswer> => post(auth, `${runPath(runId)}/${verb}`, {}, f);
export const listDrafts = (auth: ControlAuth, f?: Fetcher): Promise<{ drafts: FactoryDraft[] }> => controlRequest("/control/factory-drafts", auth, {}, f);
export const readDraft = (auth: ControlAuth, draftId: string, f?: Fetcher): Promise<{ draft: FactoryDraft }> => controlRequest(draftPath(draftId), auth, {}, f);
export const writeDraft = (auth: ControlAuth, projectId: string, goal: string, useModel: boolean, f?: Fetcher): Promise<{ draft: FactoryDraft }> =>
  post(auth, `/control/projects/${id(projectId)}/factory-drafts`, { goal, use_model: useModel }, f);
export const editDraft = (auth: ControlAuth, draftId: string, body: PlanEdit, revision: number, f?: Fetcher): Promise<{ draft: FactoryDraft }> => post(auth, `${draftPath(draftId)}/edit`, { ...body, revision }, f);
export const submitDraft = (auth: ControlAuth, draftId: string, revision: number, f?: Fetcher): Promise<{ draft: FactoryDraft }> => post(auth, `${draftPath(draftId)}/submit`, { revision }, f);
export const deleteDraft = (auth: ControlAuth, draftId: string, revision: number, f?: Fetcher): Promise<unknown> => post(auth, `${draftPath(draftId)}/delete`, { revision }, f);

/** Reading an issue uses the person's own sign-in at GitHub, so a terminal does it. */
export const issueCommand = (projectId: string): string => `pados factory issue NUMBER --project ${projectId}`;

/** The lists of a plan as the person edits them: one entry per line. */
export type CheckForm = { key: string; name: string; argv: string; timeout: string };
export type TaskForm = { key: string; task_id: string; objective: string; depends_on: string[]; paths: string; checks: string[]; risk: string; worker: string };
export type PlanForm = { goal: string; checks: CheckForm[]; tasks: TaskForm[]; repairs: string; calls: string };
export type PlanEdit = Pick<FactoryPlan, "goal" | "max_repairs" | "max_agent_calls" | "checks"> & { tasks: Omit<FactoryTaskPlan, "reviewer">[] };

const lines = (text: string): string[] => text.split("\n").map((line) => line.trim()).filter(Boolean);

export function planForm(plan: FactoryPlan): PlanForm {
  return {
    goal: plan.goal, repairs: String(plan.max_repairs), calls: String(plan.max_agent_calls),
    checks: plan.checks.map((check, index) => ({ key: `c${index}`, name: check.name, argv: check.argv.join("\n"), timeout: String(check.timeout_seconds) })),
    tasks: plan.tasks.map((task, index) => ({ key: `t${index}`, task_id: task.task_id, objective: task.objective, depends_on: task.depends_on, paths: task.paths.join("\n"), checks: task.checks, risk: task.risk, worker: task.worker })),
  };
}

/** An argument may hold spaces, and even a line break: a command whose text was not touched is sent as it was stored. */
export function planEdit(form: PlanForm, stored: FactoryPlan): PlanEdit {
  const kept = new Map(stored.checks.map((check) => [check.argv.join("\n"), check.argv]));
  const names = new Set(form.checks.map((check) => check.name.trim()));
  const ids = new Set(form.tasks.map((task) => task.task_id.trim()));
  return {
    goal: form.goal, max_repairs: Number(form.repairs), max_agent_calls: Number(form.calls),
    checks: form.checks.map((check) => ({ name: check.name.trim(), argv: kept.get(check.argv) ?? check.argv.split("\n").filter(Boolean), timeout_seconds: Number(check.timeout) })),
    tasks: form.tasks.map((task) => ({
      task_id: task.task_id.trim(), objective: task.objective, depends_on: task.depends_on.filter((item) => ids.has(item)), paths: lines(task.paths),
      checks: task.checks.filter((item) => names.has(item)), risk: task.risk, worker: task.worker,
    })),
  };
}

const whole = (text: string, least: number, most: number): boolean => /^\d+$/.test(text) && Number(text) >= least && Number(text) <= most;

export function planReady(form: PlanForm): boolean {
  return Boolean(form.goal.trim()) && whole(form.repairs, 0, 5) && whole(form.calls, 1, 500) && form.checks.length > 0 && form.tasks.length > 0
    && form.checks.every((check) => check.name.trim() && check.argv.trim() && whole(check.timeout, 1, 3600))
    && form.tasks.every((task) => /^[a-z0-9][a-z0-9-]{0,39}$/.test(task.task_id.trim()) && task.objective.trim() && lines(task.paths).length > 0 && task.checks.length > 0);
}

/** A renamed task or check keeps its place in the tasks that name it. */
export function renamed(form: PlanForm, list: "depends_on" | "checks", from: string, to: string): TaskForm[] {
  return form.tasks.map((task) => ({ ...task, [list]: task[list].map((item) => item === from ? to : item) }));
}
