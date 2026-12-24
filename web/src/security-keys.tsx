// SPDX-License-Identifier: AGPL-3.0-only
// The person's security keys on "This browser & devices": register, confirm at a terminal, rename, revoke. A key that
// waits shows the exact command and the code to type; this page can never confirm one by itself.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { isSessionAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { listKeys, placeBlock, registerKey, renameKey, revokeKey, thisBrowser, type SecurityKey } from "./keys-api";
import { useLoad } from "./product-load";
import { Loading } from "./product-ui";
import { KeyBlocked } from "./result-decision";
import { useAction, WorkFailed, type Access, type Action } from "./work-ui";

/** How often a waiting key is looked up, so the page notices the confirmation in the terminal. */
const LOOK_AGAIN_MS = 3_000;
const LABEL_MAX = 64;

export function SecurityKeysPanel({ auth, onSessionLost }: Access): ReactElement {
  const t = useT();
  const paired = isSessionAuth(auth);
  const list = useLoad(paired ? () => listKeys(auth) : null, [auth, paired], onSessionLost);
  const action = useAction(onSessionLost);
  const waiting = list.data?.keys.some((key) => key.status === "PENDING") ?? false;
  const { reload } = list;
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = window.setInterval(reload, LOOK_AGAIN_MS);
    return () => window.clearInterval(timer);
  }, [waiting, reload]);
  const change = (work: () => Promise<unknown>): Promise<boolean> => action.run(async () => { await work(); }).then((done) => { reload(); return done; });
  const block = list.data || !paired ? placeBlock(paired ? list.data : null, thisBrowser()) : null;
  return <section className="control-card" aria-labelledby="keys-title" data-testid="security-keys"><h2 id="keys-title">{t("keys.title")}</h2>
    <p className="control-muted">{t("keys.help")}</p>
    {Boolean(list.error) && <WorkFailed error={list.error} onRetry={reload} />}
    {paired && !list.data && !list.error && <Loading />}
    {block && <KeyBlocked block={block} list={list.data} />}
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {list.data?.keys.length === 0 && <p>{t("keys.none")}</p>}
    {list.data?.keys.map((key) => <KeyRow key={key.key_id} item={key} action={action}
      onRename={(label) => change(() => renameKey(auth, key.key_id, label))} onRevoke={() => void change(() => revokeKey(auth, key.key_id))} />)}
    {list.data && !block && <RegisterForm action={action} onRegister={(label) => change(() => registerKey(auth, label))} />}
  </section>;
}

function RegisterForm({ action, onRegister }: { action: Action; onRegister: (label: string) => Promise<boolean> }): ReactElement {
  const t = useT();
  const [label, setLabel] = useState("");
  const submit = (event: FormEvent): void => { event.preventDefault(); void onRegister(label.trim()).then((done) => { if (done) setLabel(""); }); };
  return <form className="product-actions key-form" onSubmit={submit}>
    <label className="work-field">{t("keys.label")}<input className="control-input" name="key-label" maxLength={LABEL_MAX} autoComplete="off" placeholder={t("keys.label.example")}
      value={label} onChange={(event) => setLabel(event.target.value)} /></label>
    <button className="control-button product-primary" type="submit" disabled={action.busy}>{t(action.busy ? "keys.registering" : "keys.register")}</button>
  </form>;
}

type KeyRowProps = { item: SecurityKey; action: Action; onRename: (label: string) => Promise<boolean>; onRevoke: () => void };

function KeyRow({ item, action, onRename, onRevoke }: KeyRowProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const [draft, setDraft] = useState<string | null>(null);
  const tone = item.status === "ACTIVE" ? "done" : item.status === "PENDING" ? "blocked" : "failed";
  const revoke = (): void => { if (window.confirm(t(item.status === "PENDING" ? "keys.drop.ask" : "keys.revoke.ask", { label: item.label }))) onRevoke(); };
  const save = (event: FormEvent): void => { event.preventDefault(); void onRename((draft ?? "").trim()).then((done) => { if (done) setDraft(null); }); };
  return <article className="work-item" data-testid="security-key" data-status={item.status}>
    <h3>{item.label}</h3>
    <p><span className={`work-chip work-chip-${tone}`}>{t(`keys.status.${item.status}`)}</span> <small className="control-muted">{t("keys.registeredAt", { time: date(item.registered_at) })}
      {item.revoked_at ? ` · ${t("keys.revokedAt", { time: date(item.revoked_at) })}` : ""}{item.synced ? ` · ${t("keys.synced")}` : ""}</small></p>
    {item.status === "PENDING" && <Confirmation item={item} />}
    {draft !== null && <form className="product-actions key-form" onSubmit={save}><label className="work-field">{t("keys.label")}<input className="control-input" name="key-rename" maxLength={LABEL_MAX} required
      value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
      <button className="control-button product-primary" type="submit" disabled={action.busy}>{t("keys.save")}</button>
      <button className="control-button" type="button" onClick={() => setDraft(null)}>{t("keys.cancel")}</button></form>}
    {item.status !== "REVOKED" && draft === null && <div className="product-actions">
      <button className="control-button" type="button" disabled={action.busy} onClick={() => setDraft(item.label)}>{t("keys.rename")}</button>
      <button className="control-button" type="button" disabled={action.busy} onClick={revoke}>{t(item.status === "PENDING" ? "keys.drop" : "keys.revoke")}</button></div>}
  </article>;
}

/** Only the browser that made the key knows its code; another one says where to look. */
function Confirmation({ item }: { item: SecurityKey }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  if (!item.confirm_command || !item.check_code) return <p className="work-note">{t("keys.confirm.elsewhere")}</p>;
  return <div className="work-note" data-testid="key-confirmation"><p>{t("keys.confirm.help")}</p>
    <ol><li>{t("keys.confirm.command")} <code className="work-command" data-testid="key-command">{item.confirm_command}</code></li>
      <li>{t("keys.confirm.code")} <code className="work-command" data-testid="key-code">{item.check_code}</code></li></ol>
    <p className="control-muted">{t("keys.confirm.warning")} {t("keys.confirm.until", { time: date(item.expires_at) })}</p></div>;
}
