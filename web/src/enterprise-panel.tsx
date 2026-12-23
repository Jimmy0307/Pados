// SPDX-License-Identifier: AGPL-3.0-only
import type { ReactElement } from "react";
import { shortId, type EnterpriseVisibility } from "./api";
import { useT } from "./i18n";
import { codeWords, ServerText, StatusLabel, statusText } from "./status-label";

/** Minimal Enterprise extension visibility inside Mission Control (read-only projection). */
export function EnterprisePanel({ enterprise }: { enterprise?: EnterpriseVisibility }): ReactElement | null {
  const t = useT();
  if (!enterprise) return null;
  return <section className="control-card" aria-label={t("enterprise.title")}>
    <div className="control-row"><h2>{t("enterprise.title")}</h2><StatusLabel value={enterprise.status.replace(/^ENTERPRISE_EXTENSION_/, "")} /></div>
    <p className="control-muted">{t("enterprise.note", { core: statusText(t, enterprise.core) })}</p>
    {enterprise.capabilities.map((item) => <div className="control-row" key={item.capability_id}>
      <span>{t("enterprise.capability", { id: item.capability_id, type: item.capability_type, mode: codeWords(t, item.execution_mode), classification: codeWords(t, item.max_classification) })}</span>
      <StatusLabel value={item.health} />
      {item.reason && <small><ServerText value={item.reason} /></small>}
    </div>)}
    <div className="control-row"><strong>{t("enterprise.evidence")}</strong><span>{enterprise.recent_evidence.length}</span></div>
    {enterprise.recent_evidence.slice(0, 5).map((item) => <div className="control-row" key={item.run_id}>
      <span>{t("enterprise.evidence.item", { run: shortId(item.run_id), provider: item.provider_id, execution: codeWords(t, item.execution_class), count: item.source_ids.length, classifications: item.classifications.map((level) => codeWords(t, level)) })}</span>
      <small>{t("enterprise.evidence.limits", { withheld: item.authorization.withheld_count, ceiling: codeWords(t, item.authorization.ceiling) })}</small>
    </div>)}
    <div className="control-row"><strong>{t("enterprise.failures")}</strong><span>{enterprise.authorization_failures.length}</span></div>
    {enterprise.authorization_failures.slice(0, 5).map((item, index) => <div className="control-row" key={`${item.kind}-${index}`}>
      <span><ServerText value={item.kind} /></span><small>{item.run_id ? t("enterprise.run", { run: shortId(item.run_id) }) : item.capability_id || ""} {item.count ? `· ${item.count}` : ""} {item.reason && <ServerText value={item.reason} />}</small>
    </div>)}
  </section>;
}
