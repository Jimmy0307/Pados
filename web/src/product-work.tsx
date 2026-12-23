// SPDX-License-Identifier: AGPL-3.0-only
// 工作需求 → 執行: a request in plain words, a readable Task Plan (a deterministic template when no AI is configured,
// labelled as such), 核准 / 修改 / 拒絕 on the existing WORK_ROUTE approval, the existing TaskLoop created, started and
// stepped through its own routes, Pause / Resume / Cancel, the Evidence (verified job artifacts), 提交候選結果, and the
// decision that only the Remote WebAuthn step-up can make. This page never shows a result as accepted unless the
// backend recorded that decision; the control plane's refusal (RESULT_ACCEPTANCE_REQUIRES_STEP_UP) is guidance here.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { shortId } from "./api";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { isSessionLost } from "./identity";
import { useT } from "./i18n";
import {
  createCapturedRequest, decide, listProjects, projectWorkers, proposePlan, startApprovedPlan, type Approval, type Loop, type WorkRequest,
} from "./product-api";
import {
  CHECK_CAPABILITY, CHECK_COMMAND, SUMMARY_CAPABILITY, buildPlanTemplate, canMakePlan, capabilityOptions, newKey, RequestKeys, rootGoalId, type PlanTemplate,
} from "./product-flow";
import { useLoad } from "./product-load";
import { Blocked, Chip, Completed, Disabled, Failed, Loading, Section } from "./product-ui";
import { RunPanel } from "./run-panel";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
type Draft = { projectId: string; capability: string; title: string; text: string };
type Stage =
  | { kind: "compose"; notice?: "work.revised" }
  | { kind: "plan"; projectId: string; request: WorkRequest; plan: PlanTemplate; approval: Approval; folder: string }
  | { kind: "rejected" }
  | { kind: "run"; loopId: string };

export function WorkPage({ auth, onSessionLost, initialProjectId, resumeLoopId, initialDraft, onOpenProject }: Access & {
  initialProjectId: string | null; resumeLoopId: string | null; onOpenProject: (projectId: string) => void;
  /** A title and text to start from (the Work Map's "new work request from here"); still a normal, governed request. */
  initialDraft?: { title: string; text: string } | null;
}): ReactElement {
  const t = useT();
  const [stage, setStage] = useState<Stage>(resumeLoopId ? { kind: "run", loopId: resumeLoopId } : { kind: "compose" });
  const [draft, setDraft] = useState<Draft>({ projectId: initialProjectId || "", capability: CHECK_CAPABILITY,
    title: (initialDraft?.title || t("work.defaultTitle")).slice(0, 300), text: (initialDraft?.text || t("work.defaultText")).slice(0, 1600) });
  useEffect(() => { if (resumeLoopId) setStage({ kind: "run", loopId: resumeLoopId }); }, [resumeLoopId]);
  useEffect(() => { if (initialProjectId) setDraft((d) => ({ ...d, projectId: initialProjectId })); }, [initialProjectId]);
  if (!hasControlAuth(auth)) return <Disabled reason={t("auth.required")} />;
  const again = () => setStage({ kind: "compose" });
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("work.title")}</h1><p>{t("work.detail")}</p></div>
      {stage.kind !== "compose" && <button className="control-button" type="button" onClick={again}>{t("work.newRequest")}</button>}</div>
    {stage.kind === "compose" && <Compose auth={auth} onSessionLost={onSessionLost} draft={draft} onDraft={setDraft} notice={stage.notice}
      onPlanned={(next) => setStage(next)} />}
    {stage.kind === "plan" && <PlanReview auth={auth} onSessionLost={onSessionLost} stage={stage}
      onRevised={() => setStage({ kind: "compose", notice: "work.revised" })} onRejected={() => setStage({ kind: "rejected" })}
      onStarted={(loop) => setStage({ kind: "run", loopId: loop.id })} />}
    {stage.kind === "rejected" && <Completed message={t("work.rejected")} />}
    {stage.kind === "run" && <RunPanel key={stage.loopId} auth={auth} onSessionLost={onSessionLost} loopId={stage.loopId}
      onCheckAgain={(projectId) => { setDraft((d) => ({ ...d, projectId })); again(); }} onOpenProject={onOpenProject} />}
  </>;
}

function Compose({ auth, onSessionLost, draft, onDraft, notice, onPlanned }: Access & {
  draft: Draft; onDraft: (d: Draft) => void; notice?: "work.revised"; onPlanned: (stage: Stage) => void;
}): ReactElement {
  const t = useT();
  const projects = useLoad(() => listProjects(auth), [auth], onSessionLost);
  const [keys] = useState(() => new RequestKeys("web-work"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const workers = useLoad(draft.projectId ? () => projectWorkers(auth, draft.projectId) : null, [auth, draft.projectId], onSessionLost);
  const options = capabilityOptions(workers.loading ? null : workers.data?.workers);
  const option = options.find((item) => item.id === draft.capability) || options[0];
  const summary = option.id === SUMMARY_CAPABILITY;
  /** The prefilled example belongs to one capability; words the person typed are kept. */
  function choose(capability: string): void {
    const example = (id: string) => id === SUMMARY_CAPABILITY ? { title: t("work.summaryTitle"), text: "" } : { title: t("work.defaultTitle"), text: t("work.defaultText") };
    const before = example(draft.capability), after = example(capability);
    onDraft({ ...draft, capability, title: draft.title === before.title ? after.title : draft.title, text: draft.text === before.text ? after.text : draft.text });
  }
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { work_request: request } = await createCapturedRequest(auth, draft.projectId, draft.title, draft.text, option.id,
        keys.for(draft.projectId, draft.title, draft.text, option.id));
      const goal = rootGoalId(request.body);
      if (!goal) throw new Error("TASK_ENVELOPE_NOT_CAPTURED");
      const plan = buildPlanTemplate({ projectId: draft.projectId, requestId: request.id, rootGoalId: goal, title: draft.title, text: draft.text }, option.id);
      const { approval } = await proposePlan(auth, draft.projectId, plan, newKey("web-plan"));
      const folder = projects.data?.projects.find((p) => p.id === draft.projectId)?.root_path?.split(/[\\/]/).pop() || "";
      keys.done();
      onPlanned({ kind: "plan", projectId: draft.projectId, request, plan, approval, folder });
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
    } finally {
      setBusy(false);
    }
  }
  const list = projects.data?.projects || [];
  return <Section title={t("work.title")} testId="work-compose">
    {notice && <Blocked message={t(notice)} />}
    {projects.loading && <Loading />}
    {Boolean(projects.error) && <Failed error={projects.error} onRetry={projects.reload} />}
    {Boolean(workers.error) && <Failed error={workers.error} onRetry={workers.reload} />}
    {projects.data && list.length === 0 && <Disabled reason={t("work.noProjects")} />}
    <form className="control-form" aria-label={t("work.title")} onSubmit={(event) => void submit(event)}>
      <label>{t("work.project")}<select className="control-input" name="project" required value={draft.projectId} onChange={(e) => onDraft({ ...draft, projectId: e.target.value })}>
        <option value="">{t("work.chooseProject")}</option>{list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <fieldset className="product-capabilities"><legend>{t("work.capability")}</legend>
        {options.map((item) => <label key={item.id} className={item.available ? "" : "product-unavailable"}>
          <input type="radio" name="capability" value={item.id} checked={draft.capability === item.id} disabled={!item.available}
            onChange={() => choose(item.id)} /> {t(item.labelKey)}
          {!item.available && !(item.id === SUMMARY_CAPABILITY && (workers.loading || workers.error)) && <small> — {t(item.id === SUMMARY_CAPABILITY ? draft.projectId ? "work.cap.summarize.unavailable" : "work.cap.summarize.chooseProject" : "work.cap.unavailable")}</small>}</label>)}
        <small className="control-muted">{t(summary ? "work.cap.summarize.help" : "work.cap.check.help")}</small></fieldset>
      <label>{t("work.requestTitle")}<input className="control-input" name="title" required maxLength={300} value={draft.title} onChange={(e) => onDraft({ ...draft, title: e.target.value })} /></label>
      <label>{t(summary ? "work.summaryText" : "work.requestText")}<textarea className="control-input" name="text" required rows={4} maxLength={1600} value={draft.text} onChange={(e) => onDraft({ ...draft, text: e.target.value })} /></label>
      <button className="control-button product-primary" type="submit" disabled={!canMakePlan({ projects: projects.data?.projects, projectId: draft.projectId, available: option.available, busy })}>{busy ? t("state.loading") : t("work.makePlan")}</button>
    </form>
    {Boolean(error) && <Failed error={error} />}
  </Section>;
}

function PlanReview({ auth, onSessionLost, stage, onRevised, onRejected, onStarted }: Access & {
  stage: Extract<Stage, { kind: "plan" }>; onRevised: () => void; onRejected: () => void; onStarted: (loop: Loop) => void;
}): ReactElement {
  const t = useT();
  const [approval, setApproval] = useState(stage.approval);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function act(verb: "approve" | "reject" | "revise"): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      let current = approval;
      if (current.status === "PENDING") {
        current = (await decide(auth, current, verb, "")).approval;
        setApproval(current);
      }
      if (verb === "reject") return onRejected();
      if (verb === "revise") return onRevised();
      onStarted(await startApprovedPlan(auth, { projectId: stage.projectId, requestId: stage.request.id, approvalId: current.id, plan: stage.plan }));
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
    } finally {
      setBusy(false);
    }
  }
  const pending = approval.status === "PENDING";
  const summary = stage.plan.capability === SUMMARY_CAPABILITY;
  return <Section title={t("work.plan")} testId="work-plan">
    <p className="product-badge" data-testid="plan-source">{t(summary ? "work.plan.sourceModel" : "work.plan.source")}</p>
    <p className="control-muted">{t(summary ? "work.plan.sourceModelHelp" : "work.plan.sourceHelp")}</p>
    <dl className="control-details">
      <div><dt>{t("work.plan.actions")}</dt><dd><ol className="product-steps">{stage.plan.steps.map((step) =>
        <li key={String(step.sequence)}>{t(summary ? "work.plan.stepSummary" : "work.plan.step", { n: String(step.sequence), command: CHECK_COMMAND })}
          <small> · {String(step.required_capability)} · {stage.plan.allowedActions.join(", ")}</small></li>)}</ol></dd></div>
      <div><dt>{t("work.plan.risk")}</dt><dd><Chip value={stage.plan.risk} /></dd></div>
      <div><dt>{t("work.plan.scope")}</dt><dd>{summary ? t("work.plan.scopeSummary") : t("work.plan.scopeValue", { folder: stage.folder || "—" })}</dd></div>
      <div><dt>WORK_ROUTE</dt><dd>{t("work.plan.approval", { status: approval.status })} · <small>{shortId(approval.id)}</small></dd></div>
    </dl>
    <div className="product-actions">
      <button className="control-button product-primary" type="button" disabled={busy || !["PENDING", "APPROVED"].includes(approval.status)} onClick={() => void act("approve")}>{t("work.approve")}</button>
      <button className="control-button" type="button" disabled={busy || !pending} onClick={() => void act("revise")}>{t("work.revise")}</button>
      <button className="control-button" type="button" disabled={busy || !pending} onClick={() => void act("reject")}>{t("work.reject")}</button>
    </div>
    {busy && <Loading />}
    {Boolean(error) && <Failed error={error} />}
  </Section>;
}
