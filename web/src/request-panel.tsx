// SPDX-License-Identifier: AGPL-3.0-only
// One work request, read from the server by its id: what would run, its approval, and what can be done next. Nothing of
// it lives only in this page, so the same request can be opened from the project, decisions, recovery or another device.
import { useEffect, useState, type ReactElement } from "react";
import { shortId } from "./api";
import type { ControlAuth } from "./control-auth";
import { isSessionLost } from "./identity";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { PhoneQuote } from "./phone-quote";
import { decide } from "./product-api";
import { useLoad } from "./product-load";
import { Blocked, Chip, Completed, Loading, Section } from "./product-ui";
import { askAgain, dismissDraft, requestRun, startRequest } from "./work-kinds";
import type { RemoteDraft, RequestRun } from "./work-types";
import { codeText, WorkFailed } from "./work-ui";

type RequestPanelProps = {
  auth: ControlAuth; onSessionLost?: (error: unknown) => void; requestId: string;
  onOpenGoal?: (projectId: string, goalId: string) => void; onStarted: (loopId: string) => void; onRevised: (run: RequestRun) => void; onAgain: (run: RequestRun) => void;
  onComplete: (run: RequestRun) => void; onOpen: (requestId: string) => void;
};

export function RequestPanel({ auth, onSessionLost, requestId, onOpenGoal, onStarted, onRevised, onAgain, onComplete, onOpen }: RequestPanelProps): ReactElement {
  const t = useT();
  const found = useLoad(() => requestRun(auth, requestId), [auth, requestId], onSessionLost);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = found.data?.run;
  // A run exists: show it. This also catches a start whose answer was lost, or that another page made.
  // A run that was made but never started (its page was closed in between) is started here.
  const ready = run?.state === "APPROVED" || run?.loop_status === "READY";
  useEffect(() => { if (run?.loop_id && !ready) onStarted(run.loop_id); }, [run?.loop_id, ready]);  // eslint-disable-line react-hooks/exhaustive-deps
  async function act(work: () => Promise<void>): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure); else found.reload();
    } finally {
      setBusy(false);
    }
  }
  const settle = (current: RequestRun, verb: "approve" | "reject" | "revise"): Promise<void> => act(async () => {
    const { approval } = current;
    if (approval?.status === "PENDING") await decide(auth, approval, verb, "");
    if (verb === "revise") return onRevised(current);
    if (verb === "approve") found.put(await startRequest(auth, current.id)); else found.reload();
  });
  if (!run) return found.error ? <WorkFailed error={found.error} onRetry={found.reload} /> : <Loading />;
  return <Section title={run.title} testId="work-plan">
    <RequestFacts run={run} />
    {run.state === "REFUSED" && <Completed message={t("work.rejected")} />}
    {ready && <Blocked message={t("request.approved")} />}
    {run.state === "APPROVAL_EXPIRED" && <Blocked message={t("request.expired")} />}
    {run.state === "NOT_RUNNABLE" && run.goal_id && <Blocked message={t("request.ofGoal")} />}
    {run.state === "NOT_RUNNABLE" && !run.goal_id && <Blocked message={t("request.notRunnable")} next={t("request.notRunnable.next")} />}
    {run.remote && <DraftFacts run={run} remote={run.remote} />}
    <div className="product-actions">
      {run.goal_id && onOpenGoal && <button className="control-button product-primary" type="button" onClick={() => onOpenGoal(run.project_id, run.goal_id ?? "")}>{t("request.openGoal")}</button>}
      {run.state === "DRAFT" && !run.remote?.continued_by && <><button className="control-button product-primary" type="button" disabled={busy} onClick={() => onComplete(run)}>{t("draft.complete")}</button>
        <button className="control-button" type="button" disabled={busy} onClick={() => { if (window.confirm(t("draft.dismiss.ask"))) void act(async () => found.put(await dismissDraft(auth, run.id))); }}>{t("draft.dismiss")}</button></>}
      {run.remote?.continued_by && <button className="control-button product-primary" type="button" onClick={() => onOpen(run.remote?.continued_by ?? run.id)}>{t("draft.openContinued")}</button>}
      {run.draft_id && <button className="control-button" type="button" onClick={() => onOpen(run.draft_id ?? run.id)}>{t("draft.openSent")}</button>}
      {run.state === "WAITING_APPROVAL" && <><button className="control-button product-primary" type="button" disabled={busy} onClick={() => void settle(run, "approve")}>{t("work.approve")}</button>
        <button className="control-button" type="button" disabled={busy} onClick={() => void settle(run, "revise")}>{t("work.revise")}</button>
        <button className="control-button" type="button" disabled={busy} onClick={() => void settle(run, "reject")}>{t("work.reject")}</button></>}
      {ready && <button className="control-button product-primary" type="button" disabled={busy} onClick={() => void act(async () => found.put(await startRequest(auth, run.id)))}>{t("plan.start")}</button>}
      {["APPROVAL_EXPIRED", "REFUSED", "NO_APPROVAL"].includes(run.state) && <button className="control-button product-primary" type="button" disabled={busy} onClick={() => void act(async () => found.put(await askAgain(auth, run.id)))}>{t("request.askAgain")}</button>}
      {run.step && run.state !== "WAITING_APPROVAL" && <button className="control-button" type="button" onClick={() => onAgain(run)}>{t("request.copy")}</button>}
    </div>
    {busy && <Loading />}
    {Boolean(error) && <WorkFailed error={error} />}
  </Section>;
}

/** A task sent from the phone: what was sent with the words, and what happens to it here. */
function DraftFacts({ run, remote }: { run: RequestRun; remote: RemoteDraft }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const state = remote.continued_by ? "draft.continued" : run.state === "DISMISSED" ? "draft.dismissed" : "draft.waiting";
  return <div data-testid="remote-draft"><Blocked message={t(state)} next={run.state === "DRAFT" && !remote.continued_by ? t("draft.waiting.next") : undefined} />
    <dl className="control-details">
      <div><dt>{t("draft.priority")}</dt><dd>{codeText(t, "remote.tasks.priority", remote.priority)}</dd></div>
      {remote.deadline && <div><dt>{t("draft.deadline")}</dt><dd>{date(remote.deadline)}</dd></div>}
      {remote.attachments > 0 && <div><dt>{t("draft.attachments")}</dt><dd>{t("draft.attachments.help", { count: remote.attachments })}</dd></div>}
    </dl></div>;
}

function RequestFacts({ run }: { run: RequestRun }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const { step, approval } = run;
  return <>
    {step && <><p className="product-badge" data-testid="plan-source">{t(step.draft ? "work.plan.sourceModel" : "work.plan.source")}</p>
      <p className="control-muted">{t(step.draft ? "work.plan.sourceModelHelp" : "work.plan.sourceHelp")}</p></>}
    {approval && <pre className="product-pre" data-testid="plan-approval">{approval.proposal_summary}</pre>}
    {step && Object.keys(step.inputs).length > 0 && <details className="product-receipts"><summary>{t("request.inputs")}</summary><pre className="product-pre" data-testid="request-inputs">{JSON.stringify(step.inputs, null, 2)}</pre></details>}
    {run.remote && run.text && <PhoneQuote actor={run.remote.written_by} words={run.text} />}
    <dl className="control-details">
      {!run.remote && run.text && <div><dt>{t("decisions.request")}</dt><dd className="product-draft">{run.text}</dd></div>}
      {step && <div><dt>{t("work.plan.actions")}</dt><dd>{codeText(t, "task.kind", step.work_kind)}{step.command_id && <> · <code>{step.command_id}</code></>}</dd></div>}
      {step && <div><dt>{t("work.plan.risk")}</dt><dd><Chip value="LOW" /> {t("request.readOnly")}</dd></div>}
      {approval && <div><dt>{t("work.plan.approvalTitle")}</dt><dd>{t("work.plan.approval", { status: codeText(t, "request.state", run.state) })} · <small>{shortId(approval.id)}{approval.expires_at && ` · ${t("plan.expires", { at: date(approval.expires_at) })}`}</small></dd></div>}
    </dl></>;
}
