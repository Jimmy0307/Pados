// SPDX-License-Identifier: AGPL-3.0-only
// 待我決定 (Decisions): everything that waits for a person, with its evidence and the one place where it is decided. Only a
// work approval is decided here (the existing routes); a result with the person's security key, a factory request with a
// typed confirmation at a terminal, and a proposed project decision is answered on the memory page. This page never offers a shorter way.
import { useState, type ReactElement } from "react";
import { authDescription, hasControlAuth } from "./control-auth";
import { PlanSteps, PlanText } from "./goal-plan";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { PhoneQuote } from "./phone-quote";
import { decide } from "./product-api";
import { useLoad } from "./product-load";
import { WhereItStarts } from "./where-it-starts";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { decisionQueue } from "./work-api";
import { ResultDecision } from "./result-decision";
import type { DecisionItem, LeftOut, PlanStep } from "./work-types";
import { ApprovalText } from "./approval-text";
import { codeText, PageTitle, useAction, WorkFailed, type Access } from "./work-ui";

type DecisionsPageProps = Access & { onOpenGoal: (projectId: string, goalId: string) => void; onReview: (approvalId: string) => void; onRecovery: () => void; onOpenRequest: (projectId: string, requestId: string) => void; onOpenRun: (projectId: string, loopId: string) => void; onOpenMemory: (projectId: string, memoryId: string) => void; onOpenFactory: (runId: string) => void };
type Approved = { title: string; projectId: string; requestId: string };

export function DecisionsPage(props: DecisionsPageProps): ReactElement {
  const { auth, onSessionLost } = props;
  const t = useT();
  const allowed = hasControlAuth(auth);
  const queue = useLoad(allowed ? () => decisionQueue(auth) : null, [auth, allowed], onSessionLost);
  // The approved plan leaves the list, so the way to its start is shown above it.
  const [approved, setApproved] = useState<Approved | null>(null);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const items = queue.data?.items ?? [];
  return <>
    <PageTitle title="decisions.title" detail="decisions.detail" onRefresh={queue.reload} />
    {approved && <section aria-label={approved.title}><p role="status"><strong>{approved.title}</strong></p><WhereItStarts key={approved.requestId} {...props} projectId={approved.projectId} requestId={approved.requestId} /></section>}
    <Section title={t("decisions.count", { count: items.length })} testId="decision-queue">
      {queue.loading && !queue.data && <Loading />}
      {Boolean(queue.error) && <WorkFailed error={queue.error} onRetry={queue.reload} />}
      {queue.data && !items.length && <Empty messageKey="decisions.empty" />}
      {items.map((item) => <DecisionCard key={item.id} item={item} {...props} onDone={queue.reload} onApproved={setApproved} />)}
      {queue.data?.truncated && <p className="control-muted">{t("map.truncated")}</p>}
    </Section>
  </>;
}

const textIn = (item: DecisionItem, key: string): string => { const value = item.evidence[key]; return typeof value === "string" || typeof value === "number" ? String(value) : ""; };
const rowsIn = <T,>(item: DecisionItem, key: string): T[] => { const value = item.evidence[key]; return Array.isArray(value) ? value as T[] : []; };

function DecisionCard({ item, auth, onSessionLost, onOpenGoal, onReview, onRecovery, onOpenRun, onOpenRequest, onOpenMemory, onOpenFactory, onDone, onApproved }: DecisionsPageProps & { item: DecisionItem; onDone: () => void; onApproved: (approved: Approved) => void }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const action = useAction(onSessionLost);
  const { project_id: projectId, goal_id: goalId, approval_id: approvalId, request_id: requestId } = item;
  const settle = (verb: "approve" | "reject"): void => {
    if (!approvalId || !window.confirm(t(`decisions.${verb}.ask`, { title: item.title, auth: authDescription(auth, t) }))) return;
    void action.run(async () => { await decide(auth, { id: approvalId, status: "PENDING", version: item.version ?? 0 }, verb, "");
      // An approved single request is not running yet: go where it is started.
      if (verb === "approve" && projectId && requestId && !goalId && item.kind === "APPROVAL") onOpenRequest(projectId, requestId);
      else { if (verb === "approve" && projectId && requestId) onApproved({ title: item.title, projectId, requestId }); onDone(); } });
  };
  return <article className="work-item" data-testid="decision" data-kind={item.kind} data-where={item.where}>
    <h3>{item.title}</h3><p><span className="work-chip work-chip-blocked">{t(`decisions.kind.${item.kind}`)}</span> <small className="control-muted">{item.project_name} · {date(item.created_at)}</small></p>
    <DecisionEvidence item={item} />
    <p className="control-muted">{t(`decisions.where.${item.where}`)}</p>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onDone(); }} />}
    {item.where === "TERMINAL" && <ul className="map-plain">{(item.commands ?? []).map((command) => <li key={command}><code className="work-command">{command}</code></li>)}</ul>}
    {item.where === "SECURITY_KEY" && <ResultDecision auth={auth} onSessionLost={onSessionLost} onDone={onDone}
      result={{ id: textIn(item, "candidate_id"), digest: textIn(item, "candidate_digest"), title: item.title }} />}
    <div className="product-actions">
      {item.where === "CONTROL_CENTER" && <><button className="control-button product-primary" type="button" disabled={action.busy} onClick={() => settle("approve")}>{t("plan.approve")}</button>
        <button className="control-button" type="button" disabled={action.busy} onClick={() => settle("reject")}>{t("plan.reject")}</button>
        {approvalId && <button className="control-button" type="button" onClick={() => onReview(approvalId)}>{t("decisions.review")}</button>}</>}
      {item.where === "SECURITY_KEY" && projectId && textIn(item, "loop_id") && <button className="control-button" type="button" onClick={() => onOpenRun(projectId, textIn(item, "loop_id"))}>{t("map.openRun")}</button>}
      {item.where === "MEMORY_PAGE" && projectId && item.memory_id && <button className="control-button product-primary" type="button" onClick={() => onOpenMemory(projectId, item.memory_id ?? "")}>{t("decisions.answer")}</button>}
      {item.kind === "FACTORY" && textIn(item, "run_id") && <button className="control-button" type="button" onClick={() => onOpenFactory(textIn(item, "run_id"))}>{t("decisions.factoryRun")}</button>}
      {item.where === "RECOVERY" && <button className="control-button product-primary" type="button" onClick={onRecovery}>{t("decisions.recovery")}</button>}
      {projectId && requestId && item.kind === "DRAFT" && <button className="control-button product-primary" type="button" onClick={() => onOpenRequest(projectId, requestId)}>{t("draft.complete")}</button>}
      {projectId && requestId && !goalId && item.kind === "APPROVAL" && <button className="control-button" type="button" onClick={() => onOpenRequest(projectId, requestId)}>{t("request.open")}</button>}
      {projectId && goalId && <button className="control-button" type="button" onClick={() => onOpenGoal(projectId, goalId)}>{t("monitor.openGoal")}</button>}
    </div>
  </article>;
}

function DecisionEvidence({ item }: { item: DecisionItem }): ReactElement | null {
  const t = useT();
  if (item.kind === "PLAN") return <><PlanSteps steps={rowsIn<PlanStep>(item, "steps")} leftOut={rowsIn<LeftOut>(item, "left_out")} /><ApprovalText text={textIn(item, "summary")} /><PlanText text={textIn(item, "request_text")} /></>;
  if (item.kind === "APPROVAL") return <><ScheduleNote item={item} /><ApprovalText text={textIn(item, "summary")} /><Request text={textIn(item, "request_text")} /></>;
  if (item.kind === "DRAFT") return <><PhoneQuote actor={textIn(item, "written_by")} words={textIn(item, "request_text")} /><DraftTerms item={item} /></>;
  const facts = ["proposal", "verification_status", "status", "code", "reason", "goal", "task_id", "kind", "problem", "branch", "candidate_id", "loop_id", "detail"]
    .map((key) => [key, textIn(item, key)] as const).filter(([, value]) => value);
  return <>{item.kind === "FACTORY" && textIn(item, "started_from") === "ISSUE" && <p className="work-note" data-testid="decision-origin">{t("factory.run.fromIssue")}</p>}
    <dl className="work-facts">{facts.map(([key, value]) => <div key={key}><dt>{codeText(t, "fact", key)}</dt><dd>{key === "code" ? codeText(t, "cause", value) : value}</dd></div>)}</dl></>;
}

function DraftTerms({ item }: { item: DecisionItem }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const deadline = textIn(item, "deadline");
  return <p className="control-muted">{t("draft.priority")}: {codeText(t, "remote.tasks.priority", textIn(item, "priority"))}{deadline && ` · ${t("draft.deadline")}: ${date(deadline)}`}</p>;
}

type AskedBy = { title: string; closes_at: string };

/** Who asked, when it was not the person: a schedule, and until when it waits. */
function ScheduleNote({ item }: { item: DecisionItem }): ReactElement | null {
  const t = useT();
  const date = useFormatDate();
  const schedule = item.evidence.schedule as AskedBy | null | undefined;
  return schedule ? <p className="work-note" data-testid="decision-schedule">{t("schedule.decision", { title: schedule.title, at: date(schedule.closes_at) })}</p> : null;
}

function Request({ text }: { text: string }): ReactElement | null {
  const t = useT();
  return text ? <details className="product-receipts"><summary>{t("decisions.request")}</summary><pre className="product-pre">{text}</pre></details> : null;
}
