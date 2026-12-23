// SPDX-License-Identifier: AGPL-3.0-only
// The calls of the goal, monitor, decision, recovery and settings pages. Every change answers with the goal page as it is
// now, so a page never shows a state it computed itself.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { SuggestedTask, Suggestions } from "./task-suggestions";
import type { DecisionItem, FactoryRun, FactoryRunDetail, Goal, GoalMapData, GoalOutcome, GoalPage, GoalText, RecoveryItem, RunAction, RunsView, SettingsView, TaskText } from "./work-types";

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const goalsPath = (projectId: string): string => `/control/projects/${id(projectId)}/goals`;
const send = <T>(auth: ControlAuth, path: string, body: unknown, f?: Fetcher, method = "POST"): Promise<T> =>
  controlRequest<T>(path, auth, { method, body: JSON.stringify(body) }, f);

export const listGoals = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ goals: Goal[] }> => controlRequest(goalsPath(projectId), auth, {}, f);
export const createGoal = (auth: ControlAuth, projectId: string, text: GoalText, key: string, f?: Fetcher): Promise<{ goal: Goal }> =>
  send(auth, goalsPath(projectId), { ...text, idempotency_key: key }, f);
export const goalMap = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<GoalMapData> => controlRequest(`/control/projects/${id(projectId)}/goal-map`, auth, {}, f);

export type GoalClient = {
  read: () => Promise<GoalPage>;
  edit: (text: GoalText, expectedHash: string) => Promise<GoalPage>;
  confirm: (expectedHash: string) => Promise<GoalPage>;
  archive: (expectedHash: string) => Promise<GoalPage>;
  achieve: (expectedHash: string, outcome: GoalOutcome, note: string, openWorkSeen: boolean) => Promise<GoalPage>;
  addTask: (text: TaskText, parentId: string | null, key: string) => Promise<GoalPage>;
  editTask: (taskId: string, text: TaskText, revision: number) => Promise<GoalPage>;
  moveTask: (taskId: string, parentId: string | null, position: number, revision: number) => Promise<GoalPage>;
  archiveTask: (taskId: string, revision: number) => Promise<GoalPage>;
  restoreTask: (taskId: string, revision: number) => Promise<GoalPage>;
  reportTask: (taskId: string, done: boolean, revision: number) => Promise<GoalPage>;
  addDependency: (taskId: string, dependsOnId: string) => Promise<GoalPage>;
  removeDependency: (taskId: string, dependsOnId: string) => Promise<GoalPage>;
  submitPlan: (digest: string, key: string) => Promise<GoalPage>;
  startPlan: (planId: string) => Promise<GoalPage>;
  withdrawPlan: (planId: string) => Promise<GoalPage>;
  suggest: () => Promise<Suggestions>;
  saveSuggestions: (tasks: SuggestedTask[], key: string) => Promise<GoalPage>;
};

export function goalClient(auth: ControlAuth, projectId: string, goalId: string, f?: Fetcher): GoalClient {
  const root = `${goalsPath(projectId)}/${id(goalId)}`;
  const task = (taskId: string, verb: string): string => `${root}/tasks/${id(taskId)}/${verb}`;
  const post = (path: string, body: unknown = {}): Promise<GoalPage> => send<GoalPage>(auth, path, body, f);
  return {
    read: () => controlRequest<GoalPage>(root, auth, {}, f),
    edit: (text, expectedHash) => post(`${root}/edit`, { ...text, expected_hash: expectedHash }),
    confirm: (expectedHash) => post(`${root}/confirm`, { expected_hash: expectedHash }),
    archive: (expectedHash) => post(`${root}/archive`, { expected_hash: expectedHash }),
    achieve: (expectedHash, outcome, note, openWorkSeen) => post(`${root}/achieve`, { expected_hash: expectedHash, outcome, note, open_work_seen: openWorkSeen }),
    addTask: (text, parentId, key) => post(`${root}/tasks`, { ...text, parent_id: parentId, idempotency_key: key }),
    editTask: (taskId, text, revision) => post(task(taskId, "edit"), { ...text, expected_revision: revision }),
    moveTask: (taskId, parentId, position, revision) => post(task(taskId, "move"), { parent_id: parentId, position, expected_revision: revision }),
    archiveTask: (taskId, revision) => post(task(taskId, "archive"), { expected_revision: revision }),
    restoreTask: (taskId, revision) => post(task(taskId, "restore"), { expected_revision: revision }),
    reportTask: (taskId, done, revision) => post(task(taskId, "report"), { done, expected_revision: revision }),
    addDependency: (taskId, dependsOnId) => post(task(taskId, "dependencies"), { depends_on_id: dependsOnId }),
    removeDependency: (taskId, dependsOnId) => post(task(taskId, "dependencies/remove"), { depends_on_id: dependsOnId }),
    submitPlan: (digest, key) => post(`${root}/plans`, { expected_digest: digest, idempotency_key: key }),
    startPlan: (planId) => post(`${root}/plans/${id(planId)}/start`),
    withdrawPlan: (planId) => post(`${root}/plans/${id(planId)}/withdraw`),
    suggest: () => send<Suggestions>(auth, `${root}/tasks/suggest`, {}, f),
    saveSuggestions: (tasks, key) => post(`${root}/tasks/save-suggestions`, { tasks, idempotency_key: key }),
  };
}

export const liveRuns = (auth: ControlAuth, f?: Fetcher): Promise<RunsView> => controlRequest("/control/runs", auth, {}, f);
export const factoryRuns = (auth: ControlAuth, f?: Fetcher): Promise<{ runs: FactoryRun[]; truncated: boolean; supervisor?: string }> => controlRequest("/control/factory-runs", auth, {}, f);
export const factoryRun = (auth: ControlAuth, runId: string, f?: Fetcher): Promise<{ run: FactoryRunDetail }> => controlRequest(`/control/factory-runs/${id(runId)}`, auth, {}, f);
export const decisionQueue = (auth: ControlAuth, f?: Fetcher): Promise<{ items: DecisionItem[]; truncated: boolean }> => controlRequest("/control/decisions", auth, {}, f);
export const recoveryItems = (auth: ControlAuth, f?: Fetcher): Promise<{ items: RecoveryItem[]; truncated: boolean; recent_days: number }> => controlRequest("/control/recovery", auth, {}, f);
export const settingsView = (auth: ControlAuth, f?: Fetcher): Promise<SettingsView> => controlRequest("/control/settings", auth, {}, f);
export const changeSetting = (auth: ControlAuth, key: string, value: string | null, revision: number, f?: Fetcher): Promise<SettingsView> =>
  send(auth, `/control/settings/${id(key)}`, { value, expected_revision: revision }, f, "PUT");

/** Only a path the server offered for this item, on this API's own ``/control`` routes. */
export const runAction = (auth: ControlAuth, action: RunAction, key: string, f?: Fetcher): Promise<unknown> =>
  action.path.startsWith("/control/") ? send(auth, action.path, action.path.endsWith("/step") ? { idempotency_key: key } : {}, f)
    : Promise.reject(new Error("ACTION_PATH_REFUSED"));
