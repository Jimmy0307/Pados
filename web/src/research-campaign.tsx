// SPDX-License-Identifier: AGPL-3.0-only
// One research campaign: its question, the dossier the person fills in, the next step and the steps so far.
import { useState, type FormEvent, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { KindFields } from "./kind-form";
import { newKey } from "./product-flow";
import { useLoad } from "./product-load";
import { Completed, Empty, Loading, Section } from "./product-ui";
import { addEvidence, asEvidence, askStep, dossierKind, FIND_KIND, hasQuote, readCampaign, readPassages, sameDossier, saveDossier, STEP_KINDS, tidy, type Campaign, type CampaignStep, type Passage } from "./research-api";
import type { OpenWork } from "./schedule-view";
import { StatusLabel } from "./status-label";
import { goalClient } from "./work-api";
import { documentsOf, emptyInputs, inputsReady, sentInputs, type KindInputs, type WorkKindView } from "./work-kinds";
import { codeText, useAction, WorkFailed, type Access, type Action } from "./work-ui";

type CampaignPageProps = Access & OpenWork & { projectId: string; goalId: string; kinds: readonly WorkKindView[]; onOpenGoal: (projectId: string, goalId: string) => void };

export function CampaignView(props: CampaignPageProps): ReactElement {
  const { auth, onSessionLost, projectId, goalId } = props;
  const found = useLoad(() => readCampaign(auth, projectId, goalId), [auth, projectId, goalId], onSessionLost, { keep: true });
  return <>{found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {found.data && <Opened {...props} campaign={found.data} onCampaign={found.put} onReload={found.reload} />}</>;
}

type OpenedProps = CampaignPageProps & { campaign: Campaign; onCampaign: (campaign: Campaign) => void; onReload: () => void };

function Opened(props: OpenedProps): ReactElement {
  const { auth, onSessionLost, campaign, kinds, onCampaign, onReload, onOpenRequest } = props;
  const action = useAction(onSessionLost);
  const kind = dossierKind(kinds, false);
  const stored = { ...emptyInputs(kind), discussion_origin: "", ...campaign.dossier };
  const [values, setValues] = useState<KindInputs>(stored);
  const saved = sameDossier(kind, values, stored);
  const change = (next: KindInputs): void => setValues((before) => tidy(before, next));
  const save = (event: FormEvent): void => { event.preventDefault(); void action.run(async () => { onCampaign(await saveDossier(auth, campaign, sentInputs(kind, values))); }); };
  const ask = (step: string): void => void action.run(async () => { const run = await askStep(auth, campaign, step, newKey("step")); onOpenRequest(campaign.project_id, run.id); });
  return <>
    <Question {...props} action={action} />
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    <NextStep campaign={campaign} saved={saved} busy={action.busy} onAsk={ask} />
    <Steps {...props} dossier={values} onTake={(passage) => { const row = asEvidence(passage, values); if (row) setValues((now) => addEvidence(now, row)); }} />
    <Dossier auth={auth} campaign={campaign} kind={kind} values={values} saved={saved} busy={action.busy} onValues={change} onSave={save} />
  </>;
}

function Question({ auth, campaign, onReload, onOpenGoal, action }: OpenedProps & { action: Action }): ReactElement {
  const t = useT();
  const confirm = (): void => {
    if (!window.confirm(t("research.confirm.ask", { question: campaign.question }))) return;
    void action.run(async () => { await goalClient(auth, campaign.project_id, campaign.goal_id).confirm(campaign.content_hash); onReload(); });
  };
  return <Section title={campaign.question} testId="research-question">
    <p><StatusLabel value={campaign.status} /> <span data-testid="research-budget">{t("research.budget", { used: campaign.used, budget: campaign.budget })}</span>{campaign.last_day && ` · ${t("research.lastDay.is", { day: campaign.last_day })}`}</p>
    {campaign.criteria.length > 0 && <ul>{campaign.criteria.map((line) => <li key={line}>{line}</li>)}</ul>}
    <p data-testid="research-judged">{t("research.judged", { enough: campaign.enough, counts: Object.entries(campaign.judged).map(([key, count]) => `${key} ${count}`) })}</p>
    {!campaign.confirmed && !campaign.closed && <p className="work-note">{t("research.confirm.note")}</p>}
    <div className="product-actions">{!campaign.confirmed && !campaign.closed && <button className="control-button product-primary" type="button" disabled={action.busy} onClick={confirm}>{t("research.confirm")}</button>}
      <button className="control-button" type="button" onClick={() => onOpenGoal(campaign.project_id, campaign.goal_id)}>{t("research.goal")}</button></div>
  </Section>;
}

function NextStep({ campaign, saved, busy, onAsk }: { campaign: Campaign; saved: boolean; busy: boolean; onAsk: (kind: string) => void }): ReactElement {
  const t = useT();
  return <Section title={t("research.steps")} testId="research-steps"><p className="control-muted">{t("research.steps.detail")}</p>
    {!saved && <p className="work-note">{t("research.unsaved")}</p>}
    <ul className="product-doc-list">{STEP_KINDS.map((kind) => { const refusal = campaign.refusals[kind];
      return <li key={kind}><button className="control-button" type="button" data-step={kind} disabled={busy || !saved || Boolean(refusal)} onClick={() => onAsk(kind)}>{t(`research.step.${kind}`)}</button>
        {refusal && <small className="control-muted">{codeText(t, "error", refusal)}</small>}</li>; })}</ul></Section>;
}

type DossierProps = { auth: ControlAuth; campaign: Campaign; kind: WorkKindView | undefined; values: KindInputs; saved: boolean; busy: boolean; onValues: (values: KindInputs) => void; onSave: (event: FormEvent) => void };

function Dossier({ auth, campaign, kind, values, saved, busy, onValues, onSave }: DossierProps): ReactElement {
  const t = useT();
  const names = documentsOf(values.documents).map((item, at) => `D${at + 1} ${item.title ?? item.document_id}`);
  return <Section title={t("research.dossier")} testId="research-dossier"><p className="control-muted">{t("research.dossier.detail")}</p>
    <form className="control-form work-form" onSubmit={onSave}>
      <fieldset className="research-fields" disabled={campaign.closed}>
        <KindFields auth={auth} projectId={campaign.project_id} kind={kind} values={values} onValues={onValues} />
        {names.length > 0 && <p className="control-muted">{t("research.documents.legend", { names })}</p>}
        <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={busy || saved || !inputsReady(kind, values)}>{t("research.save")}</button></div></fieldset>
    </form>
    {saved && <Completed message={t("research.saved")} />}</Section>;
}

type StepsProps = OpenedProps & { dossier: KindInputs; onTake: (passage: Passage) => void };

function Steps(props: StepsProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const { campaign, onOpenRequest, onOpenRun } = props;
  return <Section title={t("research.history")} testId="research-history">{!campaign.steps.length && <Empty messageKey="research.history.empty" />}
    {campaign.steps.map((step) => { const loop = step.loop_id;
      return <article key={step.request_id} className="work-item" data-testid="research-step" data-state={step.state}><h3>{codeText(t, "research.step", step.kind)}</h3>
        <p><small className="control-muted">{date(step.asked_at)} · {t(`research.state.${step.state}`)}{step.loop_status && ` · ${codeText(t, "run.status", step.loop_status)}`}</small></p>
        {step.loop_status === "WAITING_HUMAN" && <p className="work-note">{t("research.step.waits")}</p>}
        <div className="product-actions"><button className="control-button" type="button" onClick={() => onOpenRequest(campaign.project_id, step.request_id)}>{t("schedule.openRequest")}</button>
          {loop && <button className="control-button" type="button" onClick={() => onOpenRun(campaign.project_id, loop)}>{t("schedule.openRun")}</button>}</div>
        {step.kind === FIND_KIND && loop && <Passages {...props} step={step} loopId={loop} />}</article>; })}</Section>;
}

function Passages({ auth, onSessionLost, campaign, dossier, onTake, step, loopId }: StepsProps & { step: CampaignStep; loopId: string }): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(false);
  const found = useLoad(open ? () => readPassages(auth, loopId) : null, [auth, loopId, open, step.loop_status], onSessionLost);
  const button = (passage: Passage): ReactElement => {
    const row = asEvidence(passage, dossier);
    const taken = row !== null && hasQuote(dossier, row);
    return <button className="control-button" type="button" disabled={!row || taken || campaign.closed} onClick={() => onTake(passage)}>{t(!row ? "research.passages.gone" : taken ? "research.passages.taken" : "research.passages.take")}</button>;
  };
  return <><button className="control-button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{t(open ? "research.passages.hide" : "research.passages.show")}</button>
    {open && <div data-testid="research-passages"><p className="control-muted">{t("research.passages.note")}</p>{found.loading && <Loading />}
      {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
      {!found.loading && !found.error && !found.data?.length && <Empty messageKey={found.data ? "research.passages.none" : "research.passages.waiting"} />}
      <ul className="product-doc-list" aria-label={t("research.passages")}>{(found.data ?? []).map((passage, at) => <li key={at}><span className="today-item"><span>{passage.hypothesis}: {passage.quote}</span>
        <small className="control-muted">{passage.anchor.title} · {t("schedule.version", { version: passage.anchor.version })} · {passage.anchor.place}</small></span>{button(passage)}</li>)}</ul></div>}</>;
}
