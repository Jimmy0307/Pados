// SPDX-License-Identifier: AGPL-3.0-only
// A one-time pairing code for another browser of this computer. The server gives one only for the control token, never for
// a paired session: a browser that is signed in must not be able to sign in others by itself. So this form asks for the
// token again, for this one request; it is not kept, and the browser's session is not used.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { controlRequest } from "./control-actions";
import { identityFailure } from "./identity";
import { useT } from "./i18n";
import { message, type Message } from "./i18n/message";
import { useFormatDate } from "./i18n/page-locale";

type PairingCode = { pairing_code: string; expires_at: string };

/** The code is taken off the page when it stops working. */
function useCode(): [PairingCode | null, (code: PairingCode | null) => void] {
  const [code, setCode] = useState<PairingCode | null>(null);
  useEffect(() => {
    if (!code) return undefined;
    const timer = window.setTimeout(() => setCode(null), Math.max(0, Date.parse(code.expires_at) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [code]);
  return [code, setCode];
}

export function PairingCodeForm(): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const [code, setCode] = useCode();
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Message | null>(null);
  async function create(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (busy || !typed) return;
    setBusy(true);
    setFailure(null);
    setCode(null);
    try {
      setCode(await controlRequest<PairingCode>("/identity/v1/pairing-codes", typed, { method: "POST", body: "{}" }));
    } catch (error) {
      setFailure(message((translate) => identityFailure(error, translate)));
    } finally {
      setTyped("");
      setBusy(false);
    }
  }
  return <section className="control-card" aria-labelledby="pair-other-title" data-testid="pairing-code">
    <h2 id="pair-other-title">{t("pairOther.title")}</h2>
    <p className="control-muted">{t("pairOther.help")}</p>
    <form className="control-form" onSubmit={(event) => void create(event)}>
      <label>{t("pairOther.token")}<input className="control-input" type="password" name="pairing-token" autoComplete="off" value={typed} onChange={(event) => setTyped(event.target.value)} /></label>
      <button className="control-button" type="submit" disabled={busy || !typed}>{t(busy ? "pairOther.busy" : "pairOther.create")}</button>
    </form>
    {failure && <p className="control-error" role="alert">{failure.render(t)}</p>}
    {code && <div role="status"><p><code className="pairing-code">{code.pairing_code}</code></p><p>{t("pairOther.use", { time: formatDate(code.expires_at) })}</p></div>}
    <ul className="control-muted">{(["pairOther.limit.once", "pairOther.limit.local", "pairOther.limit.token"] as const).map((key) => <li key={key}>{t(key)}</li>)}</ul>
  </section>;
}
