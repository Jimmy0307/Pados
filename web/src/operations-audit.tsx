// SPDX-License-Identifier: AGPL-3.0-only
// The identity audit section of the Operations page: newest first, with filters the server applies.
import { useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { AUDIT_EVENT_TYPES, AUDIT_OUTCOMES, identityAudit, NO_FILTER, type AuditFilter, type AuditPage } from "./operations";
import { Answer, Status, type SectionProps } from "./operations-parts";
import { useLoad } from "./product-load";
import { Section } from "./product-ui";
import { formatBytes } from "./resources";
import { EventName, eventText, ServerText, statusText } from "./status-label";

export function AuditSection({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const [filter, setFilter] = useState<AuditFilter>(NO_FILTER);
  const [before, setBefore] = useState<number | null>(null);
  const loaded = useLoad(() => identityAudit(auth, filter, before), [auth, filter, before], onSessionLost);
  const change = (part: Partial<AuditFilter>): void => { setFilter((current) => ({ ...current, ...part })); setBefore(null); };
  const next = loaded.data?.next_before ?? null;
  return <Section title={t("ops.audit")} testId="ops-audit">
    <Filters filter={filter} onChange={change} />
    <Answer loaded={loaded}>{(page) => <AuditView page={page} />}</Answer>
    <div className="product-actions">
      {before !== null && <button className="control-button" type="button" onClick={() => setBefore(null)}>{t("ops.audit.newest")}</button>}
      {next !== null && <button className="control-button" type="button" disabled={loaded.loading} onClick={() => setBefore(next)}>{t("ops.audit.older")}</button>}
    </div>
  </Section>;
}

function Filters({ filter, onChange }: { filter: AuditFilter; onChange: (part: Partial<AuditFilter>) => void }): ReactElement {
  const t = useT();
  const [subject, setSubject] = useState(filter.subject);
  return <form className="ops-filters" onSubmit={(event) => { event.preventDefault(); onChange({ subject }); }}>
    <label>{t("ops.audit.type")}<select className="control-input" name="audit-type" value={filter.eventType} onChange={(event) => onChange({ eventType: event.target.value })}>
      <option value="">{t("ops.audit.all")}</option>{AUDIT_EVENT_TYPES.map((name) => <option key={name} value={name}>{eventText(t, name)}</option>)}</select></label>
    <label>{t("ops.audit.outcome")}<select className="control-input" name="audit-outcome" value={filter.outcome} onChange={(event) => onChange({ outcome: event.target.value })}>
      <option value="">{t("ops.audit.all")}</option>{AUDIT_OUTCOMES.map((name) => <option key={name} value={name}>{statusText(t, name)}</option>)}</select></label>
    <label>{t("ops.audit.since")}<input className="control-input" type="date" name="audit-since" value={filter.since} onChange={(event) => onChange({ since: event.target.value })} /></label>
    <label>{t("ops.audit.subject")}<input className="control-input" name="audit-subject" maxLength={128} value={subject}
      onChange={(event) => setSubject(event.target.value)} onBlur={() => { if (subject !== filter.subject) onChange({ subject }); }} /></label>
  </form>;
}

export function AuditView({ page }: { page: AuditPage }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  if (!page.available) return <p className="res-unknown-note" role="status">{t("ops.audit.away", { size: formatBytes(page.waiting_bytes) })}</p>;
  if (page.events.length === 0) return <p className="product-empty">{t("ops.audit.none")}</p>;
  return <div className="control-table-wrap" tabIndex={0}><table className="control-table"><thead><tr><th>{t("ops.audit.time")}</th><th>{t("ops.audit.type")}</th><th>{t("ops.audit.outcome")}</th><th>{t("ops.audit.subject")}</th><th>{t("ops.audit.reason")}</th></tr></thead>
    <tbody>{page.events.map((event) => <tr key={event.seq}><td>{formatDate(event.occurred_at)}</td><td><EventName value={event.event_type} /><small><ServerText value={event.surface} /></small></td><td><Status value={event.outcome} /></td>
      <td>{event.subject_id || "—"}{event.provider_id && <small>{event.provider_id}</small>}</td><td>{event.reason ? <ServerText value={event.reason} /> : "—"}{event.occurrences > 1 && <small>{t("ops.audit.times", { count: event.occurrences })}</small>}</td></tr>)}</tbody></table></div>;
}
