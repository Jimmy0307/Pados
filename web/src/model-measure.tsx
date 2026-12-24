// SPDX-License-Identifier: AGPL-3.0-only
// Measuring a local model, registering the finished measurement and taking an authorization away. Authorizing is not here:
// it stays a command of a person at the terminal, and the page says why.
import { useEffect, useState, type ReactElement } from "react";
import { reasonKey } from "./chat-view";
import { Command } from "./command-text";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { hasMessage, useT } from "./i18n";
import { cancelMeasurement, readMeasurement, registerMeasurement, revokeModel, startMeasurement, type Measurement, type Registered } from "./local-models-api";
import { useLoad } from "./product-load";
import { Completed, Failed, Section } from "./product-ui";
import type { RegistrationRow } from "./providers-api";
import type { ModelRow } from "./runtime-api";

const REFRESH_MS = 2_000;

/** What the cards of the page can do; ``operator`` is false in a paired browser, which only sees the commands. */
export type MeasureDesk = {
  operator: boolean; busy: boolean; running: boolean;
  measure: (row: ModelRow) => void; register: (profileId: string, confirmedPermission: string) => void; revoke: (modelRef: string) => void;
};
type Outcome = { registered: Registered } | { revoked: string } | null;
export type MeasureState = { desk: MeasureDesk; last: Measurement | null; unfinished: string[]; error: unknown; outcome: Outcome; cancel: () => void };

export function useMeasure(auth: ControlAuth, ready: boolean, onChanged: () => void): MeasureState {
  const list = useLoad(ready ? () => readMeasurement(auth) : null, [auth, ready], undefined, { keep: true });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [outcome, setOutcome] = useState<Outcome>(null);
  const last = list.data?.measurement ?? null;
  const running = last?.state === "RUNNING";
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(list.reload, REFRESH_MS);
    return () => { window.clearInterval(timer); onChanged(); };
  }, [running]);
  async function act(work: () => Promise<Outcome>): Promise<void> {
    setBusy(true);
    setError(null);
    setOutcome(null);
    try { setOutcome(await work()); onChanged(); } catch (failure) { setError(failure); } finally { setBusy(false); list.reload(); }
  }
  const desk: MeasureDesk = {
    operator: isOperatorAuth(auth), busy, running,
    measure: (row) => void act(async () => { await startMeasurement(auth, row.provider_id, row.model); return null; }),
    register: (profileId, confirmed) => void act(async () => ({ registered: (await registerMeasurement(auth, profileId, confirmed)).registered })),
    revoke: (modelRef) => void act(async () => ({ revoked: (await revokeModel(auth, modelRef)).revoked.model_ref })),
  };
  return { desk, last, unfinished: list.data?.unfinished_folders ?? [], error: error ?? list.error, outcome, cancel: () => void act(async () => { await cancelMeasurement(auth); return null; }) };
}

export function MeasurePanel({ state }: { state: MeasureState }): ReactElement | null {
  const t = useT();
  const { last, unfinished, error, outcome, desk } = state;
  if (!last && !error && !outcome && !unfinished.length) return null;
  return <Section title={t("measure.title")} testId="measurement">
    {Boolean(error) && <Failed error={error} />}
    {outcome && "revoked" in outcome && <Completed message={t("measure.revoked", { model: outcome.revoked })} />}
    {outcome && "registered" in outcome && <Completed message={t(permissionKey(outcome.registered.earlier_permission, "measure.registered"), { count: outcome.registered.earlier_permission })}>
      {outcome.registered.add_to_env.length > 0 && <div><p>{t("measure.registered.settings")}</p>{outcome.registered.add_to_env.map((line) => <Command key={line} text={line} />)}</div>}</Completed>}
    {last && <MeasureProgress item={last} />}
    {last?.state === "RUNNING" && desk.operator && <button className="control-button" type="button" disabled={desk.busy || last.stopping} onClick={state.cancel}>{t("measure.cancel")}</button>}
    {unfinished.length > 0 && <details data-testid="unfinished-folders"><summary>{t("measure.unfinished", { count: unfinished.length })}</summary><p>{t("measure.unfinished.detail")}</p><ul className="chat-list">{unfinished.map((name) => <li key={name}><code>{name}</code></li>)}</ul></details>}
  </Section>;
}

/** The sentence for no, some or every project that may use the model already. */
function permissionKey(permission: string, base: "measure.registered" | "measure.register.earlier") {
  return permission === "0" ? "measure.registered" : permission === "ALL" ? `${base}.all` as const : `${base}.kept` as const;
}

export function MeasureProgress({ item }: { item: Measurement }): ReactElement {
  const t = useT();
  const phase = `measure.phase.${item.phase}`;
  const tone = item.state === "DONE" ? "ok" : item.state === "FAILED" ? "error" : "unknown";
  return <div role="status" data-testid="measurement-state" data-state={item.state}>
    <p><strong>{item.model}</strong> <span className={`control-status control-status-${tone}`}>{t(`measure.state.${item.state}`)}</span></p>
    {item.state === "RUNNING" && <><progress max={item.phases} value={item.phases_done} aria-label={t("measure.title")} />
      <p>{t("measure.progress", { step: Math.min(item.phases_done + 1, item.phases), steps: item.phases, answers: item.answers })}{hasMessage(phase) && ` ${t(phase)}`}</p>
      <p className="control-muted">{t(item.stopping ? "measure.stopping" : "measure.alone")}</p></>}
    {item.state === "DONE" && <p>{t("measure.done")}</p>}
    {item.code && <p>{t(reasonKey(item.code))} <code>{item.code}</code></p>}
  </div>;
}

/** The buttons that belong to the next step of one model. Authorizing gets the reason why it has none. */
export function StepActions({ row, desk }: { row: ModelRow; desk: MeasureDesk }): ReactElement | null {
  const t = useT();
  const [asked, setAsked] = useState(false);
  const [askedToRegister, setAskedToRegister] = useState(false);
  const { step, profile_id: profileId } = row.next;
  if (step === "AUTHORIZE") return <p className="control-muted" data-testid="authorize-why">{t("measure.authorize.why")}</p>;
  if (step !== "MEASURE" && step !== "REGISTER") return null;
  if (!desk.operator) return <p className="control-muted">{t("measure.operatorOnly")}</p>;
  if (step === "REGISTER") {
    const earlier = row.next.earlier_permission ?? "0";
    const register = (): void => { setAskedToRegister(false); if (profileId) desk.register(profileId, row.next.earlier_permission_id ?? "0"); };
    if (!profileId) return null;
    if (earlier === "0" || !askedToRegister) return <button className="control-button product-primary" type="button" disabled={desk.busy} onClick={() => earlier === "0" ? register() : setAskedToRegister(true)}>{t("measure.register")}</button>;
    return <div className="product-waiting" data-testid="earlier-permission"><p>{t(permissionKey(earlier, "measure.register.earlier"), { count: earlier })}</p><div className="product-actions">
      <button className="control-button product-primary" type="button" disabled={desk.busy} onClick={register}>{t("measure.register.now")}</button>
      <button className="control-button" type="button" onClick={() => setAskedToRegister(false)}>{t("cloud.close")}</button></div></div>;
  }
  if (!asked) return <button className="control-button product-primary" type="button" disabled={desk.busy || desk.running} onClick={() => setAsked(true)}>{t("measure.start")}</button>;
  return <div className="product-waiting"><p>{t("measure.confirm")}</p><div className="product-actions">
    <button className="control-button product-primary" type="button" disabled={desk.busy || desk.running} onClick={() => { setAsked(false); desk.measure(row); }}>{t("measure.start.now")}</button>
    <button className="control-button" type="button" onClick={() => setAsked(false)}>{t("cloud.close")}</button></div></div>;
}

export function Revoke({ modelRef, desk }: { modelRef: string; desk?: MeasureDesk }): ReactElement {
  const t = useT();
  const [asked, setAsked] = useState(false);
  return <>
    {desk?.operator && !asked && <button className="control-button" type="button" disabled={desk.busy} onClick={() => setAsked(true)}>{t("models.revoke")}</button>}
    {desk?.operator && asked && <div className="product-waiting"><p>{t("measure.revoke.confirm")}</p><div className="product-actions">
      <button className="control-button" type="button" disabled={desk.busy} onClick={() => { setAsked(false); desk.revoke(modelRef); }}>{t("measure.revoke.now")}</button>
      <button className="control-button" type="button" onClick={() => setAsked(false)}>{t("cloud.close")}</button></div></div>}
    <Command text={`pados model revoke ${modelRef}`} />
  </>;
}

/** Authorized models that no card shows, such as one that was removed or one behind a gateway. */
export function OtherAuthorizations({ rows, registrations, desk }: { rows: ModelRow[]; registrations: RegistrationRow[]; desk: MeasureDesk }): ReactElement | null {
  const t = useT();
  const shown = new Set(rows.map((row) => row.model_ref));
  const others = [...new Set(registrations.filter((item) => item.authorized).flatMap((item) => item.allowed_models))].filter((ref) => !shown.has(ref));
  if (!others.length) return null;
  return <Section title={t("measure.others")} testId="other-authorizations"><p className="control-muted">{t("measure.others.detail")}</p>
    {others.map((ref) => <details key={ref}><summary>{ref}</summary><Revoke modelRef={ref} desk={desk} /></details>)}</Section>;
}
