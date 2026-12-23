// SPDX-License-Identifier: AGPL-3.0-only
// The monthly spending limit of each gateway: what counts against it and how sure each part is. Setting or lifting a
// limit needs the control token. Nothing is filled in: no price, no currency and no amount.
import { useState, type FormEvent, type ReactElement } from "react";
import { limitFrom, readSpending, removeLimit, saveLimit, type Spending, type SpendingRow } from "./ai-options-api";
import { amount } from "./chat-view";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useLoad } from "./product-load";
import { Completed, Empty, Failed, Loading } from "./product-ui";

const PARTS = [["measured", "MEASURED"], ["estimated", "ESTIMATED"], ["unknown", "UNKNOWN"]] as const;

function Row({ row, name, onRemove }: { row: SpendingRow; name: string; onRemove: (() => void) | null }): ReactElement {
  const t = useT();
  return <div className="control-row product-row" data-testid={`spending-${row.provider_id}`}>
    <div><strong>{name}</strong>
      <small>{t("spending.used", { currency: row.currency, used: amount(row.used), limit: row.limit === null ? t("spending.noLimit") : amount(row.limit) })}</small>
      <small>{PARTS.map(([part, basis]) => `${t(`basis.${basis}`)} ${amount(row[part])}`).join(" · ")} · {t("spending.held", { held: amount(row.held) })}</small></div>
    {row.left !== null && <span className={`control-status control-status-${Number(row.left) > 0 ? "ok" : "error"}`}>{t("spending.left", { currency: row.currency, left: amount(row.left) })}</span>}
    {row.limit !== null && onRemove && <button className="control-button" type="button" onClick={onRemove}>{t("spending.remove")}</button>}
  </div>;
}

export function SpendingPanel({ auth }: { auth: ControlAuth }): ReactElement {
  const t = useT();
  const operator = isOperatorAuth(auth);
  const loaded = useLoad(() => readSpending(auth), [auth]);
  const [form, setForm] = useState({ provider: "", currency: "", amount: "" });
  const [invalid, setInvalid] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const field = (name: keyof typeof form) => ({ name: `limit-${name}`, value: form[name], onChange: (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value }) });
  async function change(action: () => Promise<Spending>, done: boolean): Promise<void> {
    setError(null);
    setSaved(false);
    try { loaded.put(await action()); setSaved(done); } catch (failure) { setError(failure); }
  }
  function submit(event: FormEvent): void {
    event.preventDefault();
    const limit = limitFrom(form);
    setInvalid(!limit);
    if (limit) void change(() => saveLimit(auth, limit), true);
  }
  const providers = loaded.data?.providers ?? [];
  const rows = loaded.data?.spending ?? [];
  const nameOf = (providerId: string) => providers.find((item) => item.provider_id === providerId)?.name ?? providerId;
  return <div data-testid="spending">
    <p className="control-muted">{t("spending.detail")}</p>
    {loaded.loading && !loaded.data && <Loading />}
    {Boolean(loaded.error) && <Failed error={loaded.error} onRetry={loaded.reload} />}
    {loaded.data?.month && <p>{t("spending.month", { month: loaded.data.month })}</p>}
    {loaded.data && !rows.length && <Empty messageKey={providers.length ? "spending.empty" : "spending.noGateway"} />}
    {rows.map((row) => <Row key={`${row.provider_id}${row.currency}`} row={row} name={nameOf(row.provider_id)}
      onRemove={operator ? () => void change(() => removeLimit(auth, row.provider_id), false) : null} />)}
    {!operator && <p className="control-muted">{t("spending.operatorOnly")}</p>}
    {operator && providers.length > 0 && <form className="provider-form" onSubmit={submit} aria-label={t("spending.save")}>
      <label>{t("spending.provider")}<select className="control-input" {...field("provider")}><option value="">{t("spending.provider.choose")}</option>
        {providers.map((item) => <option key={item.provider_id} value={item.provider_id}>{item.name}</option>)}</select></label>
      <label>{t("usage.price.currency")}<input className="control-input" maxLength={3} {...field("currency")} /></label>
      <label>{t("spending.amount")}<input className="control-input" inputMode="decimal" {...field("amount")} /></label>
      {invalid && <p className="control-error" role="alert">{t("spending.invalid")}</p>}
      <button className="control-button" type="submit">{t("spending.save")}</button></form>}
    {saved && <Completed message={t("spending.saved")} />}
    {Boolean(error) && <Failed error={error} />}
  </div>;
}
