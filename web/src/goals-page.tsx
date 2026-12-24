// SPDX-License-Identifier: AGPL-3.0-only
// 目標與任務 (Goals and tasks): the goals of a project; one goal with its tasks, plan and history.
import { useMemo, useState, type FormEvent, type ReactElement } from "react";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { DeviceTarget } from "./device-target";
import { GoalCard, GoalFields, GoalHistory } from "./goal-card";
import { GoalPlanPanel } from "./goal-plan";
import { NewTask, TaskPanel } from "./goal-task-editor";
import { EMPTY_GOAL_FORM, goalReady, goalText, taskRows } from "./goal-tasks";
import { useT } from "./i18n";
import { ItemLinks, type OpenItem } from "./item-links";
import { DueMark, GoalDates, PriorityMark } from "./planning-fields";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Chip, Disabled, Empty, Loading, Section } from "./product-ui";
import { requestKey } from "./request-key";
import { TaskSuggestions } from "./task-suggestions-panel";
import { createGoal, goalClient, listGoals, type GoalClient } from "./work-api";
import type { Goal, GoalPage, TaskText } from "./work-types";
import { PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

export type GoalTarget = { projectId: string | null; goalId: string | null; taskId: string | null };
export const NO_GOAL: GoalTarget = { projectId: null, goalId: null, taskId: null };

type GoalsPageProps = Access & { target: GoalTarget; onTarget: (target: GoalTarget) => void; onOpenRun: (projectId: string, loopId: string) => void };

export function GoalsPage({ auth, onSessionLost, target, onTarget, onOpenRun }: GoalsPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const list = projects.data?.projects ?? [];
  const projectId = list.some((project) => project.id === target.projectId) ? target.projectId : list[0]?.id ?? null;
  return <>
    <PageTitle title="goals.title" detail="goals.detail" />
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <WorkFailed error={projects.error} onRetry={projects.reload} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && target.goalId && target.projectId === projectId
      ? <GoalView key={target.goalId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} goalId={target.goalId} taskId={target.taskId}
        onTask={(taskId) => onTarget({ ...target, taskId })} onBack={() => onTarget({ projectId, goalId: null, taskId: null })} onOpen={(project, goal, task) => onTarget({ projectId: project, goalId: goal, taskId: task ?? null })} onOpenRun={(loopId) => onOpenRun(projectId, loopId)} />
      : projectId && <><ProjectSelect projects={list} value={projectId} onChange={(id) => onTarget({ projectId: id, goalId: null, taskId: null })} />
        <GoalList key={projectId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} onOpen={(goalId) => onTarget({ projectId, goalId, taskId: null })} /></>}
  </>;
}

function GoalList({ auth, onSessionLost, projectId, onOpen }: Access & { projectId: string; onOpen: (goalId: string) => void }): ReactElement {
  const t = useT();
  const goals = useLoad(() => listGoals(auth, projectId), [auth, projectId], onSessionLost);
  const rows = goals.data?.goals ?? [];
  const open = rows.filter((goal) => !goal.closed);
  const closed = rows.filter((goal) => goal.closed);
  return <div className="product-grid">
    <Section title={t("goals.list")} testId="goal-list">
      {goals.loading && !goals.data && <Loading />}
      {Boolean(goals.error) && <WorkFailed error={goals.error} onRetry={goals.reload} />}
      {goals.data && !open.length && <Empty messageKey="goals.empty" />}
      {open.map((goal) => <GoalRow key={goal.id} goal={goal} onOpen={onOpen} />)}
      {closed.length > 0 && <details className="product-audit"><summary>{t("goals.closed", { count: closed.length })}</summary>{closed.map((goal) => <GoalRow key={goal.id} goal={goal} onOpen={onOpen} />)}</details>}
    </Section>
    <NewGoal auth={auth} onSessionLost={onSessionLost} projectId={projectId} onCreated={onOpen} />
  </div>;
}

function GoalRow({ goal, onOpen }: { goal: Goal; onOpen: (goalId: string) => void }): ReactElement {
  return <div className="control-row"><button className="link-button work-open" type="button" onClick={() => onOpen(goal.id)}>{goal.objective}</button><Chip value={goal.status} /></div>;
}

function NewGoal({ auth, onSessionLost, projectId, onCreated }: Access & { projectId: string; onCreated: (goalId: string) => void }): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [form, setForm] = useState(EMPTY_GOAL_FORM);
  const [key] = useState(() => requestKey("web-goal"));
  const submit = (event: FormEvent): void => { event.preventDefault(); const text = goalText(form); void action.run(async () => { const { goal } = await createGoal(auth, projectId, text, key.of(text)); key.settle(); onCreated(goal.id); }); };
  return <Section title={t("goals.new")} testId="new-goal"><form className="control-form work-form" onSubmit={submit}><GoalFields form={form} onForm={setForm} />
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={action.busy || !goalReady(form)}>{t("goals.create")}</button></div></form></Section>;
}

type GoalViewProps = Access & { projectId: string; goalId: string; taskId: string | null; onTask: (taskId: string | null) => void; onBack: () => void; onOpen: OpenItem; onOpenRun: (loopId: string) => void };

function GoalView({ auth, onSessionLost, projectId, goalId, taskId, onTask, onBack, onOpen, onOpenRun }: GoalViewProps): ReactElement {
  const t = useT();
  const client = useMemo(() => goalClient(auth, projectId, goalId), [auth, projectId, goalId]);
  const loaded = useLoad(() => client.read(), [client], onSessionLost);
  const page = loaded.data;
  const place = { auth, projectId, goalId, onPage: loaded.put, onSessionLost };
  const linksOf = (page: GoalPage, task: string | null): ReactElement => <ItemLinks key={task ?? goalId} {...place} taskId={task} links={page.links} locked={page.goal.closed} onOpen={onOpen} />;
  const shared = { client, onPage: loaded.put, onReload: loaded.reload, onSessionLost, onOpenRun };
  return <>
    <button className="control-button product-back" type="button" onClick={onBack}>{t("goals.back")}</button>
    {loaded.loading && !page && <Loading />}
    {Boolean(loaded.error) && <WorkFailed error={loaded.error} onRetry={loaded.reload} />}
    {page && <><GoalCard goal={page.goal} progress={page.progress} {...shared} />
      <Section title={t("planning.goalSection")} testId="goal-planning"><GoalDates {...place} schedule={page.schedule} locked={page.goal.closed} onReload={loaded.reload} />{linksOf(page, null)}</Section>
      <TaskSection page={page} auth={auth} selectedId={taskId} onSelect={onTask} linkPanel={taskId ? linksOf(page, taskId) : null} {...shared} />
      <GoalPlanPanel page={page} auth={auth} {...shared} />
      <DeviceTarget auth={auth} projectId={projectId} onSessionLost={onSessionLost} />
      <GoalHistory events={page.history} /></>}
  </>;
}

type TaskSectionProps = { page: GoalPage; auth: ControlAuth; client: GoalClient; selectedId: string | null; onSelect: (taskId: string | null) => void; onPage: (page: GoalPage) => void; onReload: () => void; onOpenRun: (loopId: string) => void; linkPanel: ReactElement | null; onSessionLost?: (error: unknown) => void };

function TaskSection({ page, auth, linkPanel, client, selectedId, onSelect, onPage, onReload, onOpenRun, onSessionLost }: TaskSectionProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const [childOf, setChildOf] = useState<string | null>(null);
  const [key] = useState(() => requestKey("web-task"));
  const { tasks, goal } = page;
  const selected = tasks.find((task) => task.id === selectedId) ?? null;
  const parent = tasks.find((task) => task.id === childOf) ?? null;
  const toggle = (id: string): void => setCollapsed((now) => new Set(now.has(id) ? [...now].filter((item) => item !== id) : [...now, id]));
  const create = (text: TaskText): Promise<boolean> => action.run(async () => { const parentId = parent?.id ?? null; onPage(await client.addTask(text, parentId, key.of([parentId, text]))); key.settle(); setChildOf(null); });
  const restore = (id: string, revision: number): void => { void action.run(async () => { onPage(await client.restoreTask(id, revision)); }); };
  return <div className="work-columns">
    <Section title={t("tasks.title")} testId="goal-tasks">
      {tasks.length === 0 && <Empty messageKey="tasks.empty" />}
      <ul className="work-tree" aria-label={t("tasks.title")}>{taskRows(tasks, collapsed).map(({ task, depth }) => <li key={task.id} data-task={task.title} data-state={task.state} style={{ paddingInlineStart: depth * 18 }}>
        {task.subtasks > 0 ? <button type="button" className="map-toggle" aria-expanded={!collapsed.has(task.id)} aria-label={t(collapsed.has(task.id) ? "map.expand" : "map.collapse", { name: task.title })} onClick={() => toggle(task.id)}>{collapsed.has(task.id) ? "+" : "−"}</button> : <span className="map-toggle-space" />}
        <button type="button" className="map-row-main" aria-pressed={task.id === selectedId} onClick={() => onSelect(task.id === selectedId ? null : task.id)}><span className="map-title">{task.title}</span>
          {task.subtasks > 0 && <small className="control-muted">{t("tasks.progress", { done: task.subtasks_done, total: task.subtasks })}</small>}</button>
        <PriorityMark priority={task.priority} /><DueMark due={task.due_date} state={task.state} />
        <span className={`work-chip work-chip-${task.state.toLowerCase()}`}>{t(`task.state.${task.state}`)}</span></li>)}</ul>
      {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
      {!goal.closed && <NewTask key={childOf ?? "top"} auth={auth} projectId={goal.project_id} heading={parent ? t("tasks.newChild", { title: parent.title }) : t("tasks.new")} busy={action.busy} milestones={page.milestones} onCreate={create} onCancel={parent ? () => setChildOf(null) : undefined} />}
      {!goal.closed && <TaskSuggestions auth={auth} onSessionLost={onSessionLost} projectId={goal.project_id} client={client} onPage={onPage} />}
      {page.archived_tasks.length > 0 && <details className="product-audit" data-testid="archived-tasks"><summary>{t("tasks.archived", { count: page.archived_tasks.length })}</summary><ul className="product-doc-list">{page.archived_tasks.map((task) => <li key={task.id}><span>{task.title}</span>
        {!goal.closed && <button className="control-button" type="button" disabled={action.busy} aria-label={t("tasks.restoreNamed", { title: task.title })} onClick={() => restore(task.id, task.revision)}>{t("tasks.restore")}</button>}</li>)}</ul></details>}
    </Section>
    {selected ? <TaskPanel key={selected.id} auth={auth} projectId={goal.project_id} task={selected} tasks={tasks} client={client} milestones={page.milestones} links={page.links} linkPanel={linkPanel} locked={goal.closed} onPage={onPage} onReload={onReload} onSelect={onSelect} onAddChild={() => setChildOf(selected.id)} onOpenRun={onOpenRun} onSessionLost={onSessionLost} />
      : <Section title={t("task.panel")} testId="task-panel"><p className="control-muted">{t("tasks.selectHint")}</p></Section>}
  </div>;
}
