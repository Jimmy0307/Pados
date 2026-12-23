// SPDX-License-Identifier: AGPL-3.0-only
// Relationships between the project's documents. A proposal from a signal is shown as a proposal until a person
// confirms or rejects it; a relationship a person writes is recorded as that person's statement.
import { useState, type ReactElement } from "react";
import { formatDate } from "./api";
import { useT } from "./i18n";
import { OperatorOnly, useAction } from "./knowledge-action";
import { createRelationship, listDocuments, listRelationships, proposeRelationships, relationshipAction, type Hit, type KnowledgeAccess, type KnowledgeDocument, type Relationship, type RelationshipType } from "./knowledge-api";
import { EvidenceView } from "./knowledge-search";
import { labelled } from "./knowledge-view";
import { useLoad } from "./product-load";
import { Completed, Empty, Failed, Loading, Section } from "./product-ui";

const TYPES: RelationshipType[] = ["RELATED", "CITES", "SUPPORTS", "CONTRADICTS", "SAME_WORK", "DUPLICATE_OF", "SUPERSEDES"];

type Props = { access: KnowledgeAccess; picked: Hit[]; changes: number; onChanged: () => void };

export function KnowledgeRelationships({ access, picked, changes, onChanged }: Props): ReactElement {
  const t = useT();
  const deps = [access.auth, access.project, changes];
  const list = useLoad(() => listRelationships(access.auth, access.project), deps, access.onSessionLost);
  const documents = useLoad(() => listDocuments(access.auth, access.project, false, 0, 100), deps, access.onSessionLost);
  const action = useAction(access.onSessionLost);
  const [found, setFound] = useState<number | null>(null);
  const propose = (): void => { setFound(null); action.run(async () => setFound((await proposeRelationships(access.auth, access.project)).created), onChanged); };
  return <Section title={t("knowledge.relationships")} testId="knowledge-relationships">
    <p className="control-muted">{t("knowledge.relationships.help")}</p>
    <button className="control-button" type="button" disabled={action.busy} onClick={propose}>{t("knowledge.relationships.propose")}</button>
    {found !== null && <Completed message={t("knowledge.relationships.proposed", { count: found })} />}
    {Boolean(action.error) && <Failed error={action.error} onRetry={propose} />}
    {list.loading && !list.data && <Loading />}
    {Boolean(list.error) && <Failed error={list.error} onRetry={list.reload} />}
    {list.data && !list.data.relationships.length && <Empty messageKey="knowledge.relationships.none" />}
    <ul className="knowledge-list">{list.data?.relationships.map((item) => <RelationshipRow key={item.id} access={access} item={item} onChanged={onChanged} />)}</ul>
    {documents.data && documents.data.documents.length > 1 && <RelationshipForm access={access} documents={documents.data.documents} picked={picked} onCreated={onChanged} />}
  </Section>;
}

function RelationshipRow({ access, item, onChanged }: { access: KnowledgeAccess; item: Relationship; onChanged: () => void }): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [shown, setShown] = useState<string | null>(null);
  const act = (verb: "confirm" | "reject"): void => action.run(() => relationshipAction(access.auth, access.project, item.id, verb), onChanged);
  return <li data-testid="knowledge-relationship" data-status={item.status}><div>
    <strong>{item.left.title} → {labelled("knowledge.relation", item.type, t)} → {item.right.title}</strong>
    <span className={`control-status control-status-${item.status === "CONFIRMED" ? "ok" : item.status === "PROPOSED" ? "warning" : "unknown"}`}>{labelled("knowledge.relation.status", item.status, t)}</span>
    <small>{item.signal ? t("knowledge.relation.signal", { signal: labelled("knowledge.signal", item.signal, t) }) : t("knowledge.relation.by", { by: item.created_by, at: formatDate(item.created_at) })}
      {item.decided_by && item.signal && <> · {t("knowledge.relation.decided", { by: item.decided_by, at: formatDate(item.decided_at ?? undefined) })}</>}</small>
    {item.note && <p>{item.note}</p>}
    <div className="product-actions">{item.evidence.map((reference, index) => <button className="control-button" type="button" key={reference.evidence_id} aria-expanded={shown === reference.evidence_id} onClick={() => setShown(shown === reference.evidence_id ? null : reference.evidence_id)}>{t("knowledge.evidence.number", { number: index + 1 })}</button>)}
      {item.status === "PROPOSED" && <><button className="control-button product-primary" type="button" disabled={action.busy} onClick={() => act("confirm")}>{t("knowledge.relation.confirm")}</button>
        <button className="control-button" type="button" disabled={action.busy} onClick={() => act("reject")}>{t("knowledge.relation.reject")}</button></>}</div>
    {shown && <EvidenceView access={access} id={shown} />}
    <details><summary>{t("knowledge.relation.delete")}</summary><OperatorOnly auth={access.auth} label={t("knowledge.relation.deleteConfirm")} danger busy={action.busy}
      onConfirm={(auth) => action.run(() => relationshipAction(auth, access.project, item.id, "delete"), onChanged)} /></details>
    {Boolean(action.error) && <Failed error={action.error} />}
  </div></li>;
}

type FormProps = { access: KnowledgeAccess; documents: KnowledgeDocument[]; picked: Hit[]; onCreated: () => void };

function RelationshipForm({ access, documents, picked, onCreated }: FormProps): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const [type, setType] = useState<RelationshipType>("RELATED");
  const [note, setNote] = useState("");
  const evidence = picked.filter((hit) => hit.document_id === left || hit.document_id === right);
  const submit = (): void => action.run(() => createRelationship(access.auth, access.project, { left_document_id: left, right_document_id: right, type, note, evidence_ids: evidence.map((hit) => hit.evidence_id) }),
    () => { setNote(""); onCreated(); });
  const choose = (label: string, value: string, change: (value: string) => void): ReactElement => <label>{label}<select className="control-input" required value={value} onChange={(event) => change(event.target.value)}>
    <option value="">{t("knowledge.relation.choose")}</option>{documents.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>;
  return <details><summary>{t("knowledge.relation.new")}</summary>
    <form className="control-form" aria-label={t("knowledge.relation.new")} onSubmit={(event) => { event.preventDefault(); submit(); }}>
      {choose(t("knowledge.relation.left"), left, setLeft)}
      <label>{t("knowledge.relation.type")}<select className="control-input" value={type} onChange={(event) => setType(event.target.value as RelationshipType)}>{TYPES.map((item) => <option key={item} value={item}>{labelled("knowledge.relation", item, t)}</option>)}</select></label>
      {choose(t("knowledge.relation.right"), right, setRight)}
      <div><span>{t("knowledge.relation.evidence", { count: evidence.length })}</span><ul>{evidence.map((hit) => <li key={hit.evidence_id}>{hit.title} · {hit.anchor_label}</li>)}</ul></div>
      <label>{t("knowledge.relation.note")}<textarea className="control-input" rows={2} maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} /></label>
      <button className="control-button" type="submit" disabled={action.busy || !left || !right || left === right}>{t("knowledge.relation.create")}</button>
      {Boolean(action.error) && <Failed error={action.error} />}
    </form></details>;
}
