// SPDX-License-Identifier: AGPL-3.0-only
// The task form, and the panel of one selected task: text, state with its source, dependencies, order, archive.
import { useEffect, useState, type FormEvent, type ReactElement, type ReactNode } from "react";
import type { ControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import { KindFields, KindSelect } from "./kind-form";
import { dependencyChoices, descendants, EMPTY_TASK_FORM, moveTarget, taskForm, taskText, type MoveKind, type TaskForm } from "./goal-tasks";
import { linkName } from "./planning";
import { DueMark, PlanningFields, PriorityMark } from "./planning-fields";
import type { ItemLink, Milestone } from "./planning-types";
import { useLoad } from "./product-load";
import { Section } from "./product-ui";
import type { GoalClient } from "./work-api";
import { emptyInputs, inputsReady, listKinds, type WorkKindView } from "./work-kinds";
import type { GoalPage, Task, TaskText } from "./work-types";
import { codeText, Field, StaleNote, useAction, WorkFailed } from "./work-ui";

type KindAccess = { auth: ControlAuth; projectId: string };
type TaskFieldsProps = KindAccess & { form: TaskForm; onForm: (form: TaskForm) => void; kinds: readonly WorkKindView[] };

/** The kinds of this project; a failed read leaves the list empty and the stored kind in place. */
function useKinds({ auth, projectId }: KindAccess): { kinds: readonly WorkKindView[]; error: unknown; reload: () => void } {
  const found = useLoad(() => listKinds(auth, projectId), [auth, projectId]);
  return { kinds: found.data?.kinds ?? [], error: found.error, reload: found.reload };
}

/** A kind the page does not know (the list is still loading, or failed) is left to the server, unless its inputs would be lost. */
function ready(form: TaskForm, kinds: readonly WorkKindView[]): boolean {
  const kind = kinds.find((item) => item.id === form.kind);
  return !form.kind || (kind ? inputsReady(kind, form.inputs) : !Object.keys(form.inputs).length);
}

export function TaskFields({ form, onForm, kinds, auth, projectId }: TaskFieldsProps): ReactElement {
  const t = useT();
  return <>
    <Field label={t("task.title")} name="task-title" value={form.title} maxLength={140} onChange={(title) => onForm({ ...form, title })} />
    <KindSelect kinds={kinds} value={form.kind} name="task-kind" label={t("task.kind")} manual={t("task.kind.MANUAL")} onChange={(kind) => onForm({ ...form, kind, inputs: emptyInputs(kinds.find((item) => item.id === kind)) })} />
    {!form.kind && <small className="control-muted">{t("task.kind.hint.MANUAL")}</small>}
    <KindFields auth={auth} projectId={projectId} kind={kinds.find((item) => item.id === form.kind)} values={form.inputs} onValues={(inputs) => onForm({ ...form, inputs })} />
    <Field label={t("task.description")} name="task-description" rows={3} value={form.description} onChange={(description) => onForm({ ...form, description })} />
    <Field label={t("task.criteria")} name="task-criteria" rows={2} hint={t("goal.onePerLine")} value={form.criteria} onChange={(criteria) => onForm({ ...form, criteria })} />
  </>;
}

type NewTaskProps = KindAccess & { heading: string; busy: boolean; milestones?: readonly Milestone[]; onCreate: (text: TaskText) => Promise<boolean>; onCancel?: () => void };

export function NewTask({ auth, projectId, heading, busy, milestones = [], onCreate, onCancel }: NewTaskProps): ReactElement {
  const t = useT();
  const [form, setForm] = useState(EMPTY_TASK_FORM);
  const { kinds, error, reload } = useKinds({ auth, projectId });
  const submit = async (event: FormEvent): Promise<void> => { event.preventDefault(); if (await onCreate(taskText(form, kinds))) setForm(EMPTY_TASK_FORM); };
  return <form className="control-form work-form" onSubmit={(event) => void submit(event)} data-testid="new-task"><h3>{heading}</h3>
    <TaskFields form={form} onForm={setForm} kinds={kinds} auth={auth} projectId={projectId} />
    <details className="work-details"><summary>{t("planning.more")}</summary><PlanningFields form={form} milestones={milestones} onForm={setForm} /></details>
    {Boolean(error) && <WorkFailed error={error} onRetry={reload} />}
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={busy || !form.title.trim() || !ready(form, kinds)}>{t("task.create")}</button>
      {onCancel && <button className="control-button" type="button" onClick={onCancel}>{t("work.cancel")}</button>}</div></form>;
}

type TaskPanelProps = KindAccess & {
  task: Task; tasks: readonly Task[]; client: GoalClient; locked: boolean; onPage: (page: GoalPage) => void; onReload: () => void;
  onSelect: (taskId: string | null) => void; onAddChild: () => void; onOpenRun: (loopId: string) => void; onSessionLost?: (error: unknown) => void;
  milestones: readonly Milestone[]; links: readonly ItemLink[]; linkPanel?: ReactNode;
};

export function TaskPanel({ auth, projectId, task, tasks, client, locked, onPage, onReload, onSelect, onAddChild, onOpenRun, onSessionLost, milestones, links, linkPanel }: TaskPanelProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [saves, setSaves] = useState(0); // a saved form starts again from the text the server stored
  const send = (work: () => Promise<GoalPage>): Promise<boolean> => action.run(async () => { onPage(await work()); });
  const save = async (text: TaskText, revision: number): Promise<void> => { if (await send(() => client.editTask(task.id, text, revision))) setSaves((count) => count + 1); };
  const archive = async (): Promise<void> => {
    const below = descendants(tasks, task.id).size - 1;
    if (window.confirm(t(below ? "task.archive.askTree" : "task.archive.ask", { title: task.title, count: below })) && await send(() => client.archiveTask(task.id, task.revision))) onSelect(null);
  };
  const move = (kind: MoveKind): void => { const target = moveTarget(tasks, task, kind); if (target) void send(() => client.moveTask(task.id, target.parentId, target.position, task.revision)); };
  return <Section title={t("task.panel")} testId="task-panel">
    <TaskStateView task={task} tasks={tasks} links={links} onOpenRun={onOpenRun} />
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    {!locked && <>
      <TaskEditor key={`${task.id}:${saves}`} auth={auth} projectId={projectId} task={task} milestones={milestones} busy={action.busy} onSave={save} />
      {task.work_kind === null && task.subtasks === 0 && <div className="product-actions"><button className="control-button" type="button" disabled={action.busy}
        onClick={() => void send(() => client.reportTask(task.id, !task.reported_done_at, task.revision))}>{t(task.reported_done_at ? "task.report.undo" : "task.report.done")}</button></div>}
      <div className="product-actions" role="group" aria-label={t("task.move")}>
        {(["up", "down", "in", "out"] as const).map((kind) => <button key={kind} className="control-button" type="button" disabled={action.busy || !moveTarget(tasks, task, kind)} onClick={() => move(kind)}>{t(`task.move.${kind}`)}</button>)}
      </div>
      <div className="product-actions"><button className="control-button" type="button" disabled={action.busy} onClick={onAddChild}>{t("task.addChild")}</button>
        <button className="control-button" type="button" disabled={action.busy} onClick={() => void archive()}>{t("task.archive")}</button></div>
    </>}
    <Dependencies task={task} tasks={tasks} busy={action.busy} locked={locked} onAdd={(needed) => send(() => client.addDependency(task.id, needed))}
      onRemove={(needed) => send(() => client.removeDependency(task.id, needed))} />
    {linkPanel}
  </Section>;
}

function TaskStateView({ task, tasks, links, onOpenRun }: Pick<TaskPanelProps, "task" | "tasks" | "links" | "onOpenRun">): ReactElement {
  const t = useT();
  const outside = links.filter((link) => task.waiting_outside.includes(link.id)).map(linkName);
  const names = [...task.waiting_for.map((id) => tasks.find((item) => item.id === id)?.title ?? id), ...outside];
  return <div className="work-state" data-testid="task-state" data-state={task.state}><strong>{t(`task.state.${task.state}`)}</strong>
    <span>{t(`task.source.${task.source}`)}</span>
    {names.length > 0 && <span>{t("task.waitingFor", { names })}</span>}
    <div className="board-marks"><PriorityMark priority={task.priority} /><DueMark due={task.due_date} state={task.state} /></div>
    {task.run && <span>{codeText(t, "run.status", task.run.loop_status)} · <button className="link-button" type="button" onClick={() => onOpenRun(task.run?.loop_id ?? "")}>{t("map.openRun")}</button></span>}
    {task.run?.result && <span>{t("task.result", { result: task.run.result })}</span>}
    {task.run?.changed_after_run && <span>{t("task.changedAfterRun")}</span>}</div>;
}

/** The stored planning in one line, for the note about a change made meanwhile. */
function planningText(t: Translate, task: Task, milestones: readonly Milestone[]): string {
  const milestone = milestones.find((row) => row.id === task.milestone_id)?.title;
  return [task.start_date && `${t("planning.start")}: ${task.start_date}`, task.due_date && `${t("planning.due")}: ${task.due_date}`, task.priority !== "NORMAL" && t(`planning.priority.${task.priority}`),
    milestone && `◆ ${milestone}`, task.owner_label].filter(Boolean).join(" · ");
}

const same = (a: TaskForm, b: TaskForm): boolean => JSON.stringify(a) === JSON.stringify(b);

type TaskEditorProps = KindAccess & { task: Task; milestones: readonly Milestone[]; busy: boolean; onSave: (text: TaskText, revision: number) => Promise<void> };

function TaskEditor({ auth, projectId, task, milestones, busy, onSave }: TaskEditorProps): ReactElement {
  const t = useT();
  const { kinds, error, reload } = useKinds({ auth, projectId });
  const latest = taskForm(task);
  const [form, setForm] = useState<TaskForm>(latest);
  const [base, setBase] = useState<TaskForm>(latest);
  // A move or a report also raises the revision: only another text is a conflict, and only with text typed here.
  const untouched = same(form, base);
  const stale = !untouched && !same(base, latest) && !same(form, latest);
  const rebase = (next: TaskForm): void => { setForm(next); setBase(latest); };
  useEffect(() => { if (untouched && !same(base, latest)) rebase(latest); });
  const submit = (event: FormEvent): void => { event.preventDefault(); void onSave(taskText(form, kinds), task.revision); };
  return <form className="control-form work-form" onSubmit={submit} data-testid="task-editor">
    {stale && <StaleNote current={[task.title, task.description, ...task.acceptance_criteria, planningText(t, task, milestones)].filter(Boolean).join("\n")} onTake={() => rebase(latest)} onKeep={() => rebase(form)} />}
    <TaskFields form={form} onForm={setForm} kinds={kinds} auth={auth} projectId={projectId} />
    <PlanningFields form={form} milestones={milestones} onForm={setForm} />
    {Boolean(error) && <WorkFailed error={error} onRetry={reload} />}
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={busy || stale || !ready(form, kinds) || !form.title.trim() || same(form, latest)}>{t("work.save")}</button></div>
  </form>;
}

type DependenciesProps = { task: Task; tasks: readonly Task[]; busy: boolean; locked: boolean; onAdd: (needed: string) => Promise<boolean>; onRemove: (needed: string) => Promise<boolean> };

function Dependencies({ task, tasks, busy, locked, onAdd, onRemove }: DependenciesProps): ReactElement {
  const t = useT();
  const [chosen, setChosen] = useState("");
  const choices = dependencyChoices(tasks, task);
  const add = async (): Promise<void> => { if (await onAdd(chosen)) setChosen(""); };
  return <div data-testid="task-dependencies"><h3>{t("task.dependencies")}</h3>
    {task.depends_on.length === 0 && <p className="control-muted">{t("task.dependencies.none")}</p>}
    <ul className="product-doc-list">{task.depends_on.map((id) => { const title = tasks.find((item) => item.id === id)?.title ?? id;
      return <li key={id}><span>{title}</span>{!locked && <button className="control-button" type="button" disabled={busy} aria-label={t("task.dependencies.removeNamed", { title })} onClick={() => void onRemove(id)}>{t("task.dependencies.remove")}</button>}</li>; })}</ul>
    {!locked && <div className="product-actions"><select className="control-input" name="dependency" aria-label={t("task.dependencies.choose")} value={chosen} onChange={(event) => setChosen(event.target.value)}>
      <option value="">{t("task.dependencies.choose")}</option>{choices.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select>
      <button className="control-button" type="button" disabled={busy || !chosen} onClick={() => void add()}>{t("task.dependencies.add")}</button></div>}
  </div>;
}
