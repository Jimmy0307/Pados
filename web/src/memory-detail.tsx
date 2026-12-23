// SPDX-License-Identifier: AGPL-3.0-only
// One memory with its evidence, its history and what can be done with it in its present state. What changes the text
// workers are given (confirm, retire, answer a decision) asks a paired browser for the control token, for that one action.
import { useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { OperatorOnly } from "./knowledge-action";
import { answerDecision, confirmMemory, declineMemory, readMemory, retireMemory, type MemoryDetail } from "./memory-api";
import type { Replacing } from "./memory-forms";
import { useLoad } from "./product-load";
import { Loading, Section } from "./product-ui";
import { codeText, Field, useAction, WorkFailed, type Access } from "./work-ui";

type MemoryPanelProps = Access & { projectId: string; memoryId: string; onChanged: () => void; onClose: () => void; onReplace: (memory: Replacing) => void };
const EVIDENCE = ["source", "source_hash", "evidence", "status", "result", "run", "contract", "provider"] as const;
const IN_FORCE: ReadonlySet<string> = new Set(["PROMOTED", "HUMAN_CONFIRMED", "CONFLICT_CANDIDATE"]);

export function MemoryPanel(props: MemoryPanelProps): ReactElement {
  const { auth, onSessionLost, projectId, memoryId, onClose } = props;
  const t = useT();
  const date = useFormatDate();
  const read = useLoad(() => readMemory(auth, projectId, memoryId), [auth, projectId, memoryId], onSessionLost);
  const detail = read.data;
  return <Section title={detail?.memory.title ?? t("memory.open")} testId="memory-detail">
    {read.loading && !detail && <Loading />}
    {Boolean(read.error) && <WorkFailed error={read.error} onRetry={read.reload} />}
    {detail && <>
      <p><strong>{codeText(t, "memory.state", detail.memory.state)}</strong> <small className="control-muted">{t(detail.memory.used_by_workers ? "memory.workers.yes" : "memory.workers.no")}</small></p>
      <pre className="product-pre">{detail.memory.text}</pre>
      {detail.memory.replaces && <details className="product-receipts" open={detail.memory.state === "CANDIDATE"}><summary>{t("memory.replaces")}</summary><pre className="product-pre">{detail.memory.replaces.title}{"\n"}{detail.memory.replaces.text}</pre></details>}
      <h3>{t("memory.evidence")}</h3>
      <p data-testid="memory-source">{t("memory.source")}: {codeText(t, "memory.source", detail.source_state)}</p>
      <dl className="work-facts"><div><dt>{codeText(t, "memory.origin", detail.memory.origin.type)}</dt><dd>{detail.memory.origin.actor ?? "—"}{detail.memory.model && ` · ${detail.memory.model}`}</dd></div>
        {EVIDENCE.filter((name) => detail.evidence[name]).map((name) => <div key={name}><dt>{t(`memory.evidence.${name}`)}</dt><dd>{detail.evidence[name]}</dd></div>)}</dl>
      <MemoryActions {...props} detail={detail} reload={read.reload} />
      <details className="product-audit"><summary>{t("memory.history")}</summary>{detail.history.map((event) => <p key={event.version}>{date(event.created_at)} · {codeText(t, "memory.state", event.state)} · {event.actor_id ?? "—"}{event.reason && ` · ${event.reason}`}</p>)}</details>
    </>}
    <div className="product-actions"><button className="control-button" type="button" onClick={onClose}>{t("memory.close")}</button></div>
  </Section>;
}

function MemoryActions({ auth, onSessionLost, projectId, onChanged, onReplace, detail, reload }: MemoryPanelProps & { detail: MemoryDetail; reload: () => void }): ReactElement | null {
  const t = useT();
  const action = useAction(onSessionLost);
  const [reason, setReason] = useState("");
  const { memory } = detail;
  const act = (call: () => Promise<unknown>): void => { void action.run(async () => { await call(); setReason(""); reload(); onChanged(); }); };
  const failed = Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); reload(); }} />;
  if (memory.decision?.open) return <AnswerForm auth={auth} onSessionLost={onSessionLost} projectId={projectId} decisionId={memory.decision.id} onAnswered={() => { reload(); onChanged(); }} />;
  if (memory.state === "CANDIDATE") return <div className="work-state">{failed}
    {!memory.decision && <OperatorOnly auth={auth} label={t("memory.confirm")} busy={action.busy} onConfirm={(operator) => act(() => confirmMemory(operator, projectId, memory))}><p>{t("memory.confirm.hint")}</p></OperatorOnly>}
    <Field label={t("memory.decline.reason")} name="decline-reason" value={reason} onChange={setReason} maxLength={1000} />
    <button className="control-button" type="button" disabled={action.busy || !reason.trim()} onClick={() => act(() => declineMemory(auth, projectId, memory, reason.trim()))}>{t("memory.decline")}</button></div>;
  if (!IN_FORCE.has(memory.state)) return failed || null;
  return <div className="work-state">{failed}
    <button className="control-button" type="button" onClick={() => onReplace({ id: memory.id, title: memory.title, text: memory.text })}>{t("memory.replace")}</button>
    <OperatorOnly auth={auth} label={t("memory.retire")} danger busy={action.busy} onConfirm={(operator) => act(() => retireMemory(operator, projectId, memory))}><p>{t("memory.retire.hint")}</p></OperatorOnly></div>;
}

type AnswerFormProps = Access & { projectId: string; decisionId: string; onAnswered: () => void };

function AnswerForm({ auth, onSessionLost, projectId, decisionId, onAnswered }: AnswerFormProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [approve, setApprove] = useState(true);
  const [reason, setReason] = useState("");
  return <div className="work-state">{Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onAnswered(); }} />}
    <OperatorOnly auth={auth} label={t("memory.decision.answer")} busy={action.busy || !reason.trim()} onConfirm={(operator) => { void action.run(async () => { await answerDecision(operator, projectId, decisionId, approve, reason.trim()); onAnswered(); }); }}>
      <label>{t("memory.decision.kind")}<select className="control-input" name="decision-answer" value={approve ? "approve" : "reject"} onChange={(event) => setApprove(event.target.value === "approve")}>
        <option value="approve">{t("memory.decision.approve")}</option><option value="reject">{t("memory.decision.reject")}</option></select></label>
      <Field label={t("memory.decision.reason")} name="answer-reason" value={reason} onChange={setReason} rows={2} />
    </OperatorOnly></div>;
}
