// SPDX-License-Identifier: AGPL-3.0-only
// One run (TaskLoop): its state, its evidence, and 提交候選結果 with the decision that only a WebAuthn step-up can
// make. The server steps a started run by itself (pados.step_driver), so this page only looks; it steps the run only when
// the server says that it does not. A result is shown as accepted only when the backend recorded that decision.
import { useCallback, useEffect, useRef, useState, type ReactElement } from "react";
import { shortId } from "./api";
import { ArtifactButton } from "./artifact-button";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { HttpError } from "./http";
import { isSessionLost } from "./identity";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import {
  controlLoop, getLoop, loadEvidence, loopEvents, projectWork, stepLoop, submitCandidate,
  type Candidate, type Evidence, type Loop, type LoopDriver,
} from "./product-api";
import { candidateState, isDraftRun, isKindRun, isModelAnswer, isStopped, loopPhase, parseDraft, parseProbeReport } from "./product-flow";
import { useLoad } from "./product-load";
import { RunMemories } from "./run-memories";
import { RunOutputs } from "./run-outputs";
import { Blocked, Chip, Completed, Disabled, Failed, Loading, MarkdownPreview, Section } from "./product-ui";
import { ResultDecision } from "./result-decision";
import { EventName, ServerText, statusText } from "./status-label";
import { codeText } from "./work-ui";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };

const STEP_DELAY_MS = 400;
const LOOK_DELAY_MS = 1500;
const MAX_STEPS_PER_VIEW = 12;

export function RunPanel({ auth, onSessionLost, loopId, onCheckAgain, onOpenProject }: Access & {
  loopId: string; onCheckAgain: (projectId: string, requestId: string | null) => void; onOpenProject: (projectId: string) => void;
}): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const [loop, setLoop] = useState<(Loop & { project_id?: string }) | null>(null);
  const [events, setEvents] = useState<Array<{ event_type: string; event_time?: string }>>([]);
  const [driver, setDriver] = useState<LoopDriver | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [moved, setMoved] = useState(false);
  const steps = useRef(0);
  const refresh = useCallback(async () => {
    const [current, log] = await Promise.all([getLoop(auth, loopId), loopEvents(auth, loopId)]);
    setDriver(current.driver ?? null);
    setLoop(current.loop);
    setEvents(log.events);
    return current.loop;
  }, [auth, loopId]);
  useEffect(() => { refresh().catch((failure) => { setError(failure); if (isSessionLost(failure)) onSessionLost?.(failure); }); }, [refresh, onSessionLost]);
  // The server steps the run: look again now and then until it stops. A failed look is shown, and the person retries.
  const running = loop !== null && loopPhase(loop.status) === "running";
  useEffect(() => {
    if (!running || !driver?.drives || error) return undefined;
    const timer = setInterval(() => { refresh().catch((failure) => { setError(failure); if (isSessionLost(failure)) onSessionLost?.(failure); }); }, LOOK_DELAY_MS);
    return () => clearInterval(timer);
  }, [running, driver?.drives, error, refresh, onSessionLost]);
  // Only when the server does not step it (switched off, or an older server): one step at a time while the page is open.
  useEffect(() => {
    if (!loop || !running || driver?.drives || busy || error || steps.current >= Math.max(MAX_STEPS_PER_VIEW, loop.max_iterations ?? 0)) return;
    const timer = setTimeout(() => {
      steps.current += 1;
      setBusy(true);
      stepLoop(auth, loopId).then(() => refresh()).catch((failure) => setError(failure)).finally(() => setBusy(false));
    }, STEP_DELAY_MS);
    return () => clearTimeout(timer);
  }, [auth, loopId, loop, running, driver, busy, error, refresh]);
  async function control(verb: "pause" | "resume" | "cancel" | "close"): Promise<void> {
    const before = loop?.status;
    setError(null);
    setMoved(false);
    try {
      await controlLoop(auth, loopId, verb);
      steps.current = 0;
      await refresh();
    } catch (failure) {
      // The server moves the run by itself, also in the moment of a click. Then its new state is the answer, not the refusal.
      const now = failure instanceof HttpError && failure.status === 409 ? await refresh().catch(() => null) : null;
      if (now && now.status !== before) setMoved(true);
      else setError(failure);
    }
  }
  if (!loop) return error ? <Failed error={error} /> : <Loading />;
  const phase = loopPhase(loop.status);
  const projectId = String(loop.project_id || "");
  return <>
    <Section title={t("work.run")} testId="work-run">
      <div className="control-row"><span>{t("work.run.status")}</span><span data-testid="loop-status"><Chip value={loop.status} /></span></div>
      <div className="control-row"><span>{t("project.run", { id: shortId(loop.id) })}</span><span>{t("work.run.progress", { current: loop.current_iteration ?? 0, max: loop.max_iterations ?? 0 })}</span></div>
      {phase === "running" && <Loading label={t("work.run.running")} />}
      {phase === "running" && driver && <p className={driver.code ? "work-note" : "control-muted"} data-testid="run-driver">{t(driver.drives ? "work.run.background" : "work.run.foreground")}
        {driver.code && <> {codeText(t, "driver.loop", driver.state || "RETRYING")} <ServerText value={driver.code} /></>}</p>}
      {moved && <p className="work-note" role="status" data-testid="run-moved">{t("work.run.moved")}</p>}
      {phase === "paused" && <Blocked message={t("work.run.paused")} />}
      {phase === "cancelled" && <Completed message={t(events.some((event) => event.event_type === "RUN_CLOSED_FILES_KEPT") ? "outputs.closed" : "work.run.cancelled")} />}
      <div className="product-actions">
        {isOperatorAuth(auth) && <>
          <button className="control-button" type="button" disabled={phase !== "running"} onClick={() => void control("pause")}>{t("work.run.pause")}</button>
          <button className="control-button" type="button" disabled={phase !== "paused"} onClick={() => void control("resume")}>{t("work.run.resume")}</button>
        </>}
        <button className="control-button" type="button" disabled={!["running", "paused", "waiting_human", "blocked"].includes(phase)} onClick={() => void control("cancel")}>{t("work.run.cancel")}</button>
      </div>
      <h3>{t("work.run.log")}</h3>
      <ul className="product-log" data-testid="loop-log">{events.map((event, index) => <li key={index}><EventName value={event.event_type} /> <small>{formatDate(event.event_time)}</small></li>)}</ul>
      {Boolean(error) && <Failed error={error} onRetry={() => { setError(null); steps.current = 0; void refresh(); }} />}
    </Section>
    {isStopped(loop.status) && <RunOutputs auth={auth} loopId={loopId} onClose={loop.status === "WAITING_HUMAN" ? () => control("close") : undefined} />}
    {isStopped(loop.status) && phase !== "cancelled" && <EvidencePanel auth={auth} loopId={loopId} completed={phase === "completed"} />}
    {isStopped(loop.status) && projectId && <ResultPanel auth={auth} onSessionLost={onSessionLost} loop={loop} projectId={projectId}
      onCheckAgain={() => onCheckAgain(projectId, loop.request_id || null)} onOpenProject={() => onOpenProject(projectId)} />}
  </>;
}

function EvidencePanel({ auth, loopId, completed }: { auth: ControlAuth; loopId: string; completed: boolean }): ReactElement {
  const t = useT();
  const evidence = useLoad<Evidence | null>(() => loadEvidence(auth, loopId), [auth, loopId]);
  const draft = completed ? parseDraft(evidence.data?.stdout?.content) : null;
  const stopped = evidence.data?.iterations.at(-1)?.decision_reason;
  const report = draft ? null : parseProbeReport(evidence.data?.stderr?.content);
  return <Section title={t("work.evidence")} testId="work-evidence">
    {evidence.loading && <Loading />}
    {Boolean(evidence.error) && <Failed error={evidence.error} onRetry={evidence.reload} />}
    {draft && <div data-testid="summary-draft"><strong>{t("work.evidence.draft")}</strong><MarkdownPreview source={draft} />
      <p className="control-muted">{t("work.evidence.draftHelp")}</p></div>}
    {report && report.broken.length > 0 && <div className="product-broken" data-testid="broken-links"><strong>{t("work.evidence.broken")}</strong>
      <ul>{report.broken.map((item) => <li key={`${item.file}->${item.target}`}><code>{t("work.evidence.brokenItem", item)}</code></li>)}</ul></div>}
    {report && report.filesChecked !== null && report.broken.length === 0 && !report.error && <Completed message={t("work.evidence.none", { count: report.referencesChecked ?? 0, files: report.filesChecked ?? 0 })} />}
    {!completed && stopped && <p className="control-muted" data-testid="stop-reason">{t("outputs.reason", { reason: codeText(t, "error", stopped) })}</p>}
    {report?.error && <Blocked message={[codeText(t, "error", report.error), report.where].filter(Boolean).join(" ")} />}
    {evidence.data?.stderr && report?.filesChecked === null && <details className="product-receipts"><summary>{t("outputs.report")}</summary><pre className="product-pre" data-testid="tool-report">{evidence.data.stderr.content}</pre></details>}
    {evidence.data && <details className="product-receipts" open><summary>{t("work.evidence.receipts")}</summary>
      <p className="control-muted">{t("work.evidence.job", { id: shortId(evidence.data.jobId) })} · {t("work.evidence.integrity", { integrity: (evidence.data.stderr || evidence.data.stdout)?.integrity || "—" })}</p>
      <ul>{evidence.data.artifacts.map((artifact) => <li key={`${artifact.artifact_type}-${artifact.sha256}`}><code>{artifact.artifact_type}</code> <small>SHA-256 {artifact.sha256}</small> <ArtifactButton auth={auth} jobId={evidence.data?.jobId ?? ""} artifact={artifact} /></li>)}</ul>
      {evidence.data.stdout && !isModelAnswer(evidence.data.stdout.content) && <pre className="product-pre">{evidence.data.stdout.content}</pre>}
    </details>}
  </Section>;
}

function ResultPanel({ auth, onSessionLost, loop, projectId, onCheckAgain, onOpenProject }: Access & {
  loop: Loop; projectId: string; onCheckAgain: () => void; onOpenProject: () => void;
}): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const work = useLoad(() => projectWork(auth, projectId), [auth, projectId], onSessionLost);
  const [submitted, setSubmitted] = useState<Candidate | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const phase = loopPhase(loop.status);
  const row = work.data?.candidates.find((candidate) => candidate.loop_id === loop.id) || null;
  async function submit(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      setSubmitted((await submitCandidate(auth, loop.id)).candidate);
      work.reload();
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
    } finally {
      setBusy(false);
    }
  }
  const kindRun = isKindRun(work.data?.plans, loop.active_plan_id);
  const drafted = isDraftRun(work.data?.plans, loop.active_plan_id);
  const state = candidateState(row || (submitted ? { verification_status: submitted.verification_status, decision: null } : null));
  const requestTitle = work.data?.work_requests.find((request) => request.id === loop.request_id)?.title ?? shortId(loop.id);
  if (!work.data) return work.error ? <Failed error={work.error} onRetry={work.reload} /> : <Loading />;
  const memories = <RunMemories auth={auth} onSessionLost={onSessionLost} loopId={loop.id} version={state} />;
  if (drafted) return <><Section title={t("work.draft.next")} testId="work-draft">
    {phase === "completed" && <p>{t("work.draft.keep")}</p>}
    {["failed", "blocked", "waiting_human"].includes(phase) && <Blocked message={t("work.run.stopped", { status: statusText(t, loop.status) })} next={t("work.failed.next")} />}
    <div className="product-actions"><button className="control-button" type="button" onClick={onOpenProject}>{t("work.draft.open")}</button>
      <button className="control-button" type="button" onClick={onCheckAgain}>{t("work.newRequest")}</button></div></Section>{memories}</>;
  return <><Section title={t("work.candidate")} testId="work-result">
    {phase === "waiting_human" && !kindRun && <Blocked message={t("work.blocked.human")} next={t("work.blocked.next")}>
      <button className="control-button" type="button" onClick={onOpenProject}>{t("work.fixDocs")}</button>
      <button className="control-button product-primary" type="button" onClick={onCheckAgain}>{t("work.checkAgain")}</button></Blocked>}
    {phase === "waiting_human" && kindRun && <Blocked message={t("outputs.partial")} next={t("outputs.partial.next")}>
      <button className="control-button product-primary" type="button" onClick={onCheckAgain}>{t("request.copy")}</button></Blocked>}
    {phase === "cancelled" && <div className="product-actions">
      <button className="control-button" type="button" onClick={onOpenProject}>{t("work.fixDocs")}</button>
      <button className="control-button" type="button" onClick={onCheckAgain}>{t("work.checkAgain")}</button></div>}
    {(phase === "blocked" || phase === "failed") && <Blocked message={t("work.run.stopped", { status: statusText(t, loop.status) })} next={t("work.failed.next")}>
      <button className="control-button" type="button" onClick={onCheckAgain}>{t("work.checkAgain")}</button></Blocked>}
    {!state && (phase === "completed"
      ? <button className="control-button product-primary" type="button" disabled={busy} onClick={() => void submit()}>{t("work.submit")}</button>
      : <Disabled reason={t("work.submit.disabled")} />)}
    {busy && <Loading />}
    {Boolean(error) && <Failed error={error} />}
    {state === "VERIFICATION_FAILED" && <Failed error={new Error("RESULT_CANDIDATE_VERIFICATION_FAILED")} />}
    {state === "ACCEPTED" && <Completed message={t("work.candidate.accepted")} />}
    {state === "REJECTED" && <Blocked message={t("work.candidate.rejected")} />}
    {state === "WAITING_STEP_UP" && <div className="product-waiting" data-testid="candidate-waiting">
      <p><Chip value="WAITING_APPROVAL" /> <strong>{t("work.candidate.waiting")}</strong></p>
      <p>{t("work.candidate.verified", { status: statusText(t, row?.verification_status || submitted?.verification_status) })} · {t("work.candidate.approval")} <Chip value={row?.approval_status || "PENDING"} /></p>
      <p className="control-muted">{t("work.candidate.waitingHelp")}</p>
      {row?.candidate_id && row.candidate_digest ? <ResultDecision auth={auth} onSessionLost={onSessionLost} onDone={work.reload}
        result={{ id: row.candidate_id, digest: row.candidate_digest, title: requestTitle }} /> : <Loading />}
      <div className="product-actions"><button className="control-button" type="button" onClick={work.reload}>{t("work.candidate.refresh")}</button></div>
    </div>}
    {work.data && <details className="product-audit"><summary>{t("work.audit")}</summary>
      <ul className="product-log">{work.data.events.slice(0, 30).map((event) => <li key={event.sequence_number}><EventName value={event.event_type} /> <small>{formatDate(event.event_time)}</small></li>)}</ul>
      <p className="control-muted">{t("work.audit.ids", { approval: shortId(String(loop.approval_id || "")), request: shortId(String(loop.request_id || "")) })}{row?.approval_id ? ` · ${t("work.audit.resultApproval", { approval: shortId(row.approval_id) })}` : ""}</p>
    </details>}
  </Section>{memories}</>;
}
