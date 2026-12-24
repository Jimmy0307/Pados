// SPDX-License-Identifier: AGPL-3.0-only
import type { ReactElement } from "react";
import { shortId, type ComputeNodesVisibility } from "./api";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { checkedState, codeWords, ServerText, StatusLabel, statusText } from "./status-label";

/** Minimal registered-node view inside Mission Control (no fleet management). */
export function ComputeNodesPanel({ computeNodes }: { computeNodes?: ComputeNodesVisibility }): ReactElement | null {
  const t = useT();
  const formatDate = useFormatDate();
  if (!computeNodes || computeNodes.nodes.length === 0) return null;
  return <section className="control-card" aria-label={t("nodes.title")}>
    <div className="control-row"><h2>{t("nodes.title")}</h2><span>{computeNodes.nodes.length}</span></div>
    <p className="control-muted">{t("nodes.note")}</p>
    {computeNodes.nodes.map((node) => <div key={node.node_id}>
      <div className="control-row">
        <strong>{node.node_name || node.node_id}</strong>
        <StatusLabel value={checkedState(node)} />{node.stale && <> <StatusLabel value="STALE" /></>}
        {!node.authorized && <StatusLabel value="UNAUTHORIZED" />}
      </div>
      <div className="control-row"><span>{node.platform || "—"} {node.architecture || ""} · {codeWords(t, node.execution_class)} · {node.capabilities.join(", ") || t("nodes.noCapabilities")}</span>
        <small>{t("nodes.load", { load: node.current_load
          ? t("nodes.load.value", { running: node.current_load.running, max: node.current_load.max_concurrent_jobs, queued: node.current_load.queued }) : "—" })}</small></div>
      <div className="control-row"><span>{t("nodes.models", { models: node.models.map((m) => `${m.model_id} (${statusText(t, m.availability)})`).join(", ") || t("nodes.models.none") })}</span></div>
      <div className="control-row"><small>{t("nodes.lastCheck", { time: formatDate(node.last_successful_check || undefined) })}</small>
        <small>{node.last_execution ? t("nodes.lastRun", { run: shortId(node.last_execution.run_id), status: statusText(t, node.last_execution.status) }) : t("nodes.noRuns")}</small></div>
      {node.reason && <div className="control-row"><small><ServerText value={node.reason} /></small></div>}
    </div>)}
  </section>;
}
