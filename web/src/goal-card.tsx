// SPDX-License-Identifier: AGPL-3.0-only
// One goal: its text and criteria, edit, confirm and archive, its versions and its history.
import { useState, type FormEvent, type ReactElement } from "react";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { goalForm, goalReady, goalText, type GoalForm } from "./goal-tasks";
import { AchieveForm, GoalNumbers } from "./goal-achieve";
import { Chip, Section } from "./product-ui";
import type { GoalClient } from "./work-api";
import type { Goal, GoalEvent, GoalPage, GoalProgress, GoalText, GoalVersion } from "./work-types";
import { codeText, Field, StaleNote, useAction, WorkFailed } from "./work-ui";

type GoalFieldsProps = { form: GoalForm; onForm: (form: GoalForm) => void };

export function GoalFields({ form, onForm }: GoalFieldsProps): ReactElement {
  const t = useT();
  const line = t("goal.onePerLine");
  return <>
    <Field label={t("goal.objective")} name="objective" value={form.objective} maxLength={500} onChange={(objective) => onForm({ ...form, objective })} />
    <Field label={t("goal.outcomes")} name="outcomes" rows={3} hint={line} value={form.outcomes} onChange={(outcomes) => onForm({ ...form, outcomes })} />
    <Field label={t("goal.criteria")} name="criteria" rows={3} hint={line} value={form.criteria} onChange={(criteria) => onForm({ ...form, criteria })} />
    <Field label={t("goal.constraints")} name="constraints" rows={2} hint={line} value={form.constraints} onChange={(constraints) => onForm({ ...form, constraints })} />
  </>;
}

function Lines({ title, items }: { title: string; items: readonly string[] }): ReactElement | null {
  return items.length ? <div><dt>{title}</dt><dd><ul className="map-plain">{items.map((item, index) => <li key={index}>{item}</li>)}</ul></dd></div> : null;
}

function GoalWords({ text }: { text: GoalText }): ReactElement {
  const t = useT();
  return <dl className="control-details map-detail"><Lines title={t("goal.outcomes")} items={text.desired_outcomes} />
    <Lines title={t("goal.criteria")} items={text.success_criteria} /><Lines title={t("goal.constraints")} items={text.constraints} /></dl>;
}

const shown = (goal: GoalText): string => [goal.objective, ...goal.desired_outcomes, ...goal.success_criteria, ...goal.constraints].join("\n");

type GoalCardProps = { goal: Goal; progress?: GoalProgress; client: GoalClient; onPage: (page: GoalPage) => void; onReload: () => void; onSessionLost?: (error: unknown) => void };

export function GoalCard({ goal, progress, client, onPage, onReload, onSessionLost }: GoalCardProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [editing, setEditing] = useState(false);
  const [closing, setClosing] = useState(false);
  const confirmed = goal.confirmed_version !== null;
  const draft = goal.status === "DRAFT";
  const send = (work: () => Promise<GoalPage>): Promise<boolean> => action.run(async () => { onPage(await work()); });
  const confirmGoal = (): void => { if (window.confirm(t("goal.confirm.ask", { objective: goal.objective }))) void send(() => client.confirm(goal.content_hash)); };
  const archive = (): void => { if (window.confirm(t(draft && confirmed ? "goal.archive.askDraft" : "goal.archive.ask", { objective: goal.objective }))) void send(() => client.archive(goal.content_hash)); };
  return <Section title={goal.objective} testId="goal-card">
    <p><span data-testid="goal-status"><Chip value={goal.status} /></span> <small className="control-muted">{t("goal.version", { version: goal.version })}</small></p>
    {!goal.closed && <p className="control-muted">{t(draft ? (confirmed ? "goal.note.newVersion" : "goal.note.draft") : "goal.note.confirmed")}</p>}
    {goal.closed && <p className="control-muted">{t("goal.note.closed")}</p>}
    {editing ? <GoalEditor goal={goal} busy={action.busy} onCancel={() => { setEditing(false); action.clear(); }}
      onSave={async (text, hash) => { if (await send(() => client.edit(text, hash))) setEditing(false); }} /> : <GoalWords text={goal} />}
    {progress && <GoalNumbers progress={progress} />}
    {closing && progress && !goal.closed && !draft && <AchieveForm goal={goal} progress={progress} busy={action.busy} onCancel={() => setClosing(false)}
      onAchieve={(outcome, note, seen) => send(() => client.achieve(goal.content_hash, outcome, note, seen))} />}
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    {!goal.closed && !editing && !closing && <div className="product-actions">
      {draft && <button className="control-button product-primary" type="button" disabled={action.busy} onClick={confirmGoal}>{t("goal.confirm")}</button>}
      <button className="control-button" type="button" disabled={action.busy} onClick={() => setEditing(true)}>{t(draft ? "goal.edit" : "goal.editNew")}</button>
      {!draft && progress && <button className="control-button product-primary" type="button" disabled={action.busy || progress.runs_open > 0} onClick={() => setClosing(true)}>{t("achieve.open")}</button>}
      <button className="control-button" type="button" disabled={action.busy} onClick={archive}>{t(draft && confirmed ? "goal.archiveDraft" : "goal.archive")}</button>
    </div>}
    {goal.versions.length > 1 && <Versions versions={goal.versions} />}
  </Section>;
}

type GoalEditorProps = { goal: Goal; busy: boolean; onSave: (text: GoalText, expectedHash: string) => Promise<void>; onCancel: () => void };

function GoalEditor({ goal, busy, onSave, onCancel }: GoalEditorProps): ReactElement {
  const t = useT();
  const [form, setForm] = useState<GoalForm>(() => goalForm(goal));
  const [base, setBase] = useState(goal.content_hash);
  const stale = base !== goal.content_hash;
  const submit = (event: FormEvent): void => { event.preventDefault(); void onSave(goalText(form), base); };
  return <form className="control-form work-form" onSubmit={submit} data-testid="goal-editor">
    {stale && <StaleNote current={shown(goal)} onTake={() => { setForm(goalForm(goal)); setBase(goal.content_hash); }} onKeep={() => setBase(goal.content_hash)} />}
    <GoalFields form={form} onForm={setForm} />
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={busy || stale || !goalReady(form)}>{t("work.save")}</button>
      <button className="control-button" type="button" onClick={onCancel}>{t("work.cancel")}</button></div>
  </form>;
}

function Versions({ versions }: { versions: readonly GoalVersion[] }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <details className="product-audit"><summary>{t("goal.versions", { count: versions.length })}</summary>
    {[...versions].reverse().map((item) => <div key={item.id} className="work-version"><strong>{t("goal.version", { version: item.version })}</strong> <Chip value={item.status} />
      <small className="control-muted"> {date(item.confirmed_at || item.created_at)}</small><p>{item.objective}</p><GoalWords text={item} /></div>)}</details>;
}

export function GoalHistory({ events }: { events: readonly GoalEvent[] }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <Section title={t("goal.history")} testId="goal-history"><ul className="product-log">
    {events.map((event) => <li key={event.sequence_number}><strong>{codeText(t, "event", event.event_type)}</strong> <small className="control-muted">{date(event.event_time)}</small>
      <details><summary>{t("state.technical")}</summary><pre className="product-pre">{JSON.stringify(event.payload, null, 1)}</pre></details></li>)}</ul></Section>;
}
