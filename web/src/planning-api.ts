// SPDX-License-Identifier: AGPL-3.0-only
// The calls of the planning pages. A card is moved with the task report call of work-api.ts; there is no other way.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { ProductProject } from "./product-api";
import type { ImportPreview, LinkTarget, Milestone, PlanFile, PlanningPage, ProjectGoal, ProjectProgress, SearchAnswer, TextAnswer, TodayView } from "./planning-types";
import type { GoalPage } from "./work-types";

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const project = (projectId: string): string => `/control/projects/${id(projectId)}`;
const post = <T>(auth: ControlAuth, path: string, body: unknown, f?: Fetcher): Promise<T> => controlRequest<T>(path, auth, { method: "POST", body: JSON.stringify(body) }, f);

export const todayView = (auth: ControlAuth, day: string, f?: Fetcher): Promise<TodayView> => controlRequest(`/control/today?day=${id(day)}`, auth, {}, f);
/** ``expected`` is the order on the screen: a newer one is not overwritten. */
export const orderProjects = (auth: ControlAuth, day: string, order: readonly string[], expected: readonly string[], f?: Fetcher): Promise<TodayView> => post(auth, `/control/project-order?day=${id(day)}`, { order, expected }, f);
export const projectProgress = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ quiet_days: number; project: ProjectProgress; goals: ProjectGoal[] }> => controlRequest(`${project(projectId)}/progress`, auth, {}, f);
export const planningPage = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<PlanningPage> => controlRequest(`${project(projectId)}/planning`, auth, {}, f);
export const searchAll = (auth: ControlAuth, query: string, projectId: string | null, f?: Fetcher): Promise<SearchAnswer> =>
  controlRequest(`/control/search?q=${id(query)}${projectId ? `&project_id=${id(projectId)}` : ""}`, auth, {}, f);
/** Inside documents and memory records; nothing above ``ceiling`` is answered, only counted. */
export const searchText = (auth: ControlAuth, query: string, projectId: string | null, ceiling: string, f?: Fetcher): Promise<TextAnswer> =>
  controlRequest(`/control/search/text?q=${id(query)}&ceiling=${id(ceiling)}${projectId ? `&project_id=${id(projectId)}` : ""}`, auth, {}, f);

const goal = (projectId: string, goalId: string): string => `${project(projectId)}/goals/${id(goalId)}`;
export const scheduleGoal = (auth: ControlAuth, projectId: string, goalId: string, start: string | null, due: string | null, revision: number, f?: Fetcher): Promise<GoalPage> =>
  post(auth, `${goal(projectId, goalId)}/schedule`, { start_date: start, due_date: due, expected_revision: revision }, f);
export const addLink = (auth: ControlAuth, projectId: string, goalId: string, target: LinkTarget, f?: Fetcher): Promise<GoalPage> => post(auth, `${goal(projectId, goalId)}/links`, target, f);
export const removeLink = (auth: ControlAuth, projectId: string, goalId: string, linkId: string, f?: Fetcher): Promise<GoalPage> => post(auth, `${goal(projectId, goalId)}/links/remove`, { link_id: linkId }, f);

type Milestones = { milestones: Milestone[] };
export const createMilestone = (auth: ControlAuth, projectId: string, title: string, due: string | null, key: string, f?: Fetcher): Promise<Milestones> =>
  post(auth, `${project(projectId)}/milestones`, { title, due_date: due, idempotency_key: key }, f);
export const editMilestone = (auth: ControlAuth, projectId: string, row: Milestone, title: string, due: string | null, f?: Fetcher): Promise<Milestones> =>
  post(auth, `${project(projectId)}/milestones/${id(row.id)}/edit`, { title, due_date: due, expected_revision: row.revision }, f);
export const archiveMilestone = (auth: ControlAuth, projectId: string, row: Milestone, archived: boolean, f?: Fetcher): Promise<Milestones> =>
  post(auth, `${project(projectId)}/milestones/${id(row.id)}/archive`, { archived, expected_revision: row.revision }, f);

type Changed = { project: ProductProject };
export const renameProject = (auth: ControlAuth, before: ProductProject, name: string, description: string, f?: Fetcher): Promise<Changed> =>
  post(auth, `${project(before.id)}/rename`, { name, description, expected_name: before.name, expected_description: before.description ?? "" }, f);
export const setProjectArchived = (auth: ControlAuth, row: ProductProject, archived: boolean, f?: Fetcher): Promise<Changed> =>
  post(auth, `${project(row.id)}/${archived ? "archive" : "restore"}`, { expected_name: row.name }, f);

export const exportPlan = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ file_name: string; document: PlanFile }> => controlRequest(`${project(projectId)}/export`, auth, {}, f);
export const exportTasksCsv = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ file_name: string; content: string }> => controlRequest(`${project(projectId)}/export/tasks-csv`, auth, {}, f);
export const previewImport = (auth: ControlAuth, projectId: string, document: PlanFile, f?: Fetcher): Promise<ImportPreview> => post(auth, `${project(projectId)}/import/preview`, { document }, f);
export const applyImport = (auth: ControlAuth, projectId: string, document: PlanFile, digest: string, key: string, f?: Fetcher): Promise<{ replayed: boolean }> =>
  post(auth, `${project(projectId)}/import`, { document, expected_digest: digest, idempotency_key: key }, f);
