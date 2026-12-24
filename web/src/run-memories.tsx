// SPDX-License-Identifier: AGPL-3.0-only
// The memories the model of a run was given, and the memory candidate of its accepted result. This page confirms nothing.
import { type ReactElement } from "react";
import { controlRequest } from "./control-actions";
import { useT } from "./i18n";
import { memoryWay, type MemoryWay } from "./memory-meaning";
import { useLoad } from "./product-load";
import { Section } from "./product-ui";
import { routeHash } from "./router";
import { WorkFailed, type Access } from "./work-ui";

type MemoryOffer = { memory_id: string; title: string; content_summary: string; evidence_ref: string | null; result_ref: string | null; authority_state: string };
type RunMemoriesData = { project_id: string; used: Array<{ step: string; iteration: number; search: MemoryWay | null; memories: Array<{ title: string; memory_id: string | null; by: "WORDS" | "MEANING" }> }>; offered: MemoryOffer | null };

type RunMemoriesProps = Access & { loopId: string; version: string | null };

export function RunMemories({ auth, onSessionLost, loopId, version }: RunMemoriesProps): ReactElement | null {
  const t = useT();
  const loaded = useLoad(() => controlRequest<RunMemoriesData>(`/control/loops/${encodeURIComponent(loopId)}/memories`, auth), [auth, loopId, version], onSessionLost);
  if (loaded.error) return <WorkFailed error={loaded.error} onRetry={loaded.reload} />;
  const data = loaded.data;
  if (!data?.project_id || !Array.isArray(data.used)) return null;  // an answer without the two parts shows nothing
  return <>
    {data.offered && <Offer offer={data.offered} projectId={data.project_id} />}
    {data.used.length > 0 && <Section title={t("runMemory.used")} testId="run-memories">{data.used.map((step) => <div key={step.iteration}><h3>{t("runMemory.step", { step: step.step })}</h3>
      <ul className="map-plain">{step.memories.map((memory, index) => <li key={index}>{memory.title} <small className="control-muted">({t(`search.text.by.${memory.by}`)})</small></li>)}</ul>
      {step.search && <p className="control-muted" data-testid="run-memory-way">{memoryWay(t, step.search)}</p>}</div>)}
      <p><a href={routeHash({ page: "memory", project: data.project_id })}>{t("nav.memory")}</a></p></Section>}
  </>;
}

function Offer({ offer, projectId }: { offer: MemoryOffer; projectId: string }): ReactElement {
  const t = useT();
  const open = offer.authority_state === "CANDIDATE";
  return <Section title={t("runMemory.offer")} testId="memory-offer"><p>{t(open ? "runMemory.offerDetail" : offer.authority_state === "CONFIRMED" ? "runMemory.confirmed" : "runMemory.closed")}</p>
    <p><strong>{offer.title}</strong></p><p className="factory-text">{offer.content_summary}</p>
    <p className="control-muted">{t("runMemory.evidence")}: {[offer.evidence_ref, offer.result_ref].filter(Boolean).map((ref) => <code key={ref} className="factory-text">{ref} </code>)}</p>
    <div className="product-actions"><a className={`control-button${open ? " product-primary" : ""}`} href={routeHash({ page: "memory", project: projectId })}>{t(open ? "runMemory.review" : "nav.memory")}</a></div></Section>;
}
