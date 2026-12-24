// SPDX-License-Identifier: AGPL-3.0-only
// One plan draft: every field a page may change, saving, and the request for the approval that a terminal gives.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { AskFirst } from "./ask-first";
import { Command } from "./command-text";
import { deleteDraft, editDraft, planEdit, planForm, planReady, readDraft, renamed, submitDraft, type CheckForm, type FactoryDraft, type FactoryPlan, type PlanForm, type TaskForm } from "./factory-api";
import type { FactoryTarget } from "./factory-page";
import { useT, type Translate } from "./i18n";
import { useRefresh } from "./monitor-page";
import { useLoad } from "./product-load";
import { Blocked, Completed, Loading, Section } from "./product-ui";
import { StatusLabel } from "./status-label";
import { codeText, Field, useAction, WorkFailed, type Access } from "./work-ui";

const RISKS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
const WORKERS = ["CODEX", "CLAUDE_CODE"];

type DraftViewProps = Access & { draftId: string; onTarget: (target: FactoryTarget) => void };

export function DraftView({ auth, onSessionLost, draftId, onTarget }: DraftViewProps): ReactElement {
  const t = useT();
  const loaded = useLoad(() => readDraft(auth, draftId), [auth, draftId], onSessionLost, { keep: true });
  const draft = loaded.data?.draft;
  useRefresh(loaded.reload, draft?.status === "WAITING_FOR_APPROVAL");  // the approval happens at a terminal
  return <>
    {loaded.loading && !draft && <Loading />}
    {Boolean(loaded.error) && <WorkFailed error={loaded.error} onRetry={loaded.reload} />}
    {draft?.status === "STARTED" && <Section title={t("factory.draft")} testId="factory-draft-view"><Completed message={t("factory.draft.started")}>
      {draft.run_id && <button className="control-button product-primary" type="button" onClick={() => onTarget({ run: draft.run_id ?? undefined })}>{t("factory.draft.openRun")}</button>}</Completed></Section>}
    {draft?.plan && draft.status !== "STARTED" && <Editor key={draft.revision} auth={auth} onSessionLost={onSessionLost} draft={draft} plan={draft.plan} onDraft={loaded.put} onGone={() => onTarget({})} />}
  </>;
}

type EditorProps = Access & { draft: FactoryDraft; plan: FactoryPlan; onDraft: (answer: { draft: FactoryDraft }) => void; onGone: () => void };

function Editor({ auth, onSessionLost, draft, plan, onDraft, onGone }: EditorProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [first] = useState(() => planForm(plan));
  const [form, setForm] = useState(first);
  const revision = draft.revision ?? 1;
  const changed = JSON.stringify(form) !== JSON.stringify(first);
  useEffect(() => {
    if (!changed) return undefined;
    const warn = (event: BeforeUnloadEvent): void => { event.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [changed]);
  const save = (event: FormEvent): void => { event.preventDefault(); void action.run(async () => { onDraft(await editDraft(auth, draft.id, planEdit(form, plan), revision)); }); };
  return <Section title={t("factory.draft")} testId="factory-draft-view">
    <p><StatusLine status={draft.status} /></p>
    <p className={draft.written_by === "PERSON" ? "control-muted" : "work-note"} data-testid="factory-draft-author">{authorText(t, draft)}</p>
    {draft.refusal && <Blocked message={`${t("factory.draft.refusal")} ${codeText(t, "error", draft.refusal)}`} />}
    {draft.command && <div className="product-waiting" data-testid="factory-approve"><p><strong>{t("factory.draft.approve")}</strong></p><Command text={draft.command} /><p className="control-muted">{t("factory.draft.approveHint")}</p></div>}
    <dl className="work-facts"><div><dt>{t("factory.draft.repository")}</dt><dd>{plan.repository}</dd></div><div><dt>{t("factory.draft.base")}</dt><dd><code>{plan.base.slice(0, 12)}</code></dd></div>
      <div><dt>{t("factory.draft.classification")}</dt><dd><StatusLabel value={plan.classification} tone="unknown" /></dd></div></dl>
    <p className="control-muted">{t("factory.cloud")}</p>
    <form className="control-form work-form factory-form" onSubmit={save}><PlanFields form={form} onForm={setForm} />
      {Boolean(action.error) && <WorkFailed error={action.error} />}
      {changed && <p className="work-note" role="status">{t("factory.draft.unsaved")}</p>}
      <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={action.busy || !changed || !planReady(form)}>{t("factory.draft.save")}</button>
        {draft.status === "DRAFT" && <button className="control-button" type="button" disabled={action.busy || changed || !planReady(form)} onClick={() => void action.run(async () => { onDraft(await submitDraft(auth, draft.id, revision)); })}>{t("factory.draft.submit")}</button>}</div>
      {draft.status === "DRAFT" && <small className="control-muted">{t("factory.draft.submitHint")}</small>}</form>
    <AskFirst label={t("factory.draft.delete")} question={t("factory.draft.delete.ask")} yes={t("factory.draft.delete.yes")} no={t("factory.no")} busy={action.busy}
      onConfirm={() => void action.run(async () => { await deleteDraft(auth, draft.id, revision); onGone(); })} />
  </Section>;
}

function authorText(t: Translate, draft: FactoryDraft): string {
  if (draft.written_by === "ISSUE") return t("factory.draft.byIssue");
  return draft.written_by === "MODEL" ? t("factory.draft.byModel", { model: draft.model ?? "—" }) : t("factory.draft.byPerson");
}

function StatusLine({ status }: { status: string }): ReactElement {
  const t = useT();
  return <span className="work-chip" data-code={status}>{codeText(t, "factory.draft.status", status)}</span>;
}

type FormProps = { form: PlanForm; onForm: (form: PlanForm) => void };
const freeName = (taken: readonly string[], start: string): string => { let number = 1; while (taken.includes(`${start}-${number}`)) number += 1; return `${start}-${number}`; };

function PlanFields({ form, onForm }: FormProps): ReactElement {
  const t = useT();
  const addTask = (): void => { const name = freeName(form.tasks.map((task) => task.task_id), "task");
    onForm({ ...form, tasks: [...form.tasks, { key: crypto.randomUUID(), task_id: name, objective: "", depends_on: [], paths: "", checks: form.checks.map((check) => check.name), risk: "MEDIUM", worker: "CODEX" }] }); };
  const addCheck = (): void => onForm({ ...form, checks: [...form.checks, { key: crypto.randomUUID(), name: freeName(form.checks.map((check) => check.name), "check"), argv: "", timeout: "600" }] });
  return <>
    <Field label={t("factory.draft.goal")} name="plan-goal" rows={3} value={form.goal} onChange={(goal) => onForm({ ...form, goal })} />
    <h3>{t("factory.draft.tasks")}</h3>
    {form.tasks.map((task) => <TaskFields key={task.key} task={task} form={form} onForm={onForm} />)}
    <div className="product-actions"><button className="control-button" type="button" onClick={addTask}>{t("factory.draft.addTask")}</button></div>
    <h3>{t("factory.draft.checks")}</h3><small className="control-muted">{t("factory.draft.checksHint")}</small>
    {form.checks.map((check) => <CheckFields key={check.key} check={check} form={form} onForm={onForm} />)}
    <div className="product-actions"><button className="control-button" type="button" onClick={addCheck}>{t("factory.draft.addCheck")}</button></div>
    <div className="work-fields"><Field label={t("factory.draft.repairs")} name="plan-repairs" value={form.repairs} onChange={(repairs) => onForm({ ...form, repairs })} />
      <Field label={t("factory.draft.calls")} name="plan-calls" value={form.calls} onChange={(calls) => onForm({ ...form, calls })} /></div>
  </>;
}

function TaskFields({ task, form, onForm }: FormProps & { task: TaskForm }): ReactElement {
  const t = useT();
  const change = (next: Partial<TaskForm>): void => onForm({ ...form, tasks: form.tasks.map((item) => item.key === task.key ? { ...item, ...next } : item) });
  const rename = (name: string): void => onForm({ ...form, tasks: renamed(form, "depends_on", task.task_id, name).map((item) => item.key === task.key ? { ...item, task_id: name } : item) });
  const remove = (): void => onForm({ ...form, tasks: form.tasks.filter((item) => item.key !== task.key).map((item) => ({ ...item, depends_on: item.depends_on.filter((name) => name !== task.task_id) })) });
  const others = form.tasks.filter((item) => item.key !== task.key && item.task_id);
  return <fieldset className="product-capabilities" data-testid="plan-task"><legend>{task.task_id}</legend>
    <Field label={t("factory.draft.taskId")} name="task-id" maxLength={40} hint={t("factory.draft.taskIdHint")} value={task.task_id} onChange={rename} />
    <Field label={t("factory.draft.objective")} name="task-objective" rows={4} value={task.objective} onChange={(objective) => change({ objective })} />
    <Field label={t("factory.draft.paths")} name="task-paths" rows={2} hint={t("factory.draft.pathsHint")} value={task.paths} onChange={(paths) => change({ paths })} />
    {others.length > 0 && <Choices label={t("factory.draft.dependsOn")} names={others.map((item) => item.task_id)} chosen={task.depends_on} onChange={(depends_on) => change({ depends_on })} />}
    <Choices label={t("factory.draft.taskChecks")} names={form.checks.map((check) => check.name)} chosen={task.checks} onChange={(checks) => change({ checks })} />
    <div className="work-fields">
      <label className="work-field">{t("factory.draft.risk")}<select className="control-input" name="task-risk" value={task.risk} onChange={(event) => change({ risk: event.target.value })}>{RISKS.map((risk) => <option key={risk} value={risk}>{codeText(t, "code", risk)}</option>)}</select>
        <small className="control-muted">{t("factory.draft.riskHint")}</small></label>
      <label className="work-field">{t("factory.draft.worker")}<select className="control-input" name="task-worker" value={task.worker} onChange={(event) => change({ worker: event.target.value })}>{WORKERS.map((worker) => <option key={worker} value={worker}>{codeText(t, "factory.agent", worker)}</option>)}</select></label></div>
    <button className="control-button" type="button" disabled={form.tasks.length < 2} onClick={remove}>{t("factory.draft.removeTask", { name: task.task_id })}</button>
  </fieldset>;
}

function CheckFields({ check, form, onForm }: FormProps & { check: CheckForm }): ReactElement {
  const t = useT();
  const change = (next: Partial<CheckForm>): PlanForm => ({ ...form, checks: form.checks.map((item) => item.key === check.key ? { ...item, ...next } : item) });
  const rename = (name: string): void => onForm({ ...change({ name }), tasks: renamed(form, "checks", check.name, name) });
  return <fieldset className="product-capabilities" data-testid="plan-check"><legend>{check.name}</legend>
    <Field label={t("factory.draft.checkName")} name="check-name" maxLength={60} value={check.name} onChange={rename} />
    <Field label={t("factory.draft.argv")} name="check-argv" rows={4} value={check.argv} onChange={(argv) => onForm(change({ argv }))} />
    <Field label={t("factory.draft.timeout")} name="check-timeout" value={check.timeout} onChange={(timeout) => onForm(change({ timeout }))} />
    <button className="control-button" type="button" disabled={form.checks.length < 2} onClick={() => onForm({ ...form, checks: form.checks.filter((item) => item.key !== check.key) })}>{t("factory.draft.removeCheck", { name: check.name })}</button>
  </fieldset>;
}

type ChoicesProps = { label: string; names: readonly string[]; chosen: readonly string[]; onChange: (chosen: string[]) => void };

function Choices({ label, names, chosen, onChange }: ChoicesProps): ReactElement {
  return <fieldset className="factory-choices"><legend>{label}</legend>{names.map((name, index) => <label key={`${name}-${index}`} className="work-check"><input type="checkbox" checked={chosen.includes(name)}
    onChange={(event) => onChange(event.target.checked ? [...chosen, name] : chosen.filter((item) => item !== name))} />{name}</label>)}</fieldset>;
}
