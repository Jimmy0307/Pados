// SPDX-License-Identifier: AGPL-3.0-only
// A new schedule: the work (the same form as a single request), when to ask for it, and when to stop.
import { useRef, useState, type FormEvent, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { translate, useT, type MessageKey } from "./i18n";
import { KindFields, KindSelect } from "./kind-form";
import { DayField } from "./planning-fields";
import { requestKey } from "./request-key";
import { WEEKDAYS } from "./schedule-view";
import { formReady, newForm, scheduleBody, type ScheduleBody, type ScheduleForm } from "./schedules-api";
import { documentsOf, emptyInputs, inputsReady, sentInputs, type KindField, type KindInputs, type WorkKindView } from "./work-kinds";
import { Field } from "./work-ui";

type FormProps = { auth: ControlAuth; projectId: string; kinds: readonly WorkKindView[]; busy: boolean; onCreate: (body: ScheduleBody, key: string) => Promise<boolean> };
type Part = { form: ScheduleForm; set: (change: Partial<ScheduleForm>) => void };

const both = (key: MessageKey): { zh: string; en: string } => ({ zh: translate("zh-TW", key), en: translate("en", key) });
/** For a kind that takes no document itself: the document that is only watched. */
const watched = (): KindField => ({ name: "watched", kind: "DOCUMENTS", label: both("schedule.document"), maximum: 1, help: null, required: true, formats: [], choices: [], columns: [] });

export function NewSchedule({ auth, projectId, kinds, busy, onCreate }: FormProps): ReactElement {
  const t = useT();
  const first = kinds.find((kind) => !kind.refusal);
  const [form, setForm] = useState<ScheduleForm>(() => newForm(first?.id ?? ""));
  const [values, setValues] = useState<KindInputs>(() => emptyInputs(first));
  const key = useRef(requestKey("schedule")).current;
  const kind = kinds.find((item) => item.id === form.kind);
  const set = (change: Partial<ScheduleForm>): void => setForm((now) => ({ ...now, ...change }));
  const chooseKind = (id: string): void => { set({ kind: id, document: "" }); setValues(emptyInputs(kinds.find((item) => item.id === id))); };
  // A document that is no longer chosen for the work is not watched either.
  const named = (kind?.inputs ?? []).filter((field) => field.kind === "DOCUMENTS");
  const whole = !named.length || named.some((field) => documentsOf(values[field.name]).some((item) => item.document_id === form.document)) ? form : { ...form, document: "" };
  const ready = formReady(whole) && inputsReady(kind, values);
  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    const body = scheduleBody(whole, sentInputs(kind, values));
    if (await onCreate(body, key.of(body))) { key.settle(); setForm(newForm(form.kind, form.zone)); setValues(emptyInputs(kind)); }
  };
  return <form className="control-form work-form" onSubmit={(event) => void submit(event)} data-testid="schedule-form">
    <Field label={t("schedule.name")} name="schedule-title" value={form.title} maxLength={300} onChange={(title) => set({ title })} />
    <KindSelect kinds={kinds} value={form.kind} name="schedule-kind" label={t("schedule.kind")} onChange={chooseKind} />
    <KindFields auth={auth} projectId={projectId} kind={kind} values={values} onValues={setValues} />
    <Field label={t("schedule.text")} name="schedule-text" rows={2} value={form.text} onChange={(text) => set({ text })} />
    <label className="work-field">{t("schedule.trigger")}<select className="control-input" name="schedule-trigger" value={form.trigger} onChange={(event) => set({ trigger: event.target.value === "DOCUMENT" ? "DOCUMENT" : "TIME" })}>
      <option value="TIME">{t("schedule.trigger.TIME")}</option><option value="DOCUMENT">{t("schedule.trigger.DOCUMENT")}</option></select></label>
    {form.trigger === "TIME" ? <TimePart form={form} set={set} /> : <DocumentPart form={form} set={set} auth={auth} projectId={projectId} kind={kind} values={values} />}
    <LimitsPart form={form} set={set} />
    <p className="control-muted">{t("schedule.frozen")}</p>
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={busy || !ready}>{t("schedule.create")}</button></div>
  </form>;
}

function TimePart({ form, set }: Part): ReactElement {
  const t = useT();
  const toggle = (day: number): void => set({ weekdays: form.weekdays.includes(day) ? form.weekdays.filter((one) => one !== day) : [...form.weekdays, day] });
  return <><div className="work-fields">
    <label className="work-field">{t("schedule.repeat")}<select className="control-input" name="schedule-repeat" value={form.repeat} onChange={(event) => set({ repeat: event.target.value as ScheduleForm["repeat"] })}>
      {(["DAILY", "WEEKLY", "ONCE"] as const).map((repeat) => <option key={repeat} value={repeat}>{t(`schedule.repeat.${repeat}`)}</option>)}</select></label>
    {form.repeat === "ONCE" && <DayField label={t("schedule.on")} name="schedule-on" value={form.on} onChange={(on) => set({ on })} />}
    <label className="work-field">{t("schedule.at")}<input className="control-input" type="time" name="schedule-at" value={form.at} onChange={(event) => set({ at: event.target.value })} /></label>
    <Field label={t("schedule.zone")} name="schedule-zone" value={form.zone} maxLength={80} hint={t("schedule.zone.hint")} onChange={(zone) => set({ zone })} /></div>
    {form.repeat === "WEEKLY" && <fieldset className="product-capabilities"><legend>{t("schedule.weekdays")}</legend>
      {WEEKDAYS.map((day) => <label key={day}><input type="checkbox" name={`schedule-day-${day}`} checked={form.weekdays.includes(day)} onChange={() => toggle(day)} />{t(`schedule.day.${day}`)}</label>)}</fieldset>}
    <label className="work-field">{t("schedule.late")}<select className="control-input" name="schedule-late" value={form.late} onChange={(event) => set({ late: event.target.value === "SKIP" ? "SKIP" : "RUN_ONCE" })}>
      <option value="RUN_ONCE">{t("schedule.late.RUN_ONCE")}</option><option value="SKIP">{t("schedule.late.SKIP")}</option></select></label></>;
}

function DocumentPart({ form, set, auth, projectId, kind, values }: Part & { auth: ControlAuth; projectId: string; kind: WorkKindView | undefined; values: KindInputs }): ReactElement {
  const t = useT();
  const [picked, setPicked] = useState<KindInputs>({});
  const [field] = useState(watched);
  const fields = (kind?.inputs ?? []).filter((item) => item.kind === "DOCUMENTS");
  if (!fields.length && kind) return <KindFields auth={auth} projectId={projectId} kind={{ ...kind, inputs: [field] }} values={picked} onValues={(next) => { setPicked(next); set({ document: documentsOf(next.watched)[0]?.document_id ?? "" }); }} />;
  const chosen = fields.flatMap((item) => documentsOf(values[item.name]));
  const current = chosen.some((item) => item.document_id === form.document) ? form.document : "";
  return <label className="work-field">{t("schedule.document")}<select className="control-input" name="schedule-document" value={current} disabled={!chosen.length} onChange={(event) => set({ document: event.target.value })}>
    <option value="" />{chosen.map((item) => <option key={item.document_id} value={item.document_id}>{item.title ?? item.document_id}</option>)}</select>
    <small className="control-muted">{t(chosen.length ? "schedule.document.hint" : "schedule.document.choose")}</small></label>;
}

function LimitsPart({ form, set }: Part): ReactElement {
  const t = useT();
  const number = (name: string, label: string, value: string, most: number, change: (value: string) => void): ReactElement =>
    <label className="work-field">{label}<input className="control-input" type="number" inputMode="numeric" min={1} max={most} name={name} value={value} onChange={(event) => change(event.target.value)} /></label>;
  return <div className="work-fields">{number("schedule-wait", t("schedule.wait"), form.wait, 720, (wait) => set({ wait }))}
    <DayField label={t("schedule.ends")} name="schedule-ends" value={form.ends} onChange={(ends) => set({ ends })} />
    {number("schedule-max", t("schedule.max"), form.max, 10_000, (max) => set({ max }))}</div>;
}
