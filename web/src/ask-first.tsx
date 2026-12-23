// SPDX-License-Identifier: AGPL-3.0-only
// A button that asks before it acts. "No" has the focus first, Escape means no, and the focus goes back to the button.
import { useEffect, useRef, useState, type ReactElement } from "react";

type AskFirstProps = { label: string; question: string; yes: string; no: string; busy?: boolean; onConfirm: () => void };

export function AskFirst({ label, question, yes, no, busy = false, onConfirm }: AskFirstProps): ReactElement {
  const [asking, setAsking] = useState(false);
  const back = useRef(false);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (!asking && back.current) { back.current = false; button.current?.focus(); } }, [asking]);
  const cancel = (): void => { back.current = true; setAsking(false); };
  if (!asking) return <button ref={button} className="control-button" type="button" onClick={() => setAsking(true)}>{label}</button>;
  return <div className="product-waiting" role="alertdialog" aria-label={label} onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); cancel(); } }}>
    <p>{question}</p><div className="product-actions">
      <button className="control-button" type="button" disabled={busy} onClick={onConfirm}>{yes}</button>
      <button className="control-button" type="button" autoFocus onClick={cancel}>{no}</button></div></div>;
}
