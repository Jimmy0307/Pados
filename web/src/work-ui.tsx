// SPDX-License-Identifier: AGPL-3.0-only
// Shared pieces of the work pages: a refusal with the server's detail, a project chooser, one action at a time, and the
// note shown when what is being edited changed on the server.
import { useCallback, useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { HttpError } from "./http";
import { hasMessage, useT, type MessageKey, type Translate } from "./i18n";
import { isSessionLost } from "./identity";
import type { ProductProject } from "./product-api";
import { Failed } from "./product-ui";

export type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };

/** The part after "CODE: " (task names, a limit), which the server adds to some refusals. */
export function refusalDetail(error: unknown): string {
  const body = error instanceof HttpError ? error.detail : null;
  const text = typeof body === "string" ? body : typeof body === "object" && body !== null && "detail" in body && typeof body.detail === "string" ? body.detail : "";
  const found = /^[A-Z][A-Z0-9_]+: (.+)$/s.exec(text);
  return found ? found[1].slice(0, 500) : "";
}

export function WorkFailed({ error, onRetry }: { error: unknown; onRetry?: () => void }): ReactElement {
  const detail = refusalDetail(error);
  return <><Failed error={error} onRetry={onRetry} />{detail && <p className="work-refusal" data-testid="refusal-detail">{detail}</p>}</>;
}

/** The message ``prefix.VALUE`` when there is one, else the value itself: an unknown server code is shown, not hidden. */
export function codeText(t: Translate, prefix: string, value: string): string {
  const key = `${prefix}.${value}`;
  return hasMessage(key) ? t(key) : value;
}

/** ``CODE: detail`` of a plan preview in words. */
export function refusalText(t: Translate, refusal: string): string {
  const [code, ...rest] = refusal.split(": ");
  return [codeText(t, "error", code), rest.join(": ")].filter(Boolean).join(" ");
}

export type Action = { busy: boolean; error: unknown; run: (work: () => Promise<void>) => Promise<boolean>; clear: () => void };

/** One change at a time; answers whether it went through, so a form can keep its text when it did not. */
export function useAction(onSessionLost?: (error: unknown) => void): Action {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = useCallback(async (work: () => Promise<void>): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      await work();
      return true;
    } catch (failure: unknown) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
      return false;
    } finally {
      setBusy(false);
    }
  }, [onSessionLost]);
  return { busy, error, run, clear: () => setError(null) };
}

type ProjectSelectProps = { projects: readonly ProductProject[]; value: string | null; onChange: (projectId: string) => void };

export function ProjectSelect({ projects, value, onChange }: ProjectSelectProps): ReactElement {
  const t = useT();
  return <label className="work-field work-project">{t("map.project")}
    <select className="control-input" name="work-project" value={value ?? ""} onChange={(event) => onChange(event.target.value)}>
      {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>;
}

type PageTitleProps = { title: MessageKey; detail: MessageKey; onRefresh?: () => void };

export function PageTitle({ title, detail, onRefresh }: PageTitleProps): ReactElement {
  const t = useT();
  return <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t(title)}</h1><p>{t(detail)}</p></div>
    {onRefresh && <button className="control-button" type="button" onClick={onRefresh}>{t("map.refresh")}</button>}</div>;
}

type StaleNoteProps = { current: string; onTake: () => void; onKeep: () => void };

/** Someone else saved while this form was open: nothing is overwritten until the person chooses. */
export function StaleNote({ current, onTake, onKeep }: StaleNoteProps): ReactElement {
  const t = useT();
  return <div className="product-state product-state-blocked" role="alert" data-testid="stale-note"><strong>{t("work.stale.title")}</strong>
    <span>{t("work.stale.detail")}</span><pre className="product-pre">{current}</pre>
    <div className="product-actions"><button className="control-button" type="button" onClick={onTake}>{t("work.stale.take")}</button>
      <button className="control-button" type="button" onClick={onKeep}>{t("work.stale.keep")}</button></div></div>;
}

type FieldProps = { label: string; name: string; value: string; onChange: (value: string) => void; rows?: number; hint?: string; maxLength?: number };

export function Field({ label, name, value, onChange, rows, hint, maxLength }: FieldProps): ReactElement {
  return <label className="work-field">{label}
    {rows ? <textarea className="control-input" name={name} rows={rows} value={value} onChange={(event) => onChange(event.target.value)} />
      : <input className="control-input" name={name} value={value} maxLength={maxLength} onChange={(event) => onChange(event.target.value)} />}
    {hint && <small className="control-muted">{hint}</small>}</label>;
}
