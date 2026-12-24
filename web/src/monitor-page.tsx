// SPDX-License-Identifier: AGPL-3.0-only
// 執行監看 (Monitor): what runs now. TaskLoops, jobs outside a loop, and the factory runs of this computer (read only).
import { useEffect, useState, type ReactElement } from "react";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { durationText } from "./goal-tasks";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { loadEvidence } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { routeHash } from "./router";
import { RunActions } from "./run-actions";
import { SoonScheduled } from "./schedule-view";
import { factoryRun, factoryRuns, liveRuns } from "./work-api";
import type { FactoryRun, RunRow } from "./work-types";
import { codeText, PageTitle, WorkFailed, type Access } from "./work-ui";
import { ServerText, StatusLabel } from "./status-label";

export const REFRESH_MS = 5000;

type MonitorPageProps = Access & { onSchedules: () => void; onOpenRequest: (projectId: string, requestId: string) => void; onOpenRun: (projectId: string, loopId: string) => void; onOpenGoal: (projectId: string, goalId: string) => void };

/** Read again every few seconds, only while the page is visible. */
export function useRefresh(reload: () => void, active: boolean): void {
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => { if (document.visibilityState === "visible") reload(); }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [reload, active]);
}

export function MonitorPage({ auth, onSessionLost, onSchedules, onOpenRequest, onOpenRun, onOpenGoal }: MonitorPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const [live, setLive] = useState(true);
  const runs = useLoad(allowed ? () => liveRuns(auth) : null, [auth, allowed], onSessionLost);
  const factory = useLoad(allowed ? () => factoryRuns(auth) : null, [auth, allowed], onSessionLost);
  // After a failure the person retries: a page that keeps asking would hide the message. A slow answer is waited for, not asked for again.
  useRefresh(runs.reload, allowed && live && !runs.error && !runs.loading);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const all = [...(runs.data?.loops ?? []), ...(runs.data?.jobs ?? [])];
  const row = (run: RunRow): ReactElement => <RunCard key={run.id} run={run} auth={auth} onSessionLost={onSessionLost} onDone={runs.reload} onOpenRequest={onOpenRequest} onOpenRun={onOpenRun} onOpenGoal={onOpenGoal} />;
  const open = all.filter((run) => !run.finished);
  const ended = all.filter((run) => run.finished);
  return <>
    <PageTitle title="monitor.title" detail="monitor.detail" onRefresh={() => { runs.reload(); factory.reload(); }} />
    <label className="work-check"><input type="checkbox" checked={live} onChange={(event) => setLive(event.target.checked)} />{t("monitor.live", { seconds: REFRESH_MS / 1000 })}</label>
    <Section title={t("monitor.open", { count: open.length })} testId="monitor-open">
      {runs.loading && !runs.data && <Loading />}
      {Boolean(runs.error) && <WorkFailed error={runs.error} onRetry={runs.reload} />}
      {runs.data?.driver && <p className={runs.data.driver.state === "WORKING" ? "control-muted" : "work-note"} data-testid="step-driver" data-state={runs.data.driver.state}>{codeText(t, "driver.state", runs.data.driver.state)}{runs.data.driver.error && <> <code>{runs.data.driver.error}</code></>}</p>}
      {runs.data && !open.length && <Empty messageKey="monitor.none" />}
      {open.map(row)}
      {runs.data?.truncated && <p className="control-muted">{t("map.truncated")}</p>}
    </Section>
    <SoonScheduled auth={auth} onSessionLost={onSessionLost} onSchedules={onSchedules} onOpenRequest={onOpenRequest} />
    <Section title={t("monitor.factory")} testId="monitor-factory"><p className="control-muted">{t("monitor.factory.detail")}</p>
      {Boolean(factory.error) && <WorkFailed error={factory.error} onRetry={factory.reload} />}
      {factory.data && !factory.data.runs.length && <Empty messageKey="monitor.factory.none" />}
      {factory.data?.runs.map((run) => <FactoryCard key={run.id} run={run} auth={auth} />)}
    </Section>
    {ended.length > 0 && <details className="product-audit" data-testid="monitor-ended"><summary>{t("monitor.ended", { count: ended.length })}</summary>{ended.map(row)}</details>}
  </>;
}

type RunCardProps = Access & { run: RunRow; onDone: () => void; onOpenRequest: MonitorPageProps["onOpenRequest"]; onOpenRun: MonitorPageProps["onOpenRun"]; onOpenGoal: MonitorPageProps["onOpenGoal"] };

function RunCard({ run, auth, onSessionLost, onDone, onOpenRequest, onOpenRun, onOpenGoal }: RunCardProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const { goal_id: goalId, request_id: requestId } = run;
  return <article className="work-item" data-testid="run" data-state={run.status}>
    <h3>{run.objective}</h3>
    <p><span className={`work-chip${run.stale ? " work-chip-blocked" : ""}`}>{codeText(t, "run.status", run.status)}</span> <small className="control-muted">{run.project_name} · {t(run.kind === "LOOP" ? "monitor.kind.LOOP" : "monitor.kind.JOB")}</small></p>
    <dl className="work-facts">
      {run.step && <div><dt>{t("monitor.step")}</dt><dd>{run.step.sequence}. {run.step.title}{run.steps_total ? ` (${run.steps_passed ?? 0} / ${run.steps_total})` : ""}</dd></div>}
      <div><dt>{t("monitor.elapsed")}</dt><dd>{durationText(run.elapsed_seconds)}</dd></div>
      <div><dt>{t("monitor.last")}</dt><dd>{date(run.last_activity_at ?? undefined)}</dd></div>
      {run.worker_type && <div><dt>{t("monitor.worker")}</dt><dd>{run.worker_type}{run.job_status ? ` · ${codeText(t, "run.status", run.job_status)}` : ""}</dd></div>}
      {run.driven && <div><dt>{t("driver.label")}</dt><dd>{codeText(t, "driver.loop", run.driven.state)}{run.driven.code && <> <ServerText value={run.driven.code} /></>}</dd></div>}
      {run.code && <div><dt>{t("monitor.cause")}</dt><dd>{codeText(t, "cause", run.code)} <code>{run.code}</code></dd></div>}
    </dl>
    <RunActions id={run.id} actions={run.actions} auth={auth} onDone={onDone} onSessionLost={onSessionLost} />
    <div className="product-actions">
      {run.kind === "LOOP" && <button className="control-button" type="button" onClick={() => onOpenRun(run.project_id, run.id)}>{t("map.openRun")}</button>}
      {requestId && !goalId && <button className="control-button" type="button" onClick={() => onOpenRequest(run.project_id, requestId)}>{t("request.open")}</button>}
      {goalId && <button className="control-button" type="button" onClick={() => onOpenGoal(run.project_id, goalId)}>{t("monitor.openGoal")}</button>}</div>
    {run.kind === "LOOP" && run.job_id && <Logs auth={auth} loopId={run.id} />}
  </article>;
}

function Logs({ auth, loopId }: { auth: ControlAuth; loopId: string }): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(false);
  const evidence = useLoad(open ? () => loadEvidence(auth, loopId) : null, [auth, loopId, open]);
  return <details className="product-receipts" onToggle={(event) => setOpen(event.currentTarget.open)}><summary>{t("monitor.logs")}</summary>
    {evidence.loading && <Loading />}
    {Boolean(evidence.error) && <WorkFailed error={evidence.error} onRetry={evidence.reload} />}
    {evidence.data?.artifacts.map((item) => <p key={`${item.artifact_type}-${item.sha256}`}><code>{item.artifact_type}</code> <small>SHA-256 {item.sha256}</small></p>)}
    {[evidence.data?.stdout, evidence.data?.stderr].map((item, index) => item?.content ? <pre key={index} className="product-pre">{item.content}</pre> : null)}</details>;
}

function FactoryCard({ run, auth }: { run: FactoryRun; auth: ControlAuth }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const [open, setOpen] = useState(false);
  const detail = useLoad(open ? () => factoryRun(auth, run.id) : null, [auth, run.id, open]);
  const full = detail.data?.run;
  return <article className="work-item" data-testid="factory-run" data-state={run.status}><h3>{run.goal || run.id}</h3>
    <p><span className="work-chip">{codeText(t, "factory.status", run.status)}</span> <small className="control-muted">{[run.id, run.repository, run.branch].filter(Boolean).join(" · ")}</small></p>
    {run.status !== "UNREADABLE" && <dl className="work-facts"><div><dt>{t("monitor.factory.tasks")}</dt><dd>{run.tasks_done ?? 0} / {run.tasks.length}</dd></div>
      <div><dt>{t("monitor.factory.calls")}</dt><dd>{run.agent_calls ?? 0}</dd></div><div><dt>{t("monitor.last")}</dt><dd>{date(run.last_activity_at)}</dd></div></dl>}
    {run.command && <p className="control-muted">{t("monitor.factory.continue")} <code className="work-command">{run.command}</code></p>}
    {run.status !== "UNREADABLE" && <p><a href={routeHash({ page: "factory", run: run.id })}>{t("factory.openPage")}</a></p>}
    {run.decisions.length > 0 && <p className="work-note">{t("monitor.factory.waits", { count: run.decisions.length })}</p>}
    <details className="product-receipts" onToggle={(event) => setOpen(event.currentTarget.open)}><summary>{t("monitor.factory.more")}</summary>
      {detail.loading && <Loading />}
      {Boolean(detail.error) && <WorkFailed error={detail.error} onRetry={detail.reload} />}
      {full && <><ul className="map-plain">{full.tasks.map((task) => <li key={task.task_id}><code>{task.task_id}</code> {task.objective} · <StatusLabel value={task.status} />{task.problem && <> · <ServerText value={task.problem} /></>}</li>)}</ul>
        <p className="control-muted">{t(full.log === "VERIFIED" ? "monitor.factory.logVerified" : "monitor.factory.logDamaged")}</p>
        <ul className="product-log">{full.events.map((event, index) => <li key={index}><code>{event.event}</code> {event.task_id} {event.detail} <small>{date(event.at)}</small></li>)}</ul>
        {full.evidence.length > 0 && <p className="control-muted">{t("monitor.factory.evidence")} {full.evidence.map((name) => <code key={name}>{name} </code>)}</p>}</>}</details>
  </article>;
}
