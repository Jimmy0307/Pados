// SPDX-License-Identifier: AGPL-3.0-only
// 今天 (Today): what needs a person, what is late, what runs and what waits, over all projects. The suggested order is a
// fixed rule of the server and every entry says why it is there. Nothing starts from this page; it only opens things.
import { useState, type ReactElement, type ReactNode } from "react";
import { hasControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import type { OpenItem } from "./item-links";
import { linkName, localDay } from "./planning";
import { todayView } from "./planning-api";
import { DueMark } from "./planning-fields";
import type { GoalProgress, Reason, Suggestion, TodayItem, TodayView } from "./planning-types";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { SoonScheduled } from "./schedule-view";
import { DateClashes, Portfolio, ProgressBar, TodaySummary } from "./today-projects";
import { codeText, PageTitle, WorkFailed, type Access } from "./work-ui";

type TodayPageProps = Access & { onOpenGoal: OpenItem; onOpenRun: (projectId: string, loopId: string) => void; onDecisions: () => void; onSchedules: () => void; onOpenProject: (projectId: string) => void; onOpenRequest: (projectId: string, requestId: string) => void };

export function TodayPage({ auth, onSessionLost, onOpenGoal, onOpenRun, onDecisions, onSchedules, onOpenRequest, onOpenProject }: TodayPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const [day, setDay] = useState(localDay);
  const view = useLoad(allowed ? () => todayView(auth, day) : null, [auth, allowed, day], onSessionLost, { keep: true });
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const refresh = (): void => { const now = localDay(); if (now === day) view.reload(); else setDay(now); };
  const open = { onOpenGoal, onOpenRun, onDecisions };
  return <>
    <PageTitle title="today.title" detail="today.detail" onRefresh={refresh} />
    {view.loading && !view.data && <Loading />}
    {Boolean(view.error) && <WorkFailed error={view.error} onRetry={refresh} />}
    {view.data && <>
      <TodaySummary view={view.data} />
      <Counts view={view.data} />
      {view.data.truncated && <p className="work-note">{t("planning.truncated")}</p>}
      <Suggested items={view.data.suggested} {...open} />
      <Lists view={view.data} {...open} />
      <DateClashes conflicts={view.data.conflicts} onOpenGoal={onOpenGoal} />
      <Portfolio auth={auth} onSessionLost={onSessionLost} view={view.data} onView={view.put} onReload={refresh} onOpenProject={onOpenProject} />
      <SoonScheduled key={view.data.today} auth={auth} onSessionLost={onSessionLost} onSchedules={onSchedules} onOpenRequest={onOpenRequest} />
      <Goals goals={view.data.goals} onOpenGoal={onOpenGoal} />
    </>}
  </>;
}

type Open = Pick<TodayPageProps, "onOpenGoal" | "onOpenRun" | "onDecisions">;
const COUNTS = ["decisions", "overdue", "due_soon", "running", "blocked", "accepted"] as const;

function Counts({ view }: { view: TodayView }): ReactElement {
  const t = useT();
  const params = { days: view.soon_days, accepted: view.accepted_days };
  return <dl className="today-counts" data-testid="today-counts">{COUNTS.map((name) => <div key={name} data-count={name}><dt>{t(`today.${name}`, params)}</dt><dd>{view.counts[name]}</dd></div>)}</dl>;
}

export function reasonText(t: Translate, reason: Reason): string {
  return codeText(t, "today.reason", reason.code).replace("{days}", String(reason.days ?? "")).replace("{count}", String(reason.count ?? ""));
}

function Suggested({ items, onOpenGoal, onDecisions }: Open & { items: readonly Suggestion[] }): ReactElement {
  const t = useT();
  return <Section title={t("today.suggested")} testId="today-suggested">
    <p className="control-muted">{t("today.suggested.detail")}</p>
    {!items.length && <Empty messageKey="today.suggested.empty" />}
    <ol className="today-order">{items.map((item) => <li key={item.kind === "TASK" ? item.task_id : item.id} data-rule={item.rule}>
      <button className="link-button work-open" type="button" onClick={() => item.kind === "TASK" ? onOpenGoal(item.project_id, item.goal_id, item.task_id ?? undefined) : onDecisions()}>{item.title}</button>
      <small className="control-muted">{item.project_name}{item.kind === "TASK" && ` · ${item.goal_objective}`}</small>
      <small className="today-reason">{t("list.names", { names: item.reasons.map((reason) => reasonText(t, reason)) })}</small></li>)}</ol>
    <details className="product-audit"><summary>{t("today.rules")}</summary><ol className="today-rules">{([1, 2, 3, 4, 5, 6] as const).map((rule) => <li key={rule}>{t(`today.rule.${rule}`)}</li>)}</ol><p className="control-muted">{t("today.rules.ties")}</p></details>
  </Section>;
}

type ListProps = { title: string; testId: string; count: number; shown: number; children: ReactNode };

function List({ title, testId, count, shown, children }: ListProps): ReactElement {
  const t = useT();
  return <Section title={`${title} (${count})`} testId={testId}>{count === 0 ? <Empty messageKey="today.none" /> : <ul className="product-doc-list">{children}</ul>}
    {count > shown && <p className="control-muted">{t("today.more", { count: count - shown })}</p>}</Section>;
}

function Item({ item, onOpenGoal, children }: { item: TodayItem; onOpenGoal: OpenItem; children?: ReactNode }): ReactElement {
  const t = useT();
  return <li><span className="today-item"><button className="link-button work-open" type="button" onClick={() => onOpenGoal(item.project_id, item.goal_id, item.task_id ?? undefined)}>{item.title}</button>
    <small>{item.project_name}{item.kind === "GOAL" && ` · ${t("timeline.kind.GOAL")}`}</small> <DueMark due={item.due_date} state={item.state} />{children}</span></li>;
}

function Lists({ view, onOpenGoal, onOpenRun, onDecisions }: Open & { view: TodayView }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const title = (name: (typeof COUNTS)[number]): string => t(`today.${name}`, { days: view.soon_days, accepted: view.accepted_days });
  const list = (name: (typeof COUNTS)[number], children: ReactNode): ReactElement => <List title={title(name)} testId={`today-${name}`} count={view.counts[name]} shown={view[name].length}>{children}</List>;
  return <div className="product-grid">
    {list("decisions", view.decisions.map((item) => <li key={item.id}><span className="today-item"><button className="link-button work-open" type="button" onClick={onDecisions}>{item.title}</button><small>{item.project_name}</small></span></li>))}
    {list("overdue", view.overdue.map((item) => <Item key={item.task_id ?? item.goal_id} item={item} onOpenGoal={onOpenGoal} />))}
    {list("due_soon", view.due_soon.map((item) => <Item key={item.task_id ?? item.goal_id} item={item} onOpenGoal={onOpenGoal} />))}
    {list("running", view.running.map((run) => <li key={run.id}><span className="today-item">{run.kind === "LOOP" ? <button className="link-button work-open" type="button" onClick={() => onOpenRun(run.project_id, run.id)}>{run.objective}</button> : <span>{run.objective}</span>}
      <small>{run.project_name} · {codeText(t, "run.status", run.status)}{run.step && ` · ${run.step.title}`}</small></span></li>))}
    {list("blocked", view.blocked.map((item) => <Item key={item.task_id} item={item} onOpenGoal={onOpenGoal}>
      <small>{item.state === "FAILED" ? t("today.failed") : t("task.waitingFor", { names: [...item.waiting_for, ...item.waiting_outside.map(linkName)] })}</small></Item>))}
    {list("accepted", view.accepted.map((item) => <li key={item.id}><span className="today-item"><button className="link-button work-open" type="button" onClick={() => onOpenRun(item.project_id, item.loop_id)}>{item.objective}</button>
      <small>{item.project_name} · {formatDate(item.accepted_at)}</small></span></li>))}
  </div>;
}

function Goals({ goals, onOpenGoal }: { goals: readonly GoalProgress[]; onOpenGoal: OpenItem }): ReactElement {
  const t = useT();
  return <Section title={t("today.goals")} testId="today-goals">
    {!goals.length && <Empty messageKey="today.goals.empty" />}
    <ul className="product-doc-list">{goals.map((goal) => <li key={goal.id}><span className="today-item"><button className="link-button work-open" type="button" onClick={() => onOpenGoal(goal.project_id, goal.id)}>{goal.objective}</button><small>{goal.project_name}</small> <DueMark due={goal.due_date} state={goal.total > 0 && goal.done === goal.total ? "DONE" : "OPEN"} /></span>
        <ProgressBar name={goal.objective} done={goal.done} total={goal.total} /></li>)}</ul>
  </Section>;
}
