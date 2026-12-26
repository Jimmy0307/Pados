// SPDX-License-Identifier: AGPL-3.0-only
// 獨占推論模式 (Exclusive Inference Mode): the check before a start, the running session and what to type. There is no
// start button on purpose, and the page says why: starting pauses programs of the computer, which only the person in
// front of it can judge.
import { useEffect, useState, type ReactElement } from "react";
import { checkExclusive, readExclusive, type ExclusiveCheck, type ExclusivePreflight, type ExclusiveStatus, type PausedProgram } from "./ai-options-api";
import { formatDate } from "./api";
import { reasonKey } from "./chat-view";
import { Command } from "./command-text";
import type { ControlAuth } from "./control-auth";
import { hasMessage, useT } from "./i18n";
import { Devices, Place } from "./model-place";
import { useLoad } from "./product-load";
import { Failed, Loading, Section } from "./product-ui";

const REFRESH_MS = 5000;
const TONES: Record<string, string> = { RUNNING: "ok", STARTING: "warning", ENDING: "warning", NEEDS_RESTORE: "error", UNREADABLE: "error" };
const gib = (mib: number) => `${(mib / 1024).toFixed(1)} GiB`;

function Paused({ programs }: { programs: PausedProgram[] }): ReactElement | null {
  const t = useT();
  if (!programs.length) return null;
  return <p>{t("exclusive.paused", { names: programs.map((item) => item.name) })}</p>;
}

function Session({ status }: { status: ExclusiveStatus }): ReactElement {
  const t = useT();
  const { session, last_receipt: last } = status;
  return <>
    <p><span className={`control-status control-status-${TONES[status.state] ?? "unknown"}`} role="status" data-testid="exclusive-state">{t(`exclusive.state.${status.state}`)}</span></p>
    {session && <>{session.model && <p><strong>{session.model}</strong> <small>{t("exclusive.context", { tokens: session.context_tokens ?? 0 })}</small></p>}
      <p className="control-muted">{t("exclusive.since", { time: formatDate(session.started_at) })}</p><Paused programs={session.paused} />
      {status.state === "RUNNING" && <Place found={session.placement ?? null} />}</>}
    {status.state === "RUNNING" && <p>{t("exclusive.running.next")}</p>}
    {(status.state === "NEEDS_RESTORE" || status.state === "UNREADABLE") && <div className="product-state product-state-blocked" role="alert"><span>{t(`exclusive.recover.${status.state}`)}</span><Command text={status.commands.restore} /></div>}
    {last && <details><summary>{t("exclusive.last", { time: last.finished_at ? formatDate(last.finished_at) : "—" })}</summary>
      <p>{last.failure ? <>{t("exclusive.last.failed")} {hasMessage(reasonKey(last.failure)) && t(reasonKey(last.failure))} <code>{last.failure}</code></> : t("exclusive.last.ok")}</p>{last.placement && <Place found={last.placement} />}<Paused programs={last.paused} /></details>}
  </>;
}

function Fit({ check }: { check: ExclusiveCheck }): ReactElement {
  const t = useT();
  const { memory, resources } = check;
  return <><div className="res-grid">
    <div className="res-metric"><h3>{t("usage.ram")}</h3><span className="res-value">{gib(resources.ram_available_mib)} / {gib(resources.ram_total_mib)}</span></div>
    <div className="res-metric"><h3>{t("usage.vram")}</h3><span className="res-value">{resources.vram_free_mib === null || resources.vram_total_mib === null ? t("usage.unknown") : `${gib(resources.vram_free_mib)} / ${gib(resources.vram_total_mib)}`}</span></div>
  </div>
  {memory && <><p><span className={`control-status control-status-${memory.fits ? "ok" : "error"}`} data-testid="exclusive-fit">{t(memory.fits ? "exclusive.fits" : "exclusive.fitsNot")}</span></p>
    <ul className="chat-list"><li>{t("exclusive.memory.model")}: {gib(memory.model_mib)}</li><li>{t("exclusive.memory.gpu")}: {gib(memory.gpu_share_mib)}</li>
      <li>{t("exclusive.memory.needed")}: {gib(memory.ram_needed_mib)}</li><li>{t("exclusive.memory.available")}: {gib(memory.ram_available_mib)}</li></ul></>}</>;
}

function Check({ found }: { found: ExclusivePreflight }): ReactElement {
  const t = useT();
  const { check, configuration } = found;
  if (!check || !configuration) {
    return <div className="product-state product-state-blocked" data-testid="exclusive-not-configured"><span>{t("exclusive.notConfigured")}</span><code>{found.config_file}</code>{found.code && <small><code>{found.code}</code></small>}</div>;
  }
  return <div data-testid="exclusive-check">
    <p><strong>{configuration.model}</strong> <small>{configuration.runtime} · {t("exclusive.context", { tokens: configuration.context_tokens })}</small></p>
    <Fit check={check} />
    {check.devices && <Devices found={check.devices} />}
    <h3>{t("exclusive.willPause")}</h3>
    {check.will_pause.length ? <ul className="chat-list" data-testid="exclusive-pause">{check.will_pause.map((item, index) => <li key={`${item.name}${index}`}>{item.name} · {gib(item.rss_mib)}</li>)}</ul>
      : <p className="control-muted">{t("exclusive.willPause.none")}</p>}
    <p className="control-muted">{t("exclusive.allowlist", { count: configuration.allowlisted_programs })}</p>
    {check.ai_runtimes.length > 0 && <p>{t("exclusive.runtimes")}: {check.ai_runtimes.map((item) => `${item.name} (${gib(item.rss_mib)})`).join(", ")}</p>}
    <p className="control-muted">{t("exclusive.others", { count: check.other_programs.processes, memory: gib(check.other_programs.rss_mib) })}</p>
    {check.refusals.length > 0 && <ul className="chat-list" data-testid="exclusive-refusals">{check.refusals.map((code) => <li key={code}>{t(reasonKey(code))} <code>{code}</code></li>)}</ul>}
    {check.command && <><p>{t("exclusive.start")}</p><Command text={check.command} /></>}
  </div>;
}

export function ExclusivePanel({ auth }: { auth: ControlAuth }): ReactElement {
  const t = useT();
  const status = useLoad(() => readExclusive(auth), [auth], undefined, { keep: true });
  const [found, setFound] = useState<ExclusivePreflight | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const { reload } = status;
  useEffect(() => { const timer = setInterval(reload, REFRESH_MS); return () => clearInterval(timer); }, [reload]);
  async function check(): Promise<void> {
    setBusy(true);
    setError(null);
    try { setFound(await checkExclusive(auth)); } catch (failure) { setFound(null); setError(failure); } finally { setBusy(false); }
  }
  return <Section title={t("exclusive.title")} testId="exclusive">
    <p className="control-muted">{t("exclusive.detail")}</p>
    <p className="control-muted" data-testid="exclusive-why">{t("exclusive.why")}</p>
    {status.loading && !status.data && <Loading />}
    {Boolean(status.error) && <Failed error={status.error} onRetry={reload} />}
    {status.data?.state && <Session status={status.data} />}
    <button className="control-button" type="button" disabled={busy} onClick={() => void check()}>{t(busy ? "exclusive.checking" : "exclusive.check")}</button>
    {found && <Check found={found} />}
    {Boolean(error) && <Failed error={error} />}
  </Section>;
}
