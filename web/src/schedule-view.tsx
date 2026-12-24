// SPDX-License-Identifier: AGPL-3.0-only
// How a schedule is shown: its rule in words, its next times and its history; and the short list on the today and
// monitor pages. The times are the server's.
import { useContext, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { hasControlAuth } from "./control-auth";
import { LocaleContext, useT, type Translate } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { useLoad } from "./product-load";
import { Empty, Section } from "./product-ui";
import { allSchedules, soon, type Runner, type Schedule, type ScheduleRun } from "./schedules-api";
import { ServerText, StatusLabel } from "./status-label";
import { labelText } from "./work-kinds";
import { codeText, WorkFailed } from "./work-ui";

export const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6] as const;

export function ruleText(t: Translate, item: Pick<Schedule, "rule" | "document_title">): string {
  const { rule } = item;
  if (!rule) return t("schedule.rule.DOCUMENT", { title: item.document_title ?? "" });
  return t(`schedule.rule.${rule.repeat}`, { at: rule.at, zone: rule.zone, on: rule.on ?? "", days: WEEKDAYS.filter((day) => rule.weekdays.includes(day)).map((day) => t(`schedule.day.${day}`)) });
}

export function RunnerNote({ runner }: { runner: Runner }): ReactElement {
  const t = useT();
  return <p className={runner.state === "WORKING" ? "control-muted" : "work-note"} data-testid="schedule-runner" data-state={runner.state}>{codeText(t, "schedule.runner", runner.state)}
    {runner.error && <> <ServerText value={runner.error} /></>}</p>;
}

export type OpenWork = { onOpenRequest: (projectId: string, requestId: string) => void; onOpenRun: (projectId: string, loopId: string) => void };
type CardProps = OpenWork & { item: Schedule; busy: boolean; onChange: (item: Schedule, verb: "pause" | "resume" | "delete") => void };

export function ScheduleCard({ item, busy, onChange, onOpenRequest, onOpenRun }: CardProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const locale = useContext(LocaleContext);
  return <article className="work-item" data-testid="schedule" data-status={item.status}>
    <h3>{item.title}</h3>
    <p><StatusLabel value={item.status} /> <small className="control-muted">{item.kind_label ? labelText(item.kind_label, locale) : <code>{item.work_kind}</code>}</small></p>
    <p>{ruleText(t, item)}{item.ends_on && ` · ${t("schedule.until", { day: item.ends_on })}`}</p>
    {item.status_code && <p className="work-note">{codeText(t, "schedule.status", item.status_code)}</p>}
    {item.project_archived && <p className="work-note">{t("schedule.archived")}</p>}
    {item.input_lines.length > 0 && <ul className="map-plain">{item.input_lines.map((line) => <li key={line}><small className="control-muted">{line}</small></li>)}</ul>}
    <dl className="work-facts">
      <div><dt>{t("schedule.next")}</dt><dd data-testid="schedule-next">{item.trigger === "DOCUMENT" && item.status === "ACTIVE" ? t("schedule.next.document", { title: item.document_title ?? "", version: (item.document_seen ?? 0) + 1 })
        : item.upcoming.length ? <ul className="map-plain">{item.upcoming.map((at) => <li key={at}>{date(at)}</li>)}</ul> : t("schedule.next.none")}</dd></div>
      <div><dt>{t("schedule.asked")}</dt><dd>{item.max_requests ? t("schedule.asked.of", { asked: item.asked, max: item.max_requests }) : item.asked}</dd></div>
      {item.trigger === "TIME" && <div><dt>{t("schedule.late")}</dt><dd>{t(`schedule.late.${item.late}`)}</dd></div>}
    </dl>
    <p className="control-muted">{t("schedule.waits", { hours: item.wait_hours })}</p>
    <div className="product-actions">
      {item.status === "ACTIVE" && <button className="control-button" type="button" disabled={busy} title={t("schedule.pause.note")} onClick={() => onChange(item, "pause")}>{t("schedule.pause")}</button>}
      {item.status === "PAUSED" && <button className="control-button product-primary" type="button" disabled={busy} onClick={() => onChange(item, "resume")}>{t("schedule.resume")}</button>}
      <button className="control-button" type="button" disabled={busy} onClick={() => { if (window.confirm(t("schedule.delete.ask", { title: item.title }))) onChange(item, "delete"); }}>{t("schedule.delete")}</button></div>
    {item.status === "PAUSED" && <p className="control-muted">{t("schedule.pause.note")}</p>}
    <details className="product-audit" open={item.history.length > 0 || undefined}><summary>{t("schedule.history", { count: item.history.length })}</summary>
      {!item.history.length && <Empty messageKey="schedule.history.empty" />}
      <ul className="product-doc-list">{item.history.map((run) => <HistoryRow key={run.id} run={run} projectId={item.project_id} onOpenRequest={onOpenRequest} onOpenRun={onOpenRun} />)}</ul></details>
  </article>;
}

const runText = (t: Translate, run: ScheduleRun): string => codeText(t, "schedule.run", run.state === "ASKED" && run.approved ? "APPROVED" : run.state);

function HistoryRow({ run, projectId, onOpenRequest, onOpenRun }: OpenWork & { run: ScheduleRun; projectId: string }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const { request_id: requestId, loop_id: loopId } = run;
  return <li data-testid="schedule-run" data-state={run.state}><span className="today-item"><span>{date(run.due_at)}{run.document_version !== null && ` · ${t("schedule.version", { version: run.document_version })}`}</span>
    <small>{runText(t, run)}{run.expires_at && !run.approved && ` · ${t("schedule.closes", { at: date(run.expires_at) })}`}</small>
    {run.code && <small><ServerText value={run.code} /></small>}
    {run.missed > 0 && <small>{t("schedule.missed", { count: run.missed })}</small>}
    {run.loop_status && <small>{codeText(t, "run.status", run.loop_status)}</small>}</span>
    <span className="product-actions">{requestId && <button className="control-button" type="button" onClick={() => onOpenRequest(projectId, requestId)}>{t("schedule.openRequest")}</button>}
      {loopId && <button className="control-button" type="button" onClick={() => onOpenRun(projectId, loopId)}>{t("schedule.openRun")}</button>}</span></li>;
}

type SoonProps = { auth: ControlAuth; onSessionLost?: (error: unknown) => void; onSchedules: () => void; onOpenRequest: OpenWork["onOpenRequest"] };

/** On the today and monitor pages: what a schedule asked and what comes next, over all projects. */
export function SoonScheduled({ auth, onSessionLost, onSchedules, onOpenRequest }: SoonProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const allowed = hasControlAuth(auth);
  const found = useLoad(allowed ? () => allSchedules(auth) : null, [auth, allowed], onSessionLost, { keep: true });
  const items = soon(found.data?.schedules ?? []);
  return <Section title={t("schedule.soon")} testId="schedules-soon">
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {found.data && items.length > 0 && found.data.runner.state !== "WORKING" && <RunnerNote runner={found.data.runner} />}
    {found.data && !items.length && <Empty messageKey="schedule.soon.none" />}
    <ul className="product-doc-list">{items.map((item) => { const open = item.history[0]?.state === "ASKED" ? item.history[0] : null;
      return <li key={item.id}><span className="today-item"><button className="link-button work-open" type="button" onClick={() => open?.request_id ? onOpenRequest(item.project_id, open.request_id) : onSchedules()}>{item.title}</button>
        <small>{item.project_name} · {open ? runText(t, open) : date(item.next_run_at ?? undefined)}</small></span></li>; })}</ul>
    <button className="control-button" type="button" onClick={onSchedules}>{t("schedule.soon.open")}</button>
  </Section>;
}
