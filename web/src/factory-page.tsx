// SPDX-License-Identifier: AGPL-3.0-only
// 開發工廠 (Development factory): plan drafts and runs. One draft and one run have their own view, reached by the address.
import { useState, type FormEvent, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { issueCommand, listDrafts, writeDraft, type FactoryDraft } from "./factory-api";
import { Command } from "./command-text";
import { DraftView } from "./factory-draft-view";
import { RunView } from "./factory-run-view";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { factoryRuns } from "./work-api";
import type { FactoryRun } from "./work-types";
import { codeText, PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

export type FactoryTarget = { run?: string; draft?: string };
type FactoryPageProps = Access & { target: FactoryTarget; onTarget: (target: FactoryTarget) => void };

export function FactoryPage({ auth, onSessionLost, target, onTarget }: FactoryPageProps): ReactElement {
  const t = useT();
  const shared = { auth, onSessionLost, onTarget };
  if (!hasControlAuth(auth)) return <><PageTitle title="factory.title" detail="factory.detail" /><Disabled reason={t("auth.required")} /></>;
  return <><PageTitle title="factory.title" detail="factory.detail" />
    {(target.run || target.draft) && <button className="control-button product-back" type="button" onClick={() => onTarget({})}>{t("factory.back")}</button>}
    {target.run ? <RunView key={target.run} runId={target.run} {...shared} />
      : target.draft ? <DraftView key={target.draft} draftId={target.draft} {...shared} /> : <Overview {...shared} />}</>;
}

type ViewProps = Access & { onTarget: (target: FactoryTarget) => void };

function Overview({ auth, onSessionLost, onTarget }: ViewProps): ReactElement {
  const t = useT();
  const drafts = useLoad(() => listDrafts(auth), [auth], onSessionLost);
  const runs = useLoad(() => factoryRuns(auth), [auth], onSessionLost);
  return <>
    <NewPlan auth={auth} onSessionLost={onSessionLost} onTarget={onTarget} />
    <Section title={t("factory.drafts")} testId="factory-drafts">
      {drafts.loading && !drafts.data && <Loading />}
      {Boolean(drafts.error) && <WorkFailed error={drafts.error} onRetry={drafts.reload} />}
      {drafts.data && !drafts.data.drafts.length && <Empty messageKey="factory.drafts.none" />}
      {drafts.data?.drafts.map((draft) => <DraftRow key={draft.id} draft={draft} onOpen={() => onTarget({ draft: draft.id })} />)}
    </Section>
    <Section title={t("factory.runs")} testId="factory-runs">
      {runs.data?.supervisor && <p className={runs.data.supervisor === "WORKING" ? "control-muted" : "work-note"} data-testid="factory-supervisor">{codeText(t, "factory.supervisor", runs.data.supervisor)}</p>}
      {runs.loading && !runs.data && <Loading />}
      {Boolean(runs.error) && <WorkFailed error={runs.error} onRetry={runs.reload} />}
      {runs.data && !runs.data.runs.length && <Empty messageKey="factory.runs.none" />}
      {runs.data?.runs.map((run) => <RunRow key={run.id} run={run} onOpen={() => onTarget({ run: run.id })} />)}
      {runs.data?.truncated && <p className="control-muted">{t("map.truncated")}</p>}
    </Section>
  </>;
}

function NewPlan({ auth, onSessionLost, onTarget }: ViewProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const projects = useLoad(() => listProjects(auth), [auth], onSessionLost);
  const [project, setProject] = useState<string | null>(null);
  const [goal, setGoal] = useState("");
  const list = projects.data?.projects ?? [];
  const chosen = project ?? list[0]?.id ?? null;
  const write = (useModel: boolean): void => { if (chosen) void action.run(async () => { const { draft } = await writeDraft(auth, chosen, goal, useModel); onTarget({ draft: draft.id }); }); };
  const submit = (event: FormEvent): void => { event.preventDefault(); write(true); };
  const off = action.busy || !chosen || !goal.trim();
  return <Section title={t("factory.new")} testId="factory-new"><form className="control-form work-form" onSubmit={submit}>
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <WorkFailed error={projects.error} onRetry={projects.reload} />}
    {projects.data && !list.length ? <Empty messageKey="work.noProjects" /> : <ProjectSelect projects={list} value={chosen} onChange={setProject} />}
    <label className="work-field">{t("factory.new.goal")}<textarea className="control-input" name="factory-goal" rows={4} maxLength={8000} value={goal} onChange={(event) => setGoal(event.target.value)} />
      <small className="control-muted">{t("factory.new.goalHint")}</small></label>
    <small className="control-muted">{t("factory.cloud")}</small>
    {action.busy && <Loading label={t("factory.new.wait")} />}
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={off}>{t("factory.new.model")}</button>
      <button className="control-button" type="button" disabled={off} onClick={() => write(false)}>{t("factory.new.blank")}</button></div>
    {chosen && <div data-testid="factory-issue"><p className="control-muted">{t("factory.new.issue")}</p><Command text={issueCommand(chosen)} /></div>}</form></Section>;
}

function DraftRow({ draft, onOpen }: { draft: FactoryDraft; onOpen: () => void }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const name = draft.plan?.goal ?? draft.id;
  return <article className="work-item" data-testid="factory-draft" data-state={draft.status}><h3>{name.split("\n")[0].slice(0, 200)}</h3>
    <p><span className="work-chip">{codeText(t, "factory.draft.status", draft.status)}</span> <small className="control-muted">{[draft.plan?.repository, draft.changed_at && date(draft.changed_at)].filter(Boolean).join(" · ")}</small></p>
    {draft.status !== "UNREADABLE" && <div className="product-actions"><button className="control-button" type="button" aria-label={`${t("factory.open")}: ${name.slice(0, 80)}`} onClick={onOpen}>{t("factory.open")}</button></div>}</article>;
}

function RunRow({ run, onOpen }: { run: FactoryRun; onOpen: () => void }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <article className="work-item" data-testid="factory-run-row" data-state={run.status}><h3>{(run.goal || run.id).split("\n")[0]}</h3>
    <p><span className="work-chip">{codeText(t, "factory.status", run.status)}</span> <small className="control-muted">{[run.id, run.repository, run.last_activity_at && date(run.last_activity_at)].filter(Boolean).join(" · ")}</small></p>
    {run.decisions.length > 0 && <p className="work-note">{t("monitor.factory.waits", { count: run.decisions.length })}</p>}
    {run.status !== "UNREADABLE" && <div className="product-actions"><button className="control-button" type="button" aria-label={`${t("factory.open")}: ${run.id}`} onClick={onOpen}>{t("factory.open")}</button></div>}</article>;
}
