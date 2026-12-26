// SPDX-License-Identifier: AGPL-3.0-only
// 模型管理 (Models): every discovered model with its state and the one next step. With the control token this page measures
// and registers a model and takes an authorization away. Authorizing needs a person at the terminal: the page only shows
// the exact command and says why, never a weaker way.
import { useEffect, useState, type ReactElement } from "react";
import { formatDate } from "./api";
import { reasonKey } from "./chat-view";
import { Command } from "./command-text";
import { hasControlAuth, isOperatorAuth, type ControlAuth } from "./control-auth";
import { hasMessage, useT } from "./i18n";
import { ExclusivePanel } from "./exclusive-panel";
import { ModelDownloads } from "./model-downloads";
import { MeasuredMemory } from "./model-place";
import { MeasurePanel, OtherAuthorizations, Revoke, StepActions, useMeasure, type MeasureDesk } from "./model-measure";
import { PictureFeatures } from "./picture-features";
import { useLoad } from "./product-load";
import { Disabled, Empty, Failed, Loading, Section } from "./product-ui";
import { diagnoseProvider, listProviders, type RegistrationRow } from "./providers-api";
import { governanceKey, governanceTone, shortDigest } from "./providers-view";
import { routeHash } from "./router";
import { listModels, listWorkers, switchRuntime, type ModelRow, type RuntimeStatus } from "./runtime-api";
import { workerReasonKey } from "./worker-reason";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
const STARTING_REFRESH_MS = 2_000;

export function ModelsPage({ auth, onSessionLost }: Access): ReactElement {
  const t = useT();
  const models = useLoad(hasControlAuth(auth) ? () => listModels(auth) : null, [auth], onSessionLost);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const measure = useMeasure(auth, hasControlAuth(auth), () => void discover());
  if (!hasControlAuth(auth)) return <Disabled reason={t("auth.required")} />;
  async function discover(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const { providers } = await listProviders(auth);
      const local = providers.filter((item) => item.enabled && item.kind !== "enterprise_gateway");
      await Promise.all(local.map((item) => diagnoseProvider(auth, item.provider_id, false)));
      models.reload();
    } catch (failure) { setError(failure); } finally { setBusy(false); }
  }
  const rows = models.data?.models ?? [];
  const registrations = models.data?.authorizations.registrations ?? [];
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("models.title")}</h1><p>{t("models.detail")}</p></div>
      <button className="control-button product-primary" type="button" disabled={busy} onClick={() => void discover()}>{t(busy ? "models.discovering" : "models.discover")}</button></div>
    {Boolean(error) && <Failed error={error} onRetry={() => void discover()} />}
    {models.loading && !models.data && <Loading />}
    {Boolean(models.error) && <Failed error={models.error} onRetry={models.reload} />}
    {models.data && !rows.length && <Empty messageKey="models.empty" />}
    <MeasurePanel state={measure} />
    {rows.map((row) => <ModelCard key={`${row.provider_id}${row.model}`} row={row} registrations={registrations} desk={measure.desk} />)}
    <OtherAuthorizations rows={rows} registrations={registrations} desk={measure.desk} />
    {models.data && <Runtimes auth={auth} runtimes={models.data.runtimes} onChanged={models.reload} />}
    <ModelDownloads auth={auth} onDone={() => void discover()} />
    <PictureFeatures auth={auth} version={models.data} />
    <ExclusivePanel auth={auth} />
    <Workers auth={auth} />
  </>;
}

export function ModelCard({ row, registrations, desk }: { row: ModelRow; registrations: RegistrationRow[]; desk?: MeasureDesk }): ReactElement {
  const t = useT();
  const granted = registrations.filter((item) => item.authorized && row.model_ref && item.allowed_models.includes(row.model_ref));
  return <section className="control-card product-section" data-testid={`model-card-${row.model}`} aria-label={row.model}>
    <div className="control-row"><h2>{row.model}</h2><span className="control-muted">{row.provider_name} · {row.provider_kind}</span></div>
    <p><span className={`control-status control-status-${governanceTone(row.governance)}`}>{t(governanceKey(row.governance))}</span> <code>{shortDigest(row.digest)}</code></p>
    {row.pictures && <p className="control-muted" data-testid="model-sight">{t(row.pictures.supported === null ? "picture.sight.unknown" : row.pictures.supported ? "picture.sight.yes" : "picture.sight.no")}{row.pictures.basis === "CHECK" && ` ${t("picture.sight.checked")}`}</p>}
    {row.memory && <MeasuredMemory memory={row.memory} />}
    {row.identity === "OWNER_DECLARED" && <p className="provider-rule control-muted" data-testid="declared-identity">{t("models.identity.OWNER_DECLARED")}</p>}
    <div className="model-next" data-step={row.next.step}><strong>{t("models.next")}</strong><p>{t(`models.next.${row.next.step}`)}</p>
      {row.next.code && <p className="control-muted">{t(reasonKey(row.next.code))} <code>{row.next.code}</code></p>}
      {desk && <StepActions row={row} desk={desk} />}
      {row.next.command && <Command text={row.next.command} />}</div>
    {granted.length > 0 && <details><summary>{t("models.authorized")}: {granted.flatMap((item) => item.project_ids).join(", ") || "—"}</summary>
      <Revoke modelRef={row.model_ref ?? ""} desk={desk} /></details>}
    {row.checked_at && <small className="control-muted">{t("providers.lastChecked", { time: formatDate(row.checked_at) })}</small>}
  </section>;
}

function Runtimes({ auth, runtimes, onChanged }: { auth: ControlAuth; runtimes: Record<string, RuntimeStatus>; onChanged: () => void }): ReactElement {
  const t = useT();
  const operator = isOperatorAuth(auth);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  async function act(providerId: string, verb: "start" | "stop"): Promise<void> {
    setBusy(providerId);
    setError(null);
    try { await switchRuntime(auth, providerId, verb); } catch (failure) { setError(failure); } finally { setBusy(""); onChanged(); }
  }
  const rows = Object.entries(runtimes);
  const starting = rows.some(([, item]) => item.state === "STARTING");
  useEffect(() => {
    if (!starting) return;
    const timer = window.setTimeout(onChanged, STARTING_REFRESH_MS);
    return () => window.clearTimeout(timer);
  }, [starting, runtimes]);
  return <Section title={t("models.runtimes")} testId="runtimes">
    <p className="control-muted">{t("models.runtimes.detail")}</p>
    {!rows.length && <Empty messageKey="models.runtimes.empty" />}
    {rows.map(([providerId, item]) => <div className="control-row product-row" key={providerId}><div><strong>{providerId}</strong><small>{item.model}</small></div>
      <span className={`control-status control-status-${item.state === "RUNNING" ? "ok" : "unknown"}`}>{t(item.state ? `models.runtime.${item.state}` : "models.runtime.unmanaged")}</span>
      {operator && item.managed && item.state === "STOPPED" && <button className="control-button" type="button" disabled={Boolean(busy)} onClick={() => void act(providerId, "start")}>{t("models.start")}</button>}
      {operator && item.state && item.state !== "STOPPED" && <button className="control-button" type="button" disabled={Boolean(busy)} onClick={() => void act(providerId, "stop")}>{t("models.stop")}</button>}</div>)}
    {!operator && rows.length > 0 && <p className="control-muted">{t("models.operatorOnly")}</p>}
    {Boolean(error) && <Failed error={error} />}
  </Section>;
}

function Workers({ auth }: { auth: ControlAuth }): ReactElement {
  const t = useT();
  const workers = useLoad(() => listWorkers(auth), [auth]);
  const state = (value: string) => { const key = `models.worker.${value}`; return hasMessage(key) ? t(key) : value; };
  const workerReason = (value: string) => { const key = workerReasonKey(value); return key && <small title={value}>{t(key)}</small>; };
  return <Section title={t("models.workers")} testId="coding-workers">
    <p className="control-muted">{t("models.workers.detail")} <a href={routeHash({ page: "factory" })}>{t("models.workers.open")}</a></p>
    {workers.loading && !workers.data && <Loading />}
    {Boolean(workers.error) && <Failed error={workers.error} onRetry={workers.reload} />}
    {(workers.data?.development_programs ?? []).map((item) => <div className="control-row product-row" key={item.worker_type}>
      <div><strong>{item.display_name}</strong>{item.version && <small>{t("models.worker.version", { version: item.version })}</small>}{workerReason(item.reason)}</div>
      <span className={`control-status control-status-${item.availability === "AVAILABLE" ? "ok" : "unknown"}`}>{item.availability === "AVAILABLE" ? t("models.worker.forFactory") : state(item.availability)}</span></div>)}
  </Section>;
}
