// SPDX-License-Identifier: AGPL-3.0-only
// 時程 (Timeline): goals, milestones and tasks by day, as a chart or as a table with the same facts, with the dates that
// can not all be kept, and the items that have no date yet. On a phone the table is shown first.
import { useMemo, useState, type FormEvent, type ReactElement } from "react";
import type { PlanningPageProps } from "./board-page";
import { hasControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import type { OpenItem } from "./item-links";
import { localDay, timelineRows, type TimelineRow } from "./planning";
import { archiveMilestone, createMilestone, editMilestone, planningPage } from "./planning-api";
import { DayField } from "./planning-fields";
import type { Conflict, Milestone, PlanningPage } from "./planning-types";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { requestKey } from "./request-key";
import { RowName, TimelineChart } from "./timeline-chart";
import { codeText, Field, PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

const PHONE = "(max-width: 600px)";
const VIEWS = ["chart", "table"] as const;
type View = (typeof VIEWS)[number];

export function TimelinePage({ auth, onSessionLost, selected, onSelect, onOpenGoal }: PlanningPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  const list = projects.data?.projects ?? [];
  const projectId = list.some((row) => row.id === selected) ? selected : list[0]?.id ?? null;
  const page = useLoad(projectId ? () => planningPage(auth, projectId) : null, [auth, projectId], onSessionLost, { keep: true });
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const failure = projects.error ?? page.error;
  return <>
    <PageTitle title="timeline.title" detail="timeline.detail" onRefresh={page.reload} />
    {(projects.loading || page.loading) && !page.data && <Loading />}
    {Boolean(failure) && <WorkFailed error={failure} onRetry={() => { projects.reload(); page.reload(); }} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && <ProjectSelect projects={list} value={projectId} onChange={onSelect} />}
    {page.data && page.data.project.id === projectId && <Timeline key={projectId} page={page.data} auth={auth} onSessionLost={onSessionLost} onReload={page.reload} onOpenGoal={onOpenGoal} />}
  </>;
}

type TimelineProps = Access & { page: PlanningPage; onReload: () => void; onOpenGoal: OpenItem };

function Timeline({ page, auth, onSessionLost, onReload, onOpenGoal }: TimelineProps): ReactElement {
  const t = useT();
  const [view, setView] = useState<View>(() => window.matchMedia(PHONE).matches ? "table" : "chart");
  const today = localDay();
  const { dated, undated } = useMemo(() => timelineRows(page, today), [page, today]);
  const open = (row: TimelineRow): void => { if (row.goalId) onOpenGoal(page.project.id, row.goalId, row.taskId ?? undefined); };
  return <>
    {page.truncated && <p className="work-note">{t("planning.truncated")}</p>}
    <Conflicts page={page} onOpenGoal={onOpenGoal} />
    <Section title={t("timeline.dated")} testId="timeline">
      <div className="product-actions map-modes" role="group" aria-label={t("timeline.view")}>{VIEWS.map((item) => <button key={item} type="button" className={`control-button${view === item ? " product-primary" : ""}`} aria-pressed={view === item} onClick={() => setView(item)}>{t(`timeline.view.${item}`)}</button>)}</div>
      {!dated.length ? <Empty messageKey="timeline.empty" /> : view === "chart" ? <TimelineChart page={page} rows={dated} today={today} onOpen={open} /> : <TimelineTable rows={dated} onOpen={open} />}
    </Section>
    <Section title={t("timeline.undated", { count: undated.length })} testId="timeline-undated">
      {!undated.length ? <Empty messageKey="timeline.undated.empty" /> : <ul className="product-doc-list">{undated.map((row) => <li key={row.id}><RowName row={row} onOpen={open} /></li>)}</ul>}
    </Section>
    <Milestones page={page} auth={auth} onSessionLost={onSessionLost} onReload={onReload} />
  </>;
}

export function conflictText(t: Translate, conflict: Conflict): string {
  return codeText(t, "timeline.conflict", conflict.code).replace("{other}", conflict.other ?? t("timeline.conflict.hidden"));
}

function Conflicts({ page, onOpenGoal }: { page: PlanningPage; onOpenGoal: OpenItem }): ReactElement | null {
  const t = useT();
  if (!page.conflicts.length) return null;
  const goals = new Map(page.goals.map((goal) => [goal.id, goal]));
  const name = (item: Conflict): string => { const goal = goals.get(item.goal_id); return (item.task_id ? goal?.tasks.find((task) => task.id === item.task_id)?.title : goal?.objective) ?? ""; };
  return <Section title={t("timeline.conflicts", { count: page.conflicts.length })} testId="timeline-conflicts"><ul className="product-doc-list">
    {page.conflicts.map((item, index) => <li key={index}><span><button className="link-button work-open" type="button" onClick={() => onOpenGoal(page.project.id, item.goal_id, item.task_id ?? undefined)}>{name(item)}</button> <small>{conflictText(t, item)}</small></span></li>)}
  </ul></Section>;
}

function TimelineTable({ rows, onOpen }: { rows: readonly TimelineRow[]; onOpen: (row: TimelineRow) => void }): ReactElement {
  const t = useT();
  const cell = (key: "start" | "due" | "state" | "waits" | "conflict", content: ReactElement | string): ReactElement => <td data-label={t(`timeline.col.${key}`)}>{content}</td>;
  return <table className="control-table timeline-table" data-testid="timeline-table"><thead><tr><th>{t("timeline.col.item")}</th><th>{t("timeline.col.start")}</th><th>{t("timeline.col.due")}</th><th>{t("timeline.col.state")}</th><th>{t("timeline.col.waits")}</th><th>{t("timeline.col.conflict")}</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id} data-row={row.title}><th scope="row"><RowName row={row} onOpen={onOpen} /></th>{cell("start", row.start ?? "—")}
      {cell("due", <span className={row.overdue ? "due-late" : ""}>{row.due ?? "—"}{row.overdue && ` (${t("planning.overdue")})`}</span>)}
      {cell("state", row.kind === "MILESTONE" ? "—" : row.kind === "GOAL" ? t(row.state === "DONE" ? "timeline.goalDone" : "timeline.goalOpen") : codeText(t, "task.state", row.state))}
      {cell("waits", row.waitsFor.length ? t("list.names", { names: row.waitsFor }) : "—")}{cell("conflict", row.conflicts.length ? row.conflicts.map((item) => conflictText(t, item)).join(" ") : "—")}</tr>)}</tbody></table>;
}

type MilestonesProps = Access & { page: PlanningPage; onReload: () => void };

function Milestones({ page, auth, onSessionLost, onReload }: MilestonesProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [form, setForm] = useState({ title: "", due: "" });
  const [editing, setEditing] = useState<Milestone | null>(null);
  const [key] = useState(() => requestKey("web-milestone"));
  const project = page.project.id;
  const change = async (work: () => Promise<unknown>): Promise<boolean> => { const done = await action.run(async () => { await work(); }); if (done) onReload(); return done; };
  const reset = (): void => { setEditing(null); setForm({ title: "", due: "" }); };
  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    const due = form.due || null;
    if (await change(() => editing ? editMilestone(auth, project, editing, form.title, due) : createMilestone(auth, project, form.title, due, key.of(form)))) { key.settle(); reset(); }
  };
  const edit = (row: Milestone): void => { action.clear(); setEditing(row); setForm({ title: row.title, due: row.due_date ?? "" }); };
  return <Section title={t("milestones.title")} testId="milestones">
    <p className="control-muted">{t("milestones.detail")}</p>
    <ul className="product-doc-list">{page.milestones.map((row) => <li key={row.id}><span>◆ {row.title} <small className="control-muted">{row.due_date ?? t("milestones.noDate")}{row.archived_at && ` · ${t("planning.archived")}`}</small></span>
      <span className="product-actions">{!row.archived_at && <button className="control-button" type="button" disabled={action.busy} aria-label={t("milestones.editNamed", { title: row.title })} onClick={() => edit(row)}>{t("goal.edit")}</button>}
        <button className="control-button" type="button" disabled={action.busy} aria-label={t(row.archived_at ? "milestones.restoreNamed" : "milestones.archiveNamed", { title: row.title })} onClick={() => void change(() => archiveMilestone(auth, project, row, !row.archived_at))}>{t(row.archived_at ? "tasks.restore" : "milestones.archive")}</button></span></li>)}</ul>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); reset(); onReload(); }} />}
    <form className="control-form work-form" onSubmit={(event) => void submit(event)}><h3>{editing ? t("milestones.editNamed", { title: editing.title }) : t("milestones.new")}</h3><div className="work-fields">
      <Field label={t("task.title")} name="milestone-title" value={form.title} maxLength={140} onChange={(title) => setForm({ ...form, title })} />
      <DayField label={t("planning.due")} name="milestone-due" value={form.due} onChange={(due) => setForm({ ...form, due })} /></div>
      <div className="product-actions"><button className="control-button" type="submit" disabled={action.busy || !form.title.trim()}>{t(editing ? "work.save" : "milestones.add")}</button>
        {editing && <button className="control-button" type="button" onClick={reset}>{t("work.cancel")}</button>}</div></form>
  </Section>;
}
