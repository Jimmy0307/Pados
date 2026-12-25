// SPDX-License-Identifier: AGPL-3.0-only
// Search over the project's passages. Every result opens its evidence: the exact quotation inside the unit it came
// from, with the anchor (page, lines, cells, JSON path) and the version.
import { useEffect, useRef, useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { useAction } from "./knowledge-action";
import { getEvidence, searchKnowledge, type Evidence, type Hit, type KnowledgeAccess, type KnowledgeStatus, type SearchAnswer } from "./knowledge-api";
import { LevelSelect } from "./knowledge-import";
import { allowedLevels, labelled, quoteParts, warningText } from "./knowledge-view";
import { KeptOriginal, LocalOriginal } from "./local-original";
import { useLoad } from "./product-load";
import { Chip, Empty, Failed, Loading, Section } from "./product-ui";
import type { Classification } from "./providers-api";

type Props = { access: KnowledgeAccess; status: KnowledgeStatus; picked: Hit[]; onPick: (hit: Hit) => void };

export function KnowledgeSearch({ access, status, picked, onPick }: Props): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [query, setQuery] = useState("");
  const [ceiling, setCeiling] = useState<Classification>("RESTRICTED");
  const [answer, setAnswer] = useState<SearchAnswer | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const submit = (): void => { setOpen(null); action.run(async () => setAnswer(await searchKnowledge(access.auth, access.project, query, ceiling))); };
  return <Section title={t("knowledge.search")} testId="knowledge-search">
    <form className="control-form" role="search" aria-label={t("knowledge.search")} onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <label>{t("knowledge.search.query")}<input className="control-input" type="search" required maxLength={500} value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      <LevelSelect label={t("knowledge.search.ceiling")} value={ceiling} options={allowedLevels(status.project_classification)} onChange={setCeiling} />
      <button className="control-button product-primary" type="submit" disabled={action.busy || !query.trim()}>{t("knowledge.search.run")}</button></form>
    {action.busy && <Loading />}
    {Boolean(action.error) && <Failed error={action.error} onRetry={submit} />}
    {answer && !action.busy && <div aria-live="polite">
      <p className="control-muted">{answer.mode === "HYBRID" ? t("knowledge.search.hybrid") : t("knowledge.search.keyword", { reason: labelled("knowledge.meaning.state", answer.semantic_unavailable ?? "NOT_INDEXED", t) })}
        {answer.withheld_documents > 0 && <> {t("knowledge.search.withheld", { count: answer.withheld_documents, level: answer.ceiling })}</>}
        {answer.candidates_truncated && <> {t("knowledge.search.truncated")}</>}
        {answer.question_limited && <> {t("knowledge.search.limited")}</>}</p>
      {!answer.results.length && <Empty messageKey="knowledge.search.none" />}
      <ol className="knowledge-list">{answer.results.map((hit) => <HitRow key={hit.evidence_id} access={access} hit={hit} open={open === hit.evidence_id} picked={picked.some((item) => item.evidence_id === hit.evidence_id)} onPick={() => onPick(hit)}
        onToggle={() => setOpen(open === hit.evidence_id ? null : hit.evidence_id)} />)}</ol></div>}
  </Section>;
}

type HitProps = { access: KnowledgeAccess; hit: Hit; open: boolean; picked: boolean; onPick: () => void; onToggle: () => void };

function HitRow({ access, hit, open, picked, onPick, onToggle }: HitProps): ReactElement {
  const t = useT();
  return <li data-testid="knowledge-hit"><div><strong>{hit.title}</strong>
    <small>{hit.anchor_label}{hit.section ? ` · ${hit.section}` : ""} · {t("knowledge.version.number", { number: hit.version })} · <Chip value={hit.classification} /></small>
    <p className="knowledge-quote">{hit.quote}</p>
    <div className="product-actions"><button className="control-button" type="button" aria-expanded={open} onClick={onToggle}>{t(open ? "knowledge.evidence.close" : "knowledge.evidence.open")}</button>
      <button className="control-button" type="button" aria-pressed={picked} onClick={onPick}>{t(picked ? "knowledge.evidence.picked" : "knowledge.evidence.pick")}</button></div>
    {open && <EvidenceView access={access} id={hit.evidence_id} />}</div></li>;
}

export function EvidenceView({ access, id }: { access: KnowledgeAccess; id: string }): ReactElement {
  const loaded = useLoad(() => getEvidence(access.auth, access.project, id), [access.auth, id], access.onSessionLost);
  if (loaded.loading && !loaded.data) return <Loading />;
  if (loaded.error || !loaded.data) return <Failed error={loaded.error} onRetry={loaded.reload} />;
  return <EvidenceCard access={access} evidence={loaded.data.evidence} />;
}

function EvidenceCard({ access, evidence }: { access: KnowledgeAccess; evidence: Evidence }): ReactElement {
  const t = useT();
  const { before, quote, after } = quoteParts(evidence);
  const mark = useRef<HTMLElement>(null);
  useEffect(() => {  // a long page of text opens at the quotation, without moving the page around it
    const text = mark.current?.parentElement;
    if (text && mark.current) text.scrollTop = Math.max(0, mark.current.offsetTop - text.offsetTop - text.clientHeight / 3);
  }, []);
  const place = { quote, label: evidence.anchor_label, page: evidence.anchor?.kind === "page" ? evidence.anchor.page : undefined };
  return <figure className="knowledge-evidence" data-testid="knowledge-evidence">
    <figcaption><strong>{evidence.title}</strong> · {evidence.file_name} · {evidence.anchor_label} · {t("knowledge.version.number", { number: evidence.version })}
      {!evidence.is_latest_version && <> · {t("knowledge.evidence.older")}</>}</figcaption>
    {evidence.page_notes?.map((note) => <small key={note}>{warningText(note, t)}</small>)}
    <pre tabIndex={0}>{before}<mark ref={mark}>{quote}</mark>{after}</pre>
    {evidence.content_hash && <small>{t("knowledge.hash")} <code>{evidence.content_hash}</code></small>}
    {evidence.original_kept ? <KeptOriginal access={access} document={evidence.document_id} version={evidence.version} name={evidence.file_name} place={place} />
      : evidence.content_hash && <LocalOriginal contentHash={evidence.content_hash} place={place} />}
  </figure>;
}
