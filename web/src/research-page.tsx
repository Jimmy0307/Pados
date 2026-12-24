// SPDX-License-Identifier: AGPL-3.0-only
// 研究 (Research): the campaigns of a project, a new one, and the one that is open. The page says what it does not do.
import { useContext, useRef, useState, type FormEvent, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { LocaleContext, useT } from "./i18n";
import { KindFields } from "./kind-form";
import { DayField } from "./planning-fields";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { createCampaign, dossierKind, listCampaigns, tidy, type CampaignSummary } from "./research-api";
import { CampaignView } from "./research-campaign";
import { requestKey } from "./request-key";
import type { OpenWork } from "./schedule-view";
import { StatusLabel } from "./status-label";
import { emptyInputs, inputsReady, listKinds, sentInputs, type KindInputs, type WorkKindView } from "./work-kinds";
import { Field, PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

type ResearchPageProps = Access & OpenWork & { selected: string | null; goalId: string | null; onSelect: (projectId: string, goalId?: string) => void; onOpenGoal: (projectId: string, goalId: string) => void };

export function ResearchPage(props: ResearchPageProps): ReactElement {
  const { auth, onSessionLost, selected, goalId, onSelect } = props;
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  const list = projects.data?.projects ?? [];
  const projectId = list.some((row) => row.id === selected) ? selected : list[0]?.id ?? null;
  const kinds = useLoad(projectId ? () => listKinds(auth, projectId) : null, [auth, projectId], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const failure = projects.error ?? kinds.error;
  return <>
    <PageTitle title="research.title" detail="research.detail" onRefresh={projects.reload} />
    <p className="work-note" data-testid="research-limits">{t("research.limits")}</p>
    {(projects.loading || kinds.loading) && !kinds.data && <Loading />}
    {Boolean(failure) && <WorkFailed error={failure} onRetry={() => { projects.reload(); kinds.reload(); }} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && <ProjectSelect projects={list} value={projectId} onChange={(next) => onSelect(next)} />}
    {projectId && kinds.data && (goalId ? <><p><button className="control-button" type="button" onClick={() => onSelect(projectId)}>{t("research.back")}</button></p>
      <CampaignView key={goalId} {...props} projectId={projectId} goalId={goalId} kinds={kinds.data.kinds} /></>
      : <Campaigns key={projectId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} kinds={kinds.data.kinds} onOpen={(goal) => onSelect(projectId, goal)} />)}
  </>;
}

type CampaignsProps = Access & { projectId: string; kinds: readonly WorkKindView[]; onOpen: (goalId: string) => void };

function Campaigns(props: CampaignsProps): ReactElement {
  const { auth, onSessionLost, projectId, onOpen } = props;
  const t = useT();
  const found = useLoad(() => listCampaigns(auth, projectId), [auth, projectId], onSessionLost);
  return <><Section title={t("research.list", { count: found.data?.length ?? 0 })} testId="research-list">
    {found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {found.data && !found.data.length && <Empty messageKey="research.empty" />}
    {found.data?.map((item) => <Row key={item.goal_id} item={item} onOpen={onOpen} />)}</Section>
    <NewCampaign {...props} /></>;
}

function Row({ item, onOpen }: { item: CampaignSummary; onOpen: (goalId: string) => void }): ReactElement {
  const t = useT();
  return <article className="work-item" data-testid="research-campaign"><h3><button className="link-button work-open" type="button" onClick={() => onOpen(item.goal_id)}>{item.question}</button></h3>
    <p><StatusLabel value={item.status} /> <small className="control-muted">{t("research.counts", { hypotheses: item.hypotheses, documents: item.documents, evidence: item.evidence })} · {t("research.budget", { used: item.used, budget: item.budget })}{item.last_day && ` · ${t("research.lastDay.is", { day: item.last_day })}`}</small></p></article>;
}

function NewCampaign({ auth, onSessionLost, projectId, kinds, onOpen }: CampaignsProps): ReactElement | null {
  const t = useT();
  const english = useContext(LocaleContext) === "en";
  const action = useAction(onSessionLost);
  const kind = dossierKind(kinds, true);
  const [question, setQuestion] = useState("");
  const [criteria, setCriteria] = useState("");
  const [lastDay, setLastDay] = useState("");
  const [values, setValues] = useState<KindInputs>(() => ({ ...emptyInputs(kind), enough_quotes: "2", budget_steps: "10", language: english ? "en" : "zh" }));
  const key = useRef(requestKey("research")).current;
  if (!kind) return null;
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    const body = { ...sentInputs(kind, values), question: question.trim() };
    const lines = criteria.split("\n").map((line) => line.trim()).filter(Boolean);
    void action.run(async () => { const made = await createCampaign(auth, projectId, body, lines, lastDay, key.of([body, lines, lastDay]).slice(0, 60)); key.settle(); onOpen(made.goal_id); });
  };
  return <Section title={t("research.new")} testId="research-new"><form className="control-form work-form" onSubmit={submit}>
    <Field label={t("research.question")} name="research-question" value={question} maxLength={500} onChange={setQuestion} />
    <Field label={t("research.criteria")} name="research-criteria" rows={3} value={criteria} hint={t("research.criteria.hint")} onChange={setCriteria} />
    <DayField label={t("research.lastDay")} name="research-last-day" value={lastDay} onChange={setLastDay} />
    <KindFields auth={auth} projectId={projectId} kind={kind} values={values} onValues={(next) => setValues((before) => tidy(before, next))} />
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={action.busy || !question.trim() || !inputsReady(kind, values)}>{t("research.create")}</button></div>
    {Boolean(action.error) && <WorkFailed error={action.error} />}</form></Section>;
}
