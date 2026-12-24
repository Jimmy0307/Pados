// SPDX-License-Identifier: AGPL-3.0-only
// From the goal's tasks to a governed run: what a plan would contain, submit, approve, start, and the plans made so far.
// A submitted plan is a frozen copy: editing tasks afterwards never changes it, it only makes a new revision possible.
import { useContext, useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { authDescription } from "./control-auth";
import { LocaleContext, useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { decide } from "./product-api";
import { RequestKeys } from "./product-flow";
import { Chip, Section } from "./product-ui";
import { statusText } from "./status-label";
import type { GoalClient } from "./work-api";
import { labelText } from "./work-kinds";
import type { GoalPage, GoalPlan, LeftOut, PlanStep, Task } from "./work-types";
import { ApprovalText } from "./approval-text";
import { codeText, refusalText, useAction, WorkFailed } from "./work-ui";

type StepListProps = { steps: readonly PlanStep[]; leftOut: readonly LeftOut[]; tasks?: readonly Task[] };

export function PlanSteps({ steps, leftOut, tasks = [] }: StepListProps): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const titleOf = (id: string): string => tasks.find((task) => task.id === id)?.title ?? leftOut.find((item) => item.task_id === id)?.title ?? id;
  return <>
    <ol className="product-steps" data-testid="plan-steps">{steps.map((step) => <li key={step.sequence} value={step.sequence}>{step.title} <small className="control-muted">{step.kind_label ? labelText(step.kind_label, locale) : codeText(t, "task.kind", step.work_kind)}</small>
      {step.status && <> <Chip value={step.status} /></>}</li>)}</ol>
    {leftOut.length > 0 && <div data-testid="plan-left-out"><p className="control-muted">{t("plan.leftOut")}</p><ul className="map-plain">{leftOut.map((item) => <li key={item.task_id}>{item.title} · {codeText(t, "plan.reason", item.reason)}
      {item.waiting_for.length > 0 && <> ({t("list.names", { names: item.waiting_for.map(titleOf) })})</>}</li>)}</ul></div>}
  </>;
}

/** Every word of the plan. The list above shows titles only, and what is approved is all of it. */
export function PlanText({ text }: { text?: string | null }): ReactElement | null {
  const t = useT();
  return text ? <details className="product-receipts" data-testid="plan-text"><summary>{t("plan.fullText")}</summary><pre className="product-pre">{text}</pre></details> : null;
}

type GoalPlanPanelProps = { page: GoalPage; client: GoalClient; auth: ControlAuth; onPage: (page: GoalPage) => void; onReload: () => void; onOpenRun: (loopId: string) => void; onSessionLost?: (error: unknown) => void };

export function GoalPlanPanel({ page, client, auth, onPage, onReload, onOpenRun, onSessionLost }: GoalPlanPanelProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [keys] = useState(() => new RequestKeys("web-goal-plan"));
  const { preview, plans, goal } = page;
  const [latest, ...older] = plans;
  const openPlan = latest && ["WAITING_APPROVAL", "APPROVED", "APPROVAL_EXPIRED"].includes(latest.state) ? latest : null;
  const send = (work: () => Promise<GoalPage>): Promise<boolean> => action.run(async () => { onPage(await work()); });
  const submit = async (): Promise<void> => {
    if (openPlan && !window.confirm(t("plan.replace.ask", { version: openPlan.version }))) return;
    if (await send(() => client.submitPlan(preview.digest, keys.for(preview.digest)))) keys.done();
  };
  // The last run ended without finishing: the next plan is made from what is left, on the same path as any other plan.
  const broken = latest?.state === "FINISHED" && latest.loop_status !== "COMPLETED" ? latest : null;
  const offer = !goal.closed && (!openPlan || preview.differs_from_plan === true || openPlan.state === "APPROVAL_EXPIRED");
  return <Section title={t("plan.title")} testId="goal-plan">
    <p className="control-muted">{t("plan.detail")}</p>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    {latest && <PlanCard plan={latest} auth={auth} busy={action.busy} onOpenRun={onOpenRun}
      onDecide={(verb) => send(async () => { await decide(auth, latest.approval, verb, ""); return client.read(); })}
      onStart={() => send(() => client.startPlan(latest.id))} onWithdraw={() => send(() => client.withdrawPlan(latest.id))} />}
    {openPlan && preview.differs_from_plan && <p className="work-note" data-testid="plan-differs">{t("plan.differs", { version: openPlan.version })}</p>}
    {offer && <div data-testid="plan-preview"><h3>{t(broken ? "replan.title" : latest ? "plan.next" : "plan.preview")}</h3>
      {broken && <WhatIsLeft plan={broken} tasks={page.tasks} left={preview.steps.length} />}
      <PlanSteps steps={preview.steps} leftOut={preview.left_out} tasks={page.tasks} />
      {preview.steps.length > 0 && <PlanText text={preview.text} />}
      {preview.refusal && <p className="work-note" data-testid="plan-refusal">{refusalText(t, preview.refusal)}</p>}
      <div className="product-actions"><button className="control-button product-primary" type="button" disabled={action.busy || !preview.can_submit} onClick={() => void submit()}>{t(openPlan ? "plan.submitRevision" : broken ? "replan.submit" : "plan.submit")}</button></div></div>}
    {older.length > 0 && <details className="product-audit"><summary>{t("plan.older", { count: older.length })}</summary>{older.map((plan) => <div key={plan.id} className="work-version">
      <strong>{t("plan.version", { version: plan.version })}</strong> · {codeText(t, "plan.state", plan.state)}{plan.loop_id && <> · <button className="link-button" type="button" onClick={() => onOpenRun(plan.loop_id ?? "")}>{t("map.openRun")}</button></>}
      <PlanSteps steps={plan.steps} leftOut={plan.left_out} tasks={page.tasks} /></div>)}</details>}
  </Section>;
}

function WhatIsLeft({ plan, tasks, left }: { plan: GoalPlan; tasks: readonly Task[]; left: number }): ReactElement {
  const t = useT();
  const inState = (state: string): number => tasks.filter((task) => task.state === state).length;
  return <div data-testid="replan"><p>{t("replan.detail", { version: plan.version, status: statusText(t, plan.loop_status) })}</p>
    <p>{t("replan.counts", { done: inState("DONE"), failed: inState("FAILED"), left })}</p></div>;
}

type PlanCardProps = { plan: GoalPlan; auth: ControlAuth; busy: boolean; onDecide: (verb: "approve" | "reject") => Promise<boolean>; onStart: () => Promise<boolean>; onWithdraw: () => Promise<boolean>; onOpenRun: (loopId: string) => void };

function PlanCard({ plan, auth, busy, onDecide, onStart, onWithdraw, onOpenRun }: PlanCardProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const ask = (verb: "approve" | "reject"): void => {
    if (window.confirm(t(`plan.${verb}.ask`, { version: plan.version, count: plan.steps.length, auth: authDescription(auth, t) }))) void onDecide(verb);
  };
  return <div className="work-plan" data-testid="plan-current" data-state={plan.state}>
    <p><strong>{t("plan.version", { version: plan.version })}</strong> · <span>{codeText(t, "plan.state", plan.state)}</span> <small className="control-muted">{t("plan.fromGoal", { version: plan.goal_version })}</small></p>
    <PlanSteps steps={plan.steps} leftOut={plan.left_out} />
    <PlanText text={plan.text} />
    {["WAITING_APPROVAL", "APPROVED"].includes(plan.state) && <ApprovalText text={plan.approval.proposal_summary} />}
    {plan.state === "APPROVED" && plan.approval.expires_at && <p className="control-muted">{t("plan.expires", { at: date(plan.approval.expires_at) })}</p>}
    {plan.result && <p>{t("task.result", { result: plan.result })}</p>}
    <div className="product-actions">
      {plan.state === "WAITING_APPROVAL" && <><button className="control-button product-primary" type="button" disabled={busy} onClick={() => ask("approve")}>{t("plan.approve")}</button>
        <button className="control-button" type="button" disabled={busy} onClick={() => ask("reject")}>{t("plan.reject")}</button></>}
      {plan.state === "APPROVED" && <button className="control-button product-primary" type="button" disabled={busy} onClick={() => void onStart()}>{t("plan.start")}</button>}
      {["WAITING_APPROVAL", "APPROVED", "APPROVAL_EXPIRED"].includes(plan.state) && <button className="control-button" type="button" disabled={busy} onClick={() => void onWithdraw()}>{t("plan.withdraw")}</button>}
      {plan.loop_id && <button className={`control-button${plan.state === "RUNNING" ? " product-primary" : ""}`} type="button" onClick={() => onOpenRun(plan.loop_id ?? "")}>{t("map.openRun")}</button>}
    </div>
  </div>;
}
