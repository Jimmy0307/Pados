// SPDX-License-Identifier: AGPL-3.0-only
// AI 容量與用量: the GPU and queue now, what each model and project used, and the owner's own prices. A number that
// nobody measured says so, and without an entered price a cost is unknown, never zero.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { formatDate } from "./api";
import type { Basis } from "./chat-api";
import { amount } from "./chat-view";
import { hasControlAuth, isOperatorAuth, type ControlAuth } from "./control-auth";
import { hasMessage, useT, type Translate } from "./i18n";
import { useLoad } from "./product-load";
import { Completed, Disabled, Empty, Failed, Loading, Section } from "./product-ui";
import { listPrices, priceFrom, readCapacity, readUsage, removePrice, savePrice, type Price, type UsageTotal } from "./runtime-api";
import { SpendingPanel } from "./spending-panel";
import { ServerText, StatusLabel } from "./status-label";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
const REFRESH_MS = 5000;
const PERIODS = [7, 30, 90];
const gib = (mib: number) => `${(mib / 1024).toFixed(1)} GiB`;
const count = (value: number | null) => value === null ? "—" : Number(value).toLocaleString("en-US");
const seconds = (ms: number | null) => ms === null ? "—" : `${(Number(ms) / 1000).toFixed(1)} s`;

/** What a model was asked for. A job of the worker is recorded under its capability, which has its own words. */
function purposeText(t: Translate, purpose: string): string {
  const key = [`usage.purpose.${purpose}`, `cap.${purpose}`].find(hasMessage);
  return key ? t(key) : t("usage.purpose.other");
}

export function UsagePage({ auth, onSessionLost }: Access): ReactElement {
  const t = useT();
  const [days, setDays] = useState(30);
  const usage = useLoad(hasControlAuth(auth) ? () => readUsage(auth, days) : null, [auth, days], onSessionLost);
  if (!hasControlAuth(auth)) return <Disabled reason={t("auth.required")} />;
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("usage.title")}</h1><p>{t("usage.detail")}</p></div>
      <label className="chat-field">{t("usage.period")}<select className="control-input" name="usage-days" value={days} onChange={(event) => setDays(Number(event.target.value))}>
        {PERIODS.map((item) => <option key={item} value={item}>{t("usage.days", { days: item })}</option>)}</select></label></div>
    <CapacityPanel auth={auth} />
    {usage.loading && !usage.data && <Loading />}
    {Boolean(usage.error) && <Failed error={usage.error} onRetry={usage.reload} />}
    {usage.data && <>
      <Totals title={t("usage.byModel")} column={t("usage.col.model")} rows={usage.data.by_model} testId="usage-by-model" name={(row) => `${row.model_name} · ${row.provider_id}`} />
      <Totals title={t("usage.byProject")} column={t("usage.col.project")} rows={usage.data.by_project} testId="usage-by-project" name={(row) => row.name ?? t("usage.noProject")} />
      <Section title={t("usage.recent")} testId="usage-recent">{!usage.data.recent.length ? <Empty messageKey="usage.empty" />
        : <div className="control-table-wrap" tabIndex={0}><table className="control-table"><thead><tr><th>{t("usage.col.when")}</th><th>{t("usage.col.model")}</th><th>{t("usage.col.purpose")}</th><th>{t("usage.col.outcome")}</th>
          <th>{t("usage.col.tokens")}</th><th>{t("usage.col.time")}</th><th>{t("usage.col.cost")}</th></tr></thead>
          <tbody>{usage.data.recent.map((call) => <tr key={call.id}><td>{formatDate(call.recorded_at)}</td><td>{call.model_name}</td><td title={call.purpose}>{purposeText(t, call.purpose)}</td>
            <td><StatusLabel value={call.outcome} />{call.error_code && <small><ServerText value={call.error_code} /></small>}</td>
            <td>{count(call.input_tokens)} <BasisNote basis={call.input_basis} /> / {count(call.output_tokens)} <BasisNote basis={call.output_basis} /></td><td>{seconds(call.duration_ms)}</td>
            <td>{call.cost === null ? t("usage.cost.unknown") : <>{call.currency} {amount(call.cost)} <BasisNote basis={call.cost_basis} /></>}</td></tr>)}</tbody></table></div>}</Section></>}
    <Prices auth={auth} />
    <Section title={t("spending.title")} testId="spending-section"><SpendingPanel auth={auth} /></Section>
  </>;
}

function BasisNote({ basis }: { basis: Basis }): ReactElement {
  const t = useT();
  return <span className="control-muted">({t(`basis.${basis}`)})</span>;
}

function CapacityPanel({ auth }: { auth: ControlAuth }): ReactElement {
  const t = useT();
  const now = useLoad(() => readCapacity(auth), [auth]);
  const { reload } = now;
  useEffect(() => { const timer = setInterval(reload, REFRESH_MS); return () => clearInterval(timer); }, [reload]);
  const data = now.data;
  return <Section title={t("usage.capacity")} testId="capacity">
    {!data && now.loading && <Loading />}
    {Boolean(now.error) && <Failed error={now.error} onRetry={reload} />}
    {data && <>
      {data.exclusive_session && <p className="product-waiting" role="status">{t("usage.exclusive")}</p>}
      <div className="res-grid">
        <div className="res-metric"><h3>{t("usage.ram")}</h3><span className="res-value">{gib(data.resources.ram_available_mib)} / {gib(data.resources.ram_total_mib)}</span></div>
        <div className="res-metric"><h3>{t("usage.vram")}</h3><span className="res-value">{data.resources.vram_free_mib === null || data.resources.vram_total_mib === null ? t("usage.unknown") : `${gib(data.resources.vram_free_mib)} / ${gib(data.resources.vram_total_mib)}`}</span></div>
        <div className="res-metric"><h3>{t("usage.gpu")}</h3><span className="res-value">{data.resources.gpu_utilization_percent === null ? t("usage.unknown") : `${data.resources.gpu_utilization_percent}%`}</span></div>
      </div>
      <p className="control-muted">{t("usage.limits", { gpu: data.limits.per_gpu, queue: data.limits.queue_length, wait: data.limits.wait_seconds })}</p>
      <h3>{t("usage.tickets")}</h3>
      {!data.tickets.length ? <Empty messageKey="usage.tickets.empty" /> : <ul className="res-list" data-testid="tickets">{data.tickets.map((ticket) => <li key={ticket.ticket_id}>
        <span className={`control-status control-status-${ticket.state === "ACTIVE" ? "ok" : "warning"}`}>{t(`usage.ticket.${ticket.state}`)}</span> <strong>{ticket.model}</strong> <small>{ticket.provider_id} · <span title={ticket.purpose}>{purposeText(t, ticket.purpose)}</span>{ticket.gpu ? ` · ${ticket.gpu}` : ""}</small></li>)}</ul>}
    </>}
  </Section>;
}

function Totals({ title, column, rows, name, testId }: { title: string; column: string; rows: UsageTotal[]; name: (row: UsageTotal) => string; testId: string }): ReactElement {
  const t = useT();
  return <Section title={title} testId={testId}>{!rows.length ? <Empty messageKey="usage.empty" /> : <div className="control-table-wrap" tabIndex={0}><table className="control-table">
    <thead><tr><th>{column}</th><th>{t("usage.col.calls")}</th><th>{t("usage.col.tokens")}</th><th>{t("usage.col.time")}</th><th>{t("usage.col.cost")}</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={name(row)}><td><strong>{name(row)}</strong></td><td>{row.calls}<small>{t("usage.succeeded", { count: row.succeeded })}</small></td>
      <td>{count(row.input_tokens)} / {count(row.output_tokens)} <BasisNote basis={row.tokens_basis} />{row.unknown_calls > 0 && <small>{t("usage.tokens.incomplete", { count: row.unknown_calls })}</small>}</td>
      <td>{seconds(row.duration_ms)}</td>
      <td>{row.costs.length ? row.costs.map((item) => <div key={item.currency}>{item.currency} {amount(item.cost)} <BasisNote basis={item.basis} /></div>) : t("usage.cost.unknown")}
        {row.costs.length > 0 && row.unpriced_calls > 0 && <small>{t("usage.cost.noPrice", { count: row.unpriced_calls })}</small>}</td></tr>)}</tbody></table></div>}</Section>;
}

function Prices({ auth }: { auth: ControlAuth }): ReactElement {
  const t = useT();
  const operator = isOperatorAuth(auth);
  const prices = useLoad(() => listPrices(auth), [auth]);
  const [form, setForm] = useState({ provider: "", model: "", currency: "", input: "", output: "" });
  const [invalid, setInvalid] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const field = (name: keyof typeof form) => ({ name: `price-${name}`, value: form[name], onChange: (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value }) });
  async function change(action: () => Promise<unknown>, done: boolean): Promise<void> {
    setError(null);
    setSaved(false);
    try { await action(); setSaved(done); prices.reload(); } catch (failure) { setError(failure); }
  }
  function submit(event: FormEvent): void {
    event.preventDefault();
    const price: Price | null = priceFrom(form);
    setInvalid(!price);
    if (price) void change(() => savePrice(auth, price), true);
  }
  return <Section title={t("usage.prices")} testId="prices">
    <p className="control-muted">{t("usage.prices.detail")}</p>
    {Boolean(prices.error) && <Failed error={prices.error} onRetry={prices.reload} />}
    {prices.data && !prices.data.prices.length && <Empty messageKey="usage.prices.empty" />}
    {(prices.data?.prices ?? []).map((price) => <div className="control-row product-row" key={`${price.provider_id}${price.model_name}`}>
      <div><strong>{price.model_name}</strong><small>{price.provider_id}</small></div><span>{price.currency} {String(price.input_per_million)} / {String(price.output_per_million)}</span>
      {operator && <button className="control-button" type="button" onClick={() => void change(() => removePrice(auth, price), false)}>{t("usage.price.remove")}</button>}</div>)}
    {!operator && <p className="control-muted">{t("usage.price.operatorOnly")}</p>}
    {operator && <form className="provider-form" onSubmit={submit} aria-label={t("usage.price.save")}>
      <label>{t("usage.price.provider")}<input className="control-input" {...field("provider")} /></label><label>{t("usage.price.model")}<input className="control-input" {...field("model")} /></label>
      <label>{t("usage.price.currency")}<input className="control-input" maxLength={3} {...field("currency")} /></label>
      <label>{t("usage.price.input")}<input className="control-input" inputMode="decimal" {...field("input")} /></label><label>{t("usage.price.output")}<input className="control-input" inputMode="decimal" {...field("output")} /></label>
      {invalid && <p className="control-error" role="alert">{t("usage.price.invalid")}</p>}
      <button className="control-button" type="submit">{t("usage.price.save")}</button></form>}
    {saved && <Completed message={t("usage.price.saved")} />}
    {Boolean(error) && <Failed error={error} />}
  </Section>;
}
