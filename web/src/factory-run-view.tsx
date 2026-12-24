// SPDX-License-Identifier: AGPL-3.0-only
// One factory run: what a person can do now, tasks, checks and reviews with their receipts, the change as text, the log.
import { useState, type ReactElement } from "react";
import { AskFirst } from "./ask-first";
import { Command } from "./command-text";
import type { ControlAuth } from "./control-auth";
import { changeRun, readDiff, readRun, type FactoryReceipt, type FactoryRunPage, type FactoryTaskState, type RunAnswer, type RunVerb } from "./factory-api";
import type { FactoryTarget } from "./factory-page";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { useRefresh } from "./monitor-page";
import { useLoad } from "./product-load";
import { Loading, Section } from "./product-ui";
import { ServerText, StatusLabel } from "./status-label";
import type { FactoryDecision } from "./work-types";
import { codeText, useAction, WorkFailed, type Access } from "./work-ui";

type RunViewProps = Access & { runId: string; onTarget: (target: FactoryTarget) => void };

export function RunView({ auth, onSessionLost, runId }: RunViewProps): ReactElement {
  const loaded = useLoad(() => readRun(auth, runId), [auth, runId], onSessionLost, { keep: true });
  const run = loaded.data?.run;
  useRefresh(loaded.reload, Boolean(run && (run.wanted === "RUN" || run.drive)));
  return <>
    {loaded.loading && !run && <Loading />}
    {Boolean(loaded.error) && <WorkFailed error={loaded.error} onRetry={loaded.reload} />}
    {run && <>
      <NextSteps auth={auth} onSessionLost={onSessionLost} run={run} supervisor={loaded.data?.supervisor ?? ""} onRun={loaded.put} />
      {run.decisions.map((decision) => <DecisionCard key={decision.decision_id} auth={auth} run={run} decision={decision} />)}
      <Tasks run={run} />
      <Receipts receipts={run.receipts} />
      <AcceptedChange auth={auth} run={run} />
      <RunLog run={run} /></>}
  </>;
}

type NextStepsProps = Access & { run: FactoryRunPage; supervisor: string; onRun: (answer: RunAnswer) => void };

function NextSteps({ auth, onSessionLost, run, supervisor, onRun }: NextStepsProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const press = (verb: RunVerb): void => { void action.run(async () => { onRun(await changeRun(auth, run.id, verb)); }); };
  const may = (verb: RunVerb): boolean => run.next.actions.includes(verb);
  // A process that a terminal started is not known here, so a run that has begun can always be asked to stop.
  const canStart = supervisor === "WORKING" || supervisor === "TROUBLE";
  const begun = run.tasks.some((task) => task.attempts > 0 || task.status === "DONE");
  return <Section title={run.goal || run.id} testId="factory-next">
    <p><span className="work-chip" data-code={run.status}>{codeText(t, "factory.status", run.status)}</span> <small className="control-muted">{[run.id, run.repository, run.branch].filter(Boolean).join(" · ")}</small></p>
    {run.started_from === "ISSUE" && <p className="work-note" data-testid="factory-run-origin">{t("factory.run.fromIssue")}</p>}
    <h3>{t("factory.run.next")}</h3><p>{codeText(t, "factory.next", run.next.code)} {run.next.reason && codeText(t, "error", run.next.reason)}</p>
    {run.drive && <p className="control-muted" role="status" data-testid="factory-drive">{codeText(t, "factory.drive", run.drive)}</p>}
    {run.refusal && <p className="work-note" data-testid="factory-refusal">{t("factory.run.refusal")} {codeText(t, "error", run.refusal)}</p>}
    {may("start") && !canStart && <p className="work-note">{codeText(t, "factory.supervisor", supervisor)}</p>}
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    <div className="product-actions">
      {may("start") && canStart && <button className="control-button product-primary" type="button" disabled={action.busy} onClick={() => press("start")}>{t(begun ? "factory.run.goOn" : "factory.run.start")}</button>}
      {may("stop") && (run.drive || run.wanted === "RUN" || begun) && <button className="control-button" type="button" disabled={action.busy} onClick={() => press("stop")}>{t("factory.run.stop")}</button>}
      {may("discard") && <AskFirst label={t("factory.run.discard")} question={t("factory.run.discard.ask")} yes={t("factory.run.discard.yes")} no={t("factory.no")} busy={action.busy} onConfirm={() => press("discard")} />}</div>
    {run.next.commands.length > 0 && <><p className="control-muted">{t("factory.run.terminal")}</p>{run.next.commands.map((command) => <Command key={command} text={command} />)}</>}
    {run.next.code === "REVIEW_BRANCH" && !run.pull_request && <p className="work-note" data-testid="factory-ci">{t("factory.run.ci")}</p>}
    {run.pull_request && <p data-testid="factory-pull-request">{t("factory.run.pullRequest")} <a href={run.pull_request.url} target="_blank" rel="noreferrer">{run.pull_request.url}</a></p>}
  </Section>;
}

function DecisionCard({ auth, run, decision }: { auth: ControlAuth; run: FactoryRunPage; decision: FactoryDecision }): ReactElement {
  const t = useT();
  return <Section title={t("factory.run.decisions")} testId="factory-decision"><p><code>{decision.task_id}</code> {decision.question}</p>
    <p className="control-muted">{t("factory.run.decideHint")}</p>{decision.commands.map((command) => <Command key={command} text={command} />)}
    <Change auth={auth} runId={run.id} decisionId={decision.decision_id} version={decision.decision_id} title={t("factory.run.changeOf", { task: decision.task_id })} /></Section>;
}

function Tasks({ run }: { run: FactoryRunPage }): ReactElement {
  const t = useT();
  return <Section title={t("factory.run.tasks")} testId="factory-tasks"><dl className="work-facts">
    <div><dt>{t("monitor.factory.tasks")}</dt><dd>{run.tasks_done ?? 0} / {run.tasks.length}</dd></div>
    <div><dt>{t("monitor.factory.calls")}</dt><dd>{t("factory.run.limit", { used: run.agent_calls ?? 0, max: run.limits.max_agent_calls })}</dd></div>
    {(run.skills ?? []).length > 0 && <div><dt>{t("factory.run.skills")}</dt><dd>{run.skills?.map((skill) => <code key={skill.name} title={skill.sha256}>{skill.name} </code>)}</dd></div>}</dl>
    {run.tasks.map((task) => <TaskCard key={task.task_id} task={task} attempts={run.limits.max_attempts_per_task} />)}</Section>;
}

function TaskCard({ task, attempts }: { task: FactoryTaskState; attempts: number }): ReactElement {
  const t = useT();
  return <article className="work-item" data-testid="factory-task" data-state={task.status}><h4><code>{task.task_id}</code> <StatusLabel value={task.status} /></h4><p className="factory-text">{task.objective}</p>
    <dl className="work-facts"><div><dt>{t("factory.run.worker")}</dt><dd>{codeText(t, "factory.agent", task.worker)}</dd></div><div><dt>{t("factory.run.reviewer")}</dt><dd>{codeText(t, "factory.agent", task.reviewer ?? "")}</dd></div>
      <div><dt>{t("factory.run.attempts")}</dt><dd>{t("factory.run.limit", { used: task.attempts, max: attempts })}</dd></div>
      <div><dt>{t("factory.draft.risk")}</dt><dd>{codeText(t, "code", task.risk)}{task.asks_person && ` · ${t("factory.run.asksPerson")}`}</dd></div>
      <div><dt>{t("factory.run.may")}</dt><dd>{task.paths.map((path) => <code key={path}>{path} </code>)}</dd></div>
      {task.depends_on.length > 0 && <div><dt>{t("factory.run.waitsFor")}</dt><dd>{task.depends_on.map((name) => <code key={name}>{name} </code>)}</dd></div>}</dl>
    {task.problem && <details className="product-receipts"><summary>{t("factory.run.problem")}</summary><pre className="product-pre" tabIndex={0}><ServerText value={task.problem} /></pre></details>}</article>;
}

function Receipts({ receipts }: { receipts: readonly FactoryReceipt[] }): ReactElement {
  const t = useT();
  return <Section title={t("factory.run.receipts")} testId="factory-receipts">{receipts.length === 0 && <p className="product-empty">{t("factory.run.receiptsNone")}</p>}
    {receipts.map((item) => <ReceiptCard key={item.file} item={item} />)}</Section>;
}

function ReceiptCard({ item }: { item: FactoryReceipt }): ReactElement {
  const t = useT();
  const attempt = /^\d+$/.test(item.attempt) ? item.attempt : t("factory.run.accepted");
  const title = item.kind === "CHECK" ? t("factory.run.check", { name: item.name, attempt }) : t("factory.run.review", { name: codeText(t, "factory.agent", item.name), attempt });
  return <article className="work-item" data-testid="factory-receipt" data-kind={item.kind}><h4><code>{item.task_id}</code> {title} <StatusLabel value={item.passed ? "PASSED" : "FAILED"} /></h4>
    {item.kind === "CHECK" && !item.passed && <p>{item.stopped ? <ServerText value={item.stopped} /> : t("factory.run.exit", { code: item.exit_code ?? "—" })}{item.sources_unchanged === false && ` ${t("factory.run.changedSources")}`}</p>}
    {item.failure && <p><ServerText value={item.failure} /></p>}
    {(item.findings ?? []).length > 0 && <ul className="map-plain" data-testid="factory-findings">{item.findings?.map((finding, index) => <li key={index}><StatusLabel value={finding.severity} /> <code>{finding.file}</code> <span className="factory-text">{finding.problem}</span></li>)}</ul>}
    {item.output && <details className="product-receipts"><summary>{t("factory.run.output")}</summary><pre className="product-pre" tabIndex={0}>{item.output}</pre></details>}
    <details className="product-receipts"><summary>{t("factory.run.receipt")}</summary><ul><li><code>{item.file}</code> {t("factory.run.fileHash", { value: item.sha256 })}</li><li>{t("factory.run.tree", { value: item.tree })}</li><li>{t("factory.run.export", { value: item.export_sha256 })}</li></ul></details></article>;
}

function AcceptedChange({ auth, run }: { auth: ControlAuth; run: FactoryRunPage }): ReactElement {
  const t = useT();
  return <Section title={t("factory.run.change")} testId="factory-change">{run.tasks_done ? <Change auth={auth} runId={run.id} decisionId={null} version={run.tasks_done} title={t("factory.run.changeAll")} />
    : <p className="product-empty">{t("factory.run.noChange")}</p>}</Section>;
}

type ChangeProps = { auth: ControlAuth; runId: string; decisionId: string | null; version: string | number; title: string };

/** Loaded when the person opens it, and again when another task was accepted. Text only: nothing in it is markup. */
function Change({ auth, runId, decisionId, version, title }: ChangeProps): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(false);
  const loaded = useLoad(open ? () => readDiff(auth, runId, decisionId) : null, [auth, runId, decisionId, version, open]);
  const diff = loaded.data?.diff;
  return <details className="product-receipts" onToggle={(event) => setOpen(event.currentTarget.open)}><summary>{title}</summary>
    {loaded.loading && <Loading />}
    {Boolean(loaded.error) && <WorkFailed error={loaded.error} onRetry={loaded.reload} />}
    {diff && <div data-testid="factory-diff"><p>{t("factory.run.files", { count: diff.files.length })} {diff.files.map((name) => <code key={name}>{name} </code>)}</p>
      {diff.withheld && <p className="work-note" data-code={diff.withheld}>{t("factory.run.withheld")}</p>}
      {diff.truncated && !diff.withheld && <p className="work-note">{t("factory.run.truncated", { shown: diff.text.length, total: diff.characters })}</p>}
      {diff.text && <pre className="product-pre factory-diff" tabIndex={0}>{diff.text.split("\n").map((line, index) => <span key={index} className={lineClass(line)}>{line}{"\n"}</span>)}</pre>}
      <p className="control-muted factory-text">{t("factory.run.commit", { commit: diff.commit, sha256: diff.sha256 })}</p></div>}</details>;
}

const lineClass = (line: string): string | undefined => line.startsWith("+") && !line.startsWith("+++") ? "diff-added" : line.startsWith("-") && !line.startsWith("---") ? "diff-removed" : undefined;

function RunLog({ run }: { run: FactoryRunPage }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <details className="product-audit" data-testid="factory-log"><summary>{t("factory.run.log")}</summary><p className="control-muted">{t(run.log === "VERIFIED" ? "monitor.factory.logVerified" : "monitor.factory.logDamaged")}</p>
    <ul className="product-log">{run.events.map((event, index) => <li key={index}><span title={event.event} data-code={event.event}>{codeText(t, "factory.event", event.event)}</span> {event.task_id && <code>{event.task_id}</code>} {event.detail && <small><code>{event.detail}</code></small>} <small>{date(event.at)}</small></li>)}</ul></details>;
}
