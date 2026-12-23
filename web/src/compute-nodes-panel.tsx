// SPDX-License-Identifier: AGPL-3.0-only
import type { ReactElement } from "react";
import { shortId, type ComputeNodesVisibility } from "./api";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";

function Tag({ status }: { status: string }): ReactElement {
  return <span className={`control-status control-status-${status.toLowerCase()}`}>{status}</span>;
}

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
        <Tag status={node.stale ? `${node.state} (STALE)` : node.state} />
        {!node.authorized && <Tag status="UNAUTHORIZED" />}
      </div>
      <div className="control-row"><span>{node.platform || "—"} {node.architecture || ""} · {node.execution_class} · {node.capabilities.join(", ") || t("nodes.noCapabilities")}</span>
        <small>{t("nodes.load", { load: node.current_load
          ? t("nodes.load.value", { running: node.current_load.running, max: node.current_load.max_concurrent_jobs, queued: node.current_load.queued }) : "—" })}</small></div>
      <div className="control-row"><span>{t("nodes.models", { models: node.models.map((m) => `${m.model_id} (${m.availability})`).join(", ") || t("nodes.models.none") })}</span></div>
      <div className="control-row"><small>{t("nodes.lastCheck", { time: formatDate(node.last_successful_check || undefined) })}</small>
        <small>{node.last_execution ? t("nodes.lastRun", { run: shortId(node.last_execution.run_id), status: node.last_execution.status }) : t("nodes.noRuns")}</small></div>
      {node.reason && <div className="control-row"><small>{node.reason}</small></div>}
    </div>)}
  </section>;
}
