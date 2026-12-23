// SPDX-License-Identifier: AGPL-3.0-only
// The planning part of the task form, the dates of a goal, and the small marks that show them in lists.
import "./planning.css";
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import type { TaskForm } from "./goal-tasks";
import { useT } from "./i18n";
import { isOverdue, localDay } from "./planning";
import { scheduleGoal } from "./planning-api";
import { PRIORITIES, type GoalSchedule, type Milestone, type Priority } from "./planning-types";
import type { GoalPage } from "./work-types";
import { Field, useAction, WorkFailed } from "./work-ui";

type DayFieldProps = { label: string; name: string; value: string; onChange: (value: string) => void };

export function DayField({ label, name, value, onChange }: DayFieldProps): ReactElement {
  return <label className="work-field">{label}<input className="control-input" type="date" name={name} min="2000-01-01" max="2100-12-31" value={value} onChange={(event) => onChange(event.target.value)} /></label>;
}

type PlanningFieldsProps = { form: TaskForm; milestones: readonly Milestone[]; onForm: (form: TaskForm) => void };

/** Dates, priority, milestone and owner. None of them changes the state of the task or starts anything. */
export function PlanningFields({ form, milestones, onForm }: PlanningFieldsProps): ReactElement {
  const t = useT();
  const choices = milestones.filter((row) => !row.archived_at || row.id === form.milestone);
  return <fieldset className="planning-fields" data-testid="planning-fields"><legend>{t("planning.fields")}</legend>
    <div className="work-fields">
      <DayField label={t("planning.start")} name="task-start" value={form.start} onChange={(start) => onForm({ ...form, start })} />
      <DayField label={t("planning.due")} name="task-due" value={form.due} onChange={(due) => onForm({ ...form, due })} />
      <label className="work-field">{t("planning.priority")}<select className="control-input" name="task-priority" value={form.priority} onChange={(event) => onForm({ ...form, priority: event.target.value as Priority })}>
        {PRIORITIES.map((value) => <option key={value} value={value}>{t(`planning.priority.${value}`)}</option>)}</select></label>
      <label className="work-field">{t("planning.milestone")}<select className="control-input" name="task-milestone" value={form.milestone} onChange={(event) => onForm({ ...form, milestone: event.target.value })}>
        <option value="">{t("planning.milestone.none")}</option>{choices.map((row) => <option key={row.id} value={row.id}>{row.title}{row.archived_at ? ` (${t("planning.archived")})` : ""}</option>)}</select></label>
    </div>
    <Field label={t("planning.owner")} name="task-owner" value={form.owner} maxLength={60} hint={t("planning.owner.hint")} onChange={(owner) => onForm({ ...form, owner })} />
    {form.start && form.due && form.start > form.due && <p className="work-refusal" role="alert">{t("error.PLANNING_DATES_REVERSED")}</p>}
  </fieldset>;
}

export function DueMark({ due, state }: { due: string | null; state: string }): ReactElement | null {
  const t = useT();
  if (!due) return null;
  const late = isOverdue(due, state, localDay());
  return <span className={late ? "due-mark due-late" : "due-mark"} data-overdue={late}>{t(late ? "planning.overdueOn" : "planning.dueOn", { day: due })}</span>;
}

export function PriorityMark({ priority }: { priority: Priority }): ReactElement | null {
  const t = useT();
  return priority === "NORMAL" ? null : <span className={`priority-mark priority-${priority.toLowerCase()}`}>{t(`planning.priority.${priority}`)}</span>;
}

type GoalDatesProps = {
  auth: ControlAuth; projectId: string; goalId: string; schedule: GoalSchedule; locked: boolean; onPage: (page: GoalPage) => void; onReload: () => void; onSessionLost?: (error: unknown) => void;
};

export function GoalDates({ auth, projectId, goalId, schedule, locked, onPage, onReload, onSessionLost }: GoalDatesProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [form, setForm] = useState({ start: schedule.start_date ?? "", due: schedule.due_date ?? "" });
  useEffect(() => { setForm({ start: schedule.start_date ?? "", due: schedule.due_date ?? "" }); }, [schedule.revision, schedule.start_date, schedule.due_date]);
  const same = form.start === (schedule.start_date ?? "") && form.due === (schedule.due_date ?? "");
  const submit = (event: FormEvent): void => { event.preventDefault(); void action.run(async () => { onPage(await scheduleGoal(auth, projectId, goalId, form.start || null, form.due || null, schedule.revision)); }); };
  if (locked) return <p className="control-muted">{t("planning.goalDates.locked", { start: schedule.start_date ?? "—", due: schedule.due_date ?? "—" })}</p>;
  return <form className="control-form work-form" data-testid="goal-dates" onSubmit={submit}><h3>{t("planning.goalDates")}</h3><div className="work-fields">
    <DayField label={t("planning.start")} name="goal-start" value={form.start} onChange={(start) => setForm({ ...form, start })} />
    <DayField label={t("planning.due")} name="goal-due" value={form.due} onChange={(due) => setForm({ ...form, due })} /></div>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    <div className="product-actions"><button className="control-button" type="submit" disabled={action.busy || same}>{t("planning.goalDates.save")}</button></div></form>;
}
