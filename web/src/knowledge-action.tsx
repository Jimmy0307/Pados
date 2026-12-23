// SPDX-License-Identifier: AGPL-3.0-only
// One action at a time with its visible failure, and the control token for a single operator-only action. A paired
// browser may not delete or lower a level (SESSION_DENIED); the token typed here is used for that one request and is
// kept in this component's memory only.
import { useState, type ReactElement, type ReactNode } from "react";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { isSessionLost } from "./identity";

export type Action = { busy: boolean; error: unknown; run: (action: () => Promise<unknown>, done?: () => void) => void; clear: () => void };

export function useAction(onSessionLost?: (error: unknown) => void): Action {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = (action: () => Promise<unknown>, done?: () => void): void => {
    setBusy(true);
    setError(null);
    action().then(() => done?.()).catch((caught: unknown) => {
      setError(caught);
      if (isSessionLost(caught)) onSessionLost?.(caught);
    }).finally(() => setBusy(false));
  };
  return { busy, error, run, clear: () => setError(null) };
}

export function OperatorOnly({ auth, label, danger, busy, onConfirm, children }: { auth: ControlAuth; label: string; danger?: boolean; busy: boolean; onConfirm: (auth: ControlAuth) => void; children?: ReactNode }): ReactElement {
  const t = useT();
  const [typed, setTyped] = useState("");
  const operator = isOperatorAuth(auth);
  return <form className="knowledge-operator" aria-label={label} onSubmit={(event) => { event.preventDefault(); onConfirm(operator ? auth : typed.trim()); setTyped(""); }}>
    {children}
    {!operator && <label>{t("knowledge.operatorOnly")}<input className="control-input" type="password" autoComplete="off" value={typed} onChange={(event) => setTyped(event.target.value)} /></label>}
    <button className={`control-button${danger ? " knowledge-danger" : ""}`} type="submit" disabled={busy || (!operator && !typed.trim())}>{label}</button>
  </form>;
}
