// SPDX-License-Identifier: AGPL-3.0-only
// The person's security keys on "This browser & devices": register, let a new key count, rename, revoke. The first key is
// confirmed at a terminal, every other one with a key that counts already, which is also asked before a key that counts is
// renamed or revoked; this page can do none of that by itself. The code of
// a new key is only in the memory of the page that made it, so a key that somebody else added is noticed.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { isSessionAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { approveKey, changeKey, discardKey, listKeys, placeBlock, registerKey, renameKey, thisBrowser, type ConfirmWith, type NewKey, type SecurityKey } from "./keys-api";
import { KeyConfirmation, KeysElsewhere } from "./key-confirmation";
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
  const [made, setMade] = useState<Record<string, NewKey>>({});
  const pending = list.data?.keys.filter((key) => key.status === "PENDING") ?? [];
  const waiting = pending.length + (list.data?.elsewhere.length ?? 0) > 0;
  const { reload } = list;
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = window.setInterval(reload, LOOK_AGAIN_MS);
    return () => window.clearInterval(timer);
  }, [waiting, reload]);
  const change = (work: () => Promise<unknown>): Promise<boolean> => action.run(async () => { await work(); }).then((done) => { reload(); return done; });
  const register = (label: string): Promise<boolean> => change(async () => { const key = await registerKey(auth, label); setMade((known) => ({ ...known, [key.key_id]: key })); });
  const approve = (id: string, label: string, code: string): void => {
    if (window.confirm(t("keys.approve.ask", { label }))) void change(() => approveKey(auth, id, code));
  };
  const rename = (key: SecurityKey, label: string): Promise<boolean> => change(() => (key.status === "ACTIVE" ? changeKey(auth, key.key_id, { action: "RENAME", label }) : renameKey(auth, key.key_id, label)));
  const drop = (id: string, label: string): void => { if (window.confirm(t("keys.drop.ask", { label }))) void change(() => discardKey(auth, id)); };
  const revoke = (id: string, label: string): void => { if (window.confirm(t("keys.revoke.ask", { label }))) void change(() => changeKey(auth, id, { action: "REVOKE" })); };
  const block = list.data || !paired ? placeBlock(paired ? list.data : null, thisBrowser()) : null;
  return <section className="control-card" aria-labelledby="keys-title" data-testid="security-keys"><h2 id="keys-title">{t("keys.title")}</h2>
    <p className="control-muted">{t("keys.help")} {t("keys.limit")}</p>
    {Boolean(list.error) && <WorkFailed error={list.error} onRetry={reload} />}
    {paired && !list.data && !list.error && <Loading />}
    {block && <KeyBlocked block={block} list={list.data} />}
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {list.data?.keys.length === 0 && <p>{t("keys.none")}</p>}
    {pending.length > 1 && <p className="work-note" role="alert" data-testid="keys-many-waiting">{t("keys.waiting.many", { count: String(pending.length) })}</p>}
    {list.data?.keys.map((key) => <KeyRow key={key.key_id} item={key} action={action} made={made[key.key_id]} confirmWith={list.data?.confirm_with ?? "TERMINAL"} usable={!block}
      onApprove={(code) => approve(key.key_id, key.label, code)} onRename={(label) => rename(key, label)}
      onRevoke={() => (key.status === "ACTIVE" ? revoke : drop)(key.key_id, key.label)} />)}
    {list.data && !block && <RegisterForm action={action} onRegister={register} />}
    {list.data && <KeysElsewhere keys={list.data.elsewhere} confirmWith={list.data.confirm_with} usable={!block} busy={action.busy} onApprove={approve} onDiscard={drop} />}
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

type KeyRowProps = { item: SecurityKey; made?: NewKey; confirmWith: ConfirmWith; usable: boolean; action: Action; onApprove: (code: string) => void; onRename: (label: string) => Promise<boolean>; onRevoke: () => void };

function KeyRow({ item, made, confirmWith, usable, action, onApprove, onRename, onRevoke }: KeyRowProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const [draft, setDraft] = useState<string | null>(null);
  const tone = item.status === "ACTIVE" ? "done" : item.status === "PENDING" ? "blocked" : "failed";
  const changeable = item.status === "PENDING" || (item.status === "ACTIVE" && usable);  // a key that counts is changed with a signature
  const save = (event: FormEvent): void => { event.preventDefault(); void onRename((draft ?? "").trim()).then((done) => { if (done) setDraft(null); }); };
  return <article className="work-item" data-testid="security-key" data-status={item.status}>
    <h3>{item.label}</h3>
    <p><span className={`work-chip work-chip-${tone}`}>{t(`keys.status.${item.status}`)}</span> <small className="control-muted">{t("keys.registeredAt", { time: date(item.registered_at) })}
      {item.revoked_at ? ` · ${t("keys.revokedAt", { time: date(item.revoked_at) })}` : ""}{item.synced ? ` · ${t("keys.synced")}` : ""}</small></p>
    {item.status === "PENDING" && <KeyConfirmation item={item} made={made} confirmWith={confirmWith} busy={action.busy} onApprove={onApprove} />}
    {draft !== null && <form className="product-actions key-form" onSubmit={save}><label className="work-field">{t("keys.label")}<input className="control-input" name="key-rename" maxLength={LABEL_MAX} required
      value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
      <button className="control-button product-primary" type="submit" disabled={action.busy}>{t("keys.save")}</button>
      <button className="control-button" type="button" onClick={() => setDraft(null)}>{t("keys.cancel")}</button></form>}
    {item.status === "ACTIVE" && <p className="control-muted" data-testid="key-revoke-terminal">{t("keys.revoke.terminal")} <code className="work-command">{item.revoke_command}</code></p>}
    {changeable && draft === null && <div className="product-actions">
      <button className="control-button" type="button" disabled={action.busy} onClick={() => setDraft(item.label)}>{t("keys.rename")}</button>
      <button className="control-button" type="button" disabled={action.busy} onClick={onRevoke}>{t(item.status === "PENDING" ? "keys.drop" : "keys.revoke")}</button></div>}
  </article>;
}
