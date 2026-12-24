// SPDX-License-Identifier: AGPL-3.0-only
// What a waiting security key still needs. A key without a code on this page was made somewhere else, or before the page
// was loaded again: this page then never helps to let it count.
import { useState, type FormEvent, type ReactElement } from "react";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import type { ConfirmWith, KeyElsewhere, NewKey, SecurityKey } from "./keys-api";

type KeyConfirmationProps = { item: SecurityKey; made?: NewKey; confirmWith: ConfirmWith; busy: boolean; onApprove: (code: string) => void };

export function KeyConfirmation({ item, made, confirmWith, busy, onApprove }: KeyConfirmationProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  if (!made) return <p className="work-note" data-testid="key-unknown">{t(item.registered_here ? "keys.confirm.noCode" : "keys.confirm.elsewhere")}</p>;
  if (confirmWith === "RESET") return <p className="work-note">{t("keys.confirm.reset")}</p>;
  const until = <p className="control-muted">{t("keys.confirm.warning")} {t("keys.confirm.until", { time: date(item.expires_at) })}</p>;
  if (confirmWith === "KEY") return <div className="work-note" data-testid="key-approval"><p>{t("keys.approve.help")}</p>
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={busy} onClick={() => onApprove(made.check_code)}>{t("keys.approve")}</button></div>{until}</div>;
  return <div className="work-note" data-testid="key-confirmation"><p>{t("keys.confirm.help")}</p>
    <ol><li>{t("keys.confirm.command")} <code className="work-command" data-testid="key-command">{made.confirm_command}</code></li>
      <li>{t("keys.confirm.code")} <code className="work-command" data-testid="key-code">{made.check_code}</code></li></ol>{until}</div>;
}

type KeysElsewhereProps = { keys: KeyElsewhere[]; confirmWith: ConfirmWith; usable: boolean; busy: boolean;
  onApprove: (id: string, label: string, code: string) => void; onDiscard: (id: string, label: string) => void };

/** Keys that the Remote console registered: they are for another address, and a key of this page approves them. */
export function KeysElsewhere({ keys, confirmWith, usable, busy, onApprove, onDiscard }: KeysElsewhereProps): ReactElement | null {
  const t = useT();
  const date = useFormatDate();
  if (keys.length === 0) return null;
  return <section aria-labelledby="keys-elsewhere-title" data-testid="keys-elsewhere"><h3 id="keys-elsewhere-title">{t("keys.elsewhere.title")}</h3>
    <p className="control-muted">{t(confirmWith === "KEY" ? "keys.elsewhere.help" : confirmWith === "RESET" ? "keys.confirm.reset" : "keys.elsewhere.terminal")}</p>
    {keys.map((key) => <article className="work-item" key={key.key_id}><h4>{key.label}</h4>
      <p className="control-muted">{t("keys.elsewhere.where", { actor: key.actor_id, name: key.used_at })} · {t("keys.registeredAt", { time: date(key.registered_at) })}</p>
      {usable && confirmWith === "KEY" && <CodeForm name={key.key_id} busy={busy} onCode={(code) => onApprove(key.key_id, key.label, code)} />}
      <div className="product-actions"><button className="control-button" type="button" disabled={busy} onClick={() => onDiscard(key.key_id, key.label)}>{t("keys.drop")}</button></div></article>)}
  </section>;
}

function CodeForm({ name, busy, onCode }: { name: string; busy: boolean; onCode: (code: string) => void }): ReactElement {
  const t = useT();
  const [code, setCode] = useState("");
  const submit = (event: FormEvent): void => { event.preventDefault(); onCode(code.trim()); };
  return <form className="product-actions key-form" onSubmit={submit}><label className="work-field">{t("keys.elsewhere.code")}<input className="control-input" name={`code-${name}`} required maxLength={20}
    autoComplete="off" value={code} onChange={(event) => setCode(event.target.value)} /></label>
    <button className="control-button product-primary" type="submit" disabled={busy}>{t("keys.approve")}</button></form>;
}
