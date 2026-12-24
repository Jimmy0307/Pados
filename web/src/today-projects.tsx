// SPDX-License-Identifier: AGPL-3.0-only
// The projects part of Today: a written summary put together from the counted facts (no model writes it), every project
// with its progress and when something last happened in it, the order the person gives them, and dates that collide.
import { useEffect, useRef, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import type { OpenItem } from "./item-links";
import { orderProjects } from "./planning-api";
import type { DateConflicts, ProjectProgress, TodayView } from "./planning-types";
import { Empty, Section } from "./product-ui";
import { useAction, WorkFailed } from "./work-ui";

const SUMMARY_NAMES = 5;

/** The sentences of the summary. Each one says only what the page also counts; a sentence with nothing to say is left out. */
export function summaryLines(t: Translate, view: TodayView): string[] {
  const { counts, portfolio, conflicts } = view;
  const names = (rows: readonly ProjectProgress[]): string[] => rows.slice(0, SUMMARY_NAMES).map((row) => row.name);
  const sum = (pick: (row: ProjectProgress) => number): number => portfolio.reduce((total, row) => total + pick(row), 0);
  const quiet = portfolio.filter((row) => row.quiet);
  const late = portfolio.filter((row) => row.overdue > 0);
  const total = sum((row) => row.tasks_total);
  if (!portfolio.length) return [t("summary.noProjects")];
  return [
    t("summary.projects", { projects: portfolio.length, goals: sum((row) => row.goals_open) }) + (total ? t("summary.tasks", { done: sum((row) => row.tasks_done), total }) : "") + t("summary.end"),
    counts.decisions ? t("summary.decisions", { count: counts.decisions }) : t("summary.noDecisions"),
    late.length ? t("summary.overdue", { count: sum((row) => row.overdue), names: names(late) }) : "",
    counts.running ? t("summary.running", { count: counts.running }) : "",
    counts.blocked ? t("summary.blocked", { count: counts.blocked }) : "",
    conflicts.count ? t("summary.conflicts", { count: conflicts.count }) : "",
    quiet.length ? t("summary.quiet", { count: quiet.length, days: view.quiet_days, names: names(quiet) }) : "",
    counts.accepted ? t("summary.accepted", { count: counts.accepted, days: view.accepted_days }) : "",
  ].filter(Boolean);
}

export function TodaySummary({ view }: { view: TodayView }): ReactElement {
  const t = useT();
  return <Section title={t("summary.title")} testId="today-summary">
    <p>{summaryLines(t, view).join(t("summary.join"))}</p>
    <p className="control-muted">{t("summary.source")}</p>
  </Section>;
}

export function ProgressBar({ name, done, total }: { name: string; done: number; total: number }): ReactElement {
  const t = useT();
  const text = total ? t("today.progress", { done, total }) : t("today.progress.none");
  return <span className="today-progress"><progress max={Math.max(total, 1)} value={done} aria-label={`${name}: ${text}`} /><small>{text}</small></span>;
}

/** Goals, late tasks and the last activity of a project in one line. */
export function ProjectFacts({ project }: { project: ProjectProgress }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <><small>{t("portfolio.goals", { open: project.goals_open, reached: project.goals_reached })}{project.overdue > 0 && ` · ${t("portfolio.overdue", { count: project.overdue })}`}
    {` · ${t("portfolio.last", { at: date(project.last_activity_at) })}`}</small>
    {project.quiet && <span className="work-chip work-chip-blocked" data-testid="quiet">{t("portfolio.quiet", { days: project.quiet_for_days })}</span>}</>;
}

export function moved<T>(items: readonly T[], from: number, by: -1 | 1): T[] {
  const to = from + by;
  if (to < 0 || to >= items.length) return [...items];
  return items.map((item, index) => index === from ? items[to] : index === to ? items[from] : item);
}

type PortfolioProps = { auth: ControlAuth; onSessionLost?: (error: unknown) => void; view: TodayView; onView: (view: TodayView) => void; onReload: () => void; onOpenProject: (projectId: string) => void };

export function Portfolio({ auth, onSessionLost, view, onView, onReload, onOpenProject }: PortfolioProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const rows = view.portfolio;
  const list = useRef<HTMLOListElement>(null);
  // After a move the same button of the same project has the focus again, or its other one at an end of the list.
  const wanted = useRef<{ id: string; by: -1 | 1 } | null>(null);
  useEffect(() => {
    const goal = wanted.current;
    if (action.busy || !goal) return;
    wanted.current = null;
    const row = [...(list.current?.children ?? [])].find((item) => item instanceof HTMLElement && item.dataset.project === goal.id);
    const buttons = [...(row?.querySelectorAll<HTMLButtonElement>("[data-by]") ?? [])];
    (buttons.find((item) => item.dataset.by === String(goal.by) && !item.disabled) ?? buttons.find((item) => !item.disabled))?.focus();
  });
  const move = (index: number, by: -1 | 1): void => {
    const shown = rows.map((row) => row.id);
    wanted.current = { id: rows[index].id, by };
    void action.run(async () => onView(await orderProjects(auth, view.today, moved(shown, index, by), shown)));
  };
  return <Section title={t("portfolio.title", { count: rows.length })} testId="today-portfolio">
    <p className="control-muted">{t("portfolio.rule", { days: view.quiet_days })}</p>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    {!rows.length && <Empty messageKey="summary.noProjects" />}
    <ol className="product-doc-list portfolio" ref={list}>{rows.map((row, index) => <li key={row.id} data-project={row.id} data-quiet={row.quiet}>
      <span className="today-item"><button className="link-button work-open" type="button" onClick={() => onOpenProject(row.id)}>{row.name}</button><ProjectFacts project={row} /></span>
      <ProgressBar name={row.name} done={row.tasks_done} total={row.tasks_total} />
      <span className="portfolio-move">{([-1, 1] as const).map((by) => <button key={by} type="button" className="control-button" data-by={by} disabled={action.busy || (by < 0 ? index === 0 : index === rows.length - 1)}
        aria-label={t(by < 0 ? "portfolio.up" : "portfolio.down", { name: row.name })} onClick={() => move(index, by)}>{by < 0 ? "↑" : "↓"}</button>)}</span></li>)}</ol>
  </Section>;
}

export function DateClashes({ conflicts, onOpenGoal }: { conflicts: DateConflicts; onOpenGoal: OpenItem }): ReactElement | null {
  const t = useT();
  const shown = conflicts.too_early.length + conflicts.same_day.length;
  return <Section title={t("clash.title", { count: conflicts.count })} testId="today-conflicts">
    <p className="control-muted">{t("clash.rule", { days: conflicts.ahead_days })}</p>
    {!shown && <Empty messageKey="today.none" />}
    <ul className="product-doc-list">
      {conflicts.too_early.map((item) => <li key={`${item.goal_id}:${item.task_id}:${item.other.title}`} data-clash="early"><span className="today-item"><button className="link-button work-open" type="button" onClick={() => onOpenGoal(item.project_id, item.goal_id, item.task_id ?? undefined)}>{item.title}</button>
        <small>{item.project_name} · {item.other.withheld ? t("clash.early.withheld", { due: item.due_date }) : t("clash.early", { due: item.due_date, other: item.other.title ?? "", project: item.other.project_name ?? "", needed: item.other.due_date ?? "" })}</small></span></li>)}
      {conflicts.same_day.map((day) => <li key={day.date} data-clash="day"><span className="today-item"><strong>{t("clash.day", { day: day.date })}</strong>
        <ul className="map-plain">{day.items.map((item) => <li key={item.task_id ?? item.goal_id}><button className="link-button" type="button" onClick={() => onOpenGoal(item.project_id, item.goal_id, item.task_id ?? undefined)}>{item.title}</button> <small>{item.project_name}</small></li>)}</ul></span></li>)}
    </ul>
    {conflicts.count > shown && <p className="control-muted">{t("today.more", { count: conflicts.count - shown })}</p>}
  </Section>;
}
