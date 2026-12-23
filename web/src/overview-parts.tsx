// SPDX-License-Identifier: AGPL-3.0-only
// What the read-only overview pages share: one read of the local /api, a page heading, the three non-data states, and a
// search box that stays in place (and keeps the focus) while its answer is loading.
import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import { apiFailureText, getJson } from "./api";
import { useT } from "./i18n";
import { useResource } from "./useResource";

export type JsonRead<T> = { data: T | null; loading: boolean; error: string | null };

export function useJson<T>(path: string): JsonRead<T> {
  const resource = useResource<T>(path, () => getJson<T>(path));
  const t = useT();
  return { ...resource, error: resource.error ? apiFailureText(resource.error, t) : null };
}

const SEARCH_DELAY_MS = 250;

/** The value once it has stopped changing, so that a word typed quickly is one request. */
export function useSettled(value: string): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), SEARCH_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [value]);
  return settled;
}

/** The last answer that arrived, shown (marked busy) until the next one is there. */
export function useLastData<T>(read: JsonRead<T>): T | null {
  const [last, setLast] = useState<T | null>(null);
  useEffect(() => { if (read.data) setLast(read.data); }, [read.data]);
  return read.data ?? last;
}

export function StatePanel({ loading, error, empty }: { loading: boolean; error: string | null; empty?: string }): ReactElement {
  const t = useT();
  if (loading) return <div className="control-state" role="status">{t("ctl.loading")}</div>;
  if (error) return <div className="control-state control-error" role="alert"><strong>{t("ctl.unavailable")}</strong><span>{error}</span></div>;
  return <div className="control-state">{empty ?? t("ctl.noRecords")}</div>;
}

export function Header({ title, detail, children }: { title: string; detail: string; children?: ReactNode }): ReactElement {
  const t = useT();
  return <div className="control-heading"><div><span className="control-eyebrow">{t("ctl.eyebrow")}</span><h1>{title}</h1><p>{detail}</p></div>{children}</div>;
}

export function Metric({ label, value }: { label: string; value: ReactElement | string | number }): ReactElement {
  return <div className="control-metric"><span>{label}</span><strong>{value}</strong></div>;
}

type SearchCardProps = { label: string; placeholder: string; query: string; onQuery: (query: string) => void; read: JsonRead<unknown>; children: ReactNode };

export function SearchCard({ label, placeholder, query, onQuery, read, children }: SearchCardProps): ReactElement {
  return <section className="control-card">
    <div role="search"><input className="control-input" type="search" aria-label={label} placeholder={placeholder} value={query} onChange={(event) => onQuery(event.target.value)} /></div>
    {read.error ? <StatePanel loading={false} error={read.error} /> : <div aria-busy={read.loading}>{children}</div>}
  </section>;
}

export function Table({ columns, label, children }: { columns: readonly string[]; label: string; children: ReactNode }): ReactElement {
  return <div className="control-table-wrap" role="region" aria-label={label} tabIndex={0}><table className="control-table"><thead><tr>{columns.map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}

export function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
