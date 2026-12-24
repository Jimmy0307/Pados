// SPDX-License-Identifier: AGPL-3.0-only
// 問題與復原 (Recovery): what failed, is blocked or went silent; its cause with the stable code, and what can be done.
import { useState, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { RunActions } from "./run-actions";
import { recoveryItems } from "./work-api";
import type { RecoveryItem } from "./work-types";
import { codeText, PageTitle, WorkFailed, type Access } from "./work-ui";
import { ServerText } from "./status-label";

const CHIP: Readonly<Record<RecoveryItem["severity"], string>> = { FAILED: "failed", BLOCKED: "blocked", STALE: "blocked", UNKNOWN: "unknown" };

type RecoveryPageProps = Access & {
  onOpenRun: (projectId: string, loopId: string) => void; onOpenGoal: (projectId: string, goalId: string) => void; onNewRequest: (projectId: string) => void; onOpenRequest: (projectId: string, requestId: string) => void;
};

export function RecoveryPage(props: RecoveryPageProps): ReactElement {
  const { auth, onSessionLost, onOpenGoal } = props;
  const t = useT();
  const allowed = hasControlAuth(auth);
  const found = useLoad(allowed ? () => recoveryItems(auth) : null, [auth, allowed], onSessionLost);
  // A run that was cancelled or goes on leaves the list; the way to its goal stays.
  const [acted, setActed] = useState<RecoveryItem | null>(null);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const problems = found.data?.items.filter((item) => item.severity !== "UNKNOWN") ?? [];
  const unknown = found.data?.items.filter((item) => item.severity === "UNKNOWN") ?? [];
  const card = (item: RecoveryItem): ReactElement => <RecoveryCard key={`${item.kind}-${item.id}`} item={item} {...props} onDone={() => { setActed(item); found.reload(); }} />;
  const gone = acted && found.data && !found.data.items.some((item) => item.id === acted.id) ? acted : null;
  return <>
    <PageTitle title="recovery.title" detail="recovery.detail" onRefresh={found.reload} />
    {gone?.project_id && gone.goal_id && <div className="work-note" role="status" data-testid="recovery-gone"><p>{t("recovery.gone", { name: gone.objective })}</p>
      <button className="control-button product-primary" type="button" onClick={() => onOpenGoal(gone.project_id ?? "", gone.goal_id ?? "")}>{t("monitor.openGoal")}</button></div>}
    <Section title={t("recovery.count", { count: problems.length })} testId="recovery-list">
      {found.loading && !found.data && <Loading />}
      {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
      {found.data && !problems.length && <Empty messageKey="recovery.empty" />}
      {problems.map(card)}
      {found.data?.truncated && <p className="control-muted" data-testid="recovery-truncated">{t("recovery.truncated")}</p>}
      {found.data && <p className="control-muted">{t("recovery.recent", { days: found.data.recent_days })}</p>}
    </Section>
    {unknown.length > 0 && <Section title={t("recovery.unknown", { count: unknown.length })} testId="recovery-unknown">
      <p className="control-muted">{t("recovery.unknown.detail")}</p>
      {unknown.map(card)}
    </Section>}
  </>;
}

function RecoveryCard({ item, auth, onSessionLost, onOpenRun, onOpenGoal, onNewRequest, onOpenRequest, onDone }: RecoveryPageProps & { item: RecoveryItem; onDone: () => void }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const { project_id: projectId, goal_id: goalId, request_id: requestId } = item;
  return <article className="work-item" data-testid="recovery-item" data-kind={item.kind} data-code={item.code}>
    <h3>{item.objective}</h3>
    <p><span className={`work-chip work-chip-${CHIP[item.severity]}`}>{t(`recovery.severity.${item.severity}`)}</span> <small className="control-muted">{[item.project_name, date(item.last_activity_at ?? undefined)].filter(Boolean).join(" · ")}</small></p>
    <dl className="work-facts"><div><dt>{t("monitor.cause")}</dt><dd>{codeText(t, "cause", item.code)} <code>{item.code}</code></dd></div>
      {item.step && <div><dt>{t("monitor.step")}</dt><dd>{item.step.sequence}. {item.step.title}</dd></div>}
      {item.reason && <div><dt>{t("fact.reason")}</dt><dd><ServerText value={item.reason} /></dd></div>}
      <div><dt>{t("map.next")}</dt><dd>{codeText(t, "recovery.advice", item.advice)}</dd></div></dl>
    {item.command && <p><code className="work-command">{item.command}</code></p>}
    <RunActions id={item.id} actions={item.actions} auth={auth} onDone={onDone} onSessionLost={onSessionLost} />
    <div className="product-actions">
      {projectId && goalId && <button className={`control-button${item.advice === "NEW_PLAN" ? " product-primary" : ""}`} type="button" onClick={() => onOpenGoal(projectId, goalId)}>{t(item.advice === "NEW_PLAN" ? "replan.open" : "monitor.openGoal")}</button>}
      {projectId && item.kind === "LOOP" && <button className="control-button" type="button" onClick={() => onOpenRun(projectId, item.id)}>{t("map.openRun")}</button>}
      {projectId && requestId && !goalId && item.kind === "REQUEST" && <button className="control-button product-primary" type="button" onClick={() => onOpenRequest(projectId, requestId)}>{t("recovery.openRequest")}</button>}
      {projectId && item.advice === "NEW_REQUEST" && <button className="control-button" type="button" onClick={() => onNewRequest(projectId)}>{t("recovery.newRequest")}</button>}</div>
  </article>;
}
