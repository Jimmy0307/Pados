// SPDX-License-Identifier: AGPL-3.0-only
// The project's documents: list, versions with provenance, this project's own title, tags, notes and level, a new
// version, reindex, and removal with a preview of exactly what goes.
import { useState, type ReactElement } from "react";
import { formatDate } from "./api";
import { useT } from "./i18n";
import { OperatorOnly, useAction } from "./knowledge-action";
import { classifyDocument, getDocument, listDocuments, previewRemoval, reindex, removeDocument, saveMetadata, type KnowledgeAccess, type KnowledgeDocument, type KnowledgeStatus, type RemovalPreview, type Version } from "./knowledge-api";
import { ImportForm, LevelSelect } from "./knowledge-import";
import { allowedLevels, isLower, labelled, parseTags, warningText } from "./knowledge-view";
import { setReview } from "./knowledge-library-api";
import { KeptOriginal, LocalOriginal } from "./local-original";
import { useLoad } from "./product-load";
import { Chip, Empty, Failed, Loading, Section } from "./product-ui";
import { formatBytes } from "./resources";

type Props = { access: KnowledgeAccess; status: KnowledgeStatus; changes: number; onChanged: () => void; document?: string | null; onDocument?: (document: string | null) => void };

export function KnowledgeDocuments({ access, status, changes, onChanged, document = null, onDocument }: Props): ReactElement {
  const t = useT();
  const [archived, setArchived] = useState(false);
  const [offset, setOffset] = useState(0);
  const [open, setOpened] = useState<string | null>(document);
  const setOpen = (id: string | null): void => { setOpened(id); onDocument?.(id); };
  const [words, setWords] = useState("");
  const [title, setTitle] = useState("");
  const [reviewDue, setReviewDue] = useState(false);
  const list = useLoad(() => listDocuments(access.auth, access.project, archived, offset, 50, undefined, { title, reviewDue }), [access.auth, access.project, archived, offset, title, reviewDue, changes], access.onSessionLost);
  const filter = (change: () => void): void => { change(); setOffset(0); setOpen(null); };
  const { documents = [], total = 0, limit = 50 } = list.data ?? {};
  return <Section title={t("knowledge.documents")} testId="knowledge-documents">
    <form className="ops-filters" role="search" aria-label={t("library.find")} onSubmit={(event) => { event.preventDefault(); filter(() => setTitle(words.trim())); }}>
      <label>{t("library.find.title")}<input className="control-input" type="search" name="document-title" maxLength={200} value={words} onChange={(event) => { setWords(event.target.value); if (!event.target.value && title) filter(() => setTitle("")); }} /></label>
      <button className="control-button" type="submit">{t("library.find")}</button></form>
    <label className="knowledge-check"><input type="checkbox" checked={reviewDue} onChange={(event) => filter(() => setReviewDue(event.target.checked))} /> {t("library.review.due")}</label>
    <label className="knowledge-check"><input type="checkbox" checked={archived} onChange={(event) => filter(() => setArchived(event.target.checked))} /> {t("knowledge.documents.archived")}</label>
    {list.loading && !list.data && <Loading />}
    {Boolean(list.error) && <Failed error={list.error} onRetry={list.reload} />}
    {list.data && !documents.length && <Empty messageKey={title || reviewDue ? "library.find.none" : "knowledge.documents.none"} />}
    <ul className="knowledge-list">{documents.map((item) => <li key={item.id} className="knowledge-document">
      <button className="knowledge-title" type="button" aria-expanded={open === item.id} onClick={() => setOpen(open === item.id ? null : item.id)}>
        <strong>{item.title}</strong>
        <small>{item.latest_version ? `${item.latest_version.format} · ${t("knowledge.version.count", { count: item.version_count })} · ` : ""}{formatDate(item.updated_at)}</small></button>
      <span><Chip value={item.classification} />{item.tags.map((tag) => <span className="product-badge" key={tag}>{tag}</span>)}{item.review_on && <span className="product-badge">{t("library.review.on", { day: item.review_on })}</span>}</span>
      {open === item.id && <DocumentDetail access={access} status={status} id={item.id} changes={changes} onChanged={onChanged} onRemoved={() => { setOpen(null); onChanged(); }} />}
    </li>)}</ul>
    {total > limit && <div className="product-actions">
      <button className="control-button" type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>{t("knowledge.page.previous")}</button>
      <span>{t("knowledge.page.of", { from: offset + 1, to: Math.min(offset + limit, total), total })}</span>
      <button className="control-button" type="button" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>{t("knowledge.page.next")}</button></div>}
  </Section>;
}

type DetailProps = { access: KnowledgeAccess; status: KnowledgeStatus; id: string; changes: number; onChanged: () => void; onRemoved: () => void };

function DocumentDetail({ access, status, id, changes, onChanged, onRemoved }: DetailProps): ReactElement {
  const t = useT();
  const detail = useLoad(() => getDocument(access.auth, access.project, id), [access.auth, id, changes], access.onSessionLost);
  const action = useAction(access.onSessionLost);
  if (detail.loading && !detail.data) return <Loading />;
  if (detail.error || !detail.data) return <Failed error={detail.error} onRetry={detail.reload} />;
  const document = detail.data.document;
  return <div className="knowledge-detail">
    <h3>{t("knowledge.versions")}</h3>
    <ul className="knowledge-list">{(document.versions ?? []).map((version) => <VersionRow key={version.id} access={access} document={id} version={version} />)}</ul>
    <details><summary>{t("knowledge.version.new")}</summary><ImportForm access={access} status={status} documentId={id} onStarted={onChanged} /></details>
    <button className="control-button" type="button" disabled={action.busy} onClick={() => action.run(() => reindex(access.auth, access.project, id), onChanged)}>{t("knowledge.reindex.document")}</button>
    {Boolean(action.error) && <Failed error={action.error} />}
    <MetadataForm key={document.updated_at} access={access} document={document} onSaved={onChanged} />
    <ReviewForm key={document.review_on ?? "none"} access={access} document={document} onSaved={onChanged} />
    <LevelForm key={document.classification} access={access} status={status} document={document} onSaved={onChanged} />
    <Removal access={access} document={document} onRemoved={onRemoved} />
  </div>;
}

function VersionRow({ access, document, version }: { access: KnowledgeAccess; document: string; version: Version }): ReactElement {
  const t = useT();
  return <li data-testid="knowledge-version"><div>
    <strong>{t("knowledge.version.number", { number: version.ordinal })} · {version.file_name}</strong>
    <small>{version.format} · {formatBytes(version.size_bytes)} · {t("knowledge.version.imported", { at: formatDate(version.imported_at), by: version.imported_by })}</small>
    <small>{version.text_status === "READY" ? t("knowledge.version.index", { units: version.units, embedded: version.embedded_chunks, chunks: version.chunks }) : t("knowledge.version.noText")}</small>
    <small>{t("knowledge.version.parser", { parser: version.parser_version })} · {labelled("knowledge.scan", version.malware_scan, t)}</small>
    {version.content_hash && <small>{t("knowledge.hash")} <code>{version.content_hash}</code></small>}
    {version.original_kept ? <KeptOriginal access={access} document={document} version={version.ordinal} name={version.file_name} />
      : version.content_hash && <LocalOriginal contentHash={version.content_hash} />}
    {version.warnings.map((warning) => <small key={warning}>{warningText(warning, t)}</small>)}
  </div></li>;
}

function MetadataForm({ access, document, onSaved }: { access: KnowledgeAccess; document: KnowledgeDocument; onSaved: () => void }): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [title, setTitle] = useState(document.title_override ?? "");
  const [tags, setTags] = useState(document.tags.join(", "));
  const [notes, setNotes] = useState(document.notes);
  const save = (archived: boolean): void => action.run(() => saveMetadata(access.auth, access.project, document.id, { title: title.trim() || null, tags: parseTags(tags), notes, archived }), onSaved);
  const archived = document.status === "ARCHIVED";
  return <form className="control-form" aria-label={t("knowledge.metadata")} onSubmit={(event) => { event.preventDefault(); save(archived); }}>
    <h3>{t("knowledge.metadata")}</h3><p className="control-muted">{t("knowledge.metadata.help")}</p>
    <label>{t("knowledge.metadata.title")}<input className="control-input" value={title} maxLength={500} placeholder={document.original_title} onChange={(event) => setTitle(event.target.value)} /></label>
    <label>{t("knowledge.metadata.tags")}<input className="control-input" value={tags} onChange={(event) => setTags(event.target.value)} /></label>
    <label>{t("knowledge.metadata.notes")}<textarea className="control-input" rows={3} maxLength={10000} value={notes} onChange={(event) => setNotes(event.target.value)} /></label>
    <div className="product-actions"><button className="control-button" type="submit" disabled={action.busy}>{t("knowledge.metadata.save")}</button>
      <button className="control-button" type="button" disabled={action.busy} onClick={() => save(!archived)}>{t(archived ? "knowledge.unarchive" : "knowledge.archive")}</button></div>
    {Boolean(action.error) && <Failed error={action.error} />}
  </form>;
}

function ReviewForm({ access, document, onSaved }: { access: KnowledgeAccess; document: KnowledgeDocument; onSaved: () => void }): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [day, setDay] = useState(document.review_on ?? "");
  const save = (value: string | null): void => action.run(() => setReview(access.auth, access.project, document.id, value), onSaved);
  return <form className="control-form" aria-label={t("library.review")} onSubmit={(event) => { event.preventDefault(); save(day || null); }}>
    <label>{t("library.review")}<input className="control-input" type="date" value={day} onChange={(event) => setDay(event.target.value)} /></label>
    <p className="control-muted">{t("library.review.help")}</p>
    <div className="product-actions"><button className="control-button" type="submit" disabled={action.busy || day === (document.review_on ?? "")}>{t("library.review.save")}</button>
      {document.review_on && <button className="control-button" type="button" disabled={action.busy} onClick={() => save(null)}>{t("library.review.clear")}</button>}</div>
    {Boolean(action.error) && <Failed error={action.error} />}
  </form>;
}

function LevelForm({ access, status, document, onSaved }: { access: KnowledgeAccess; status: KnowledgeStatus; document: KnowledgeDocument; onSaved: () => void }): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [level, setLevel] = useState(document.classification);
  return <details><summary>{t("knowledge.level.change")}</summary>
    <OperatorOnly auth={access.auth} label={t("knowledge.level.save")} busy={action.busy || level === document.classification}
      onConfirm={(auth) => action.run(() => classifyDocument(auth, access.project, document.id, level), onSaved)}>
      <LevelSelect label={t("knowledge.level")} value={level} options={allowedLevels(status.project_classification)} onChange={setLevel} />
      {isLower(level, document.classification) && <p className="control-error" role="alert">{t("knowledge.level.lowering")}</p>}
    </OperatorOnly>
    {Boolean(action.error) && <Failed error={action.error} />}
  </details>;
}

function Removal({ access, document, onRemoved }: { access: KnowledgeAccess; document: KnowledgeDocument; onRemoved: () => void }): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [preview, setPreview] = useState<RemovalPreview | null>(null);
  const load = (): void => action.run(async () => setPreview((await previewRemoval(access.auth, access.project, document.id)).preview));
  return <div className="knowledge-removal">
    {!preview && <button className="control-button" type="button" disabled={action.busy} onClick={load}>{t("knowledge.remove.preview")}</button>}
    {preview && <div className="product-state product-state-blocked" data-testid="removal-preview"><strong>{t("knowledge.remove.title", { title: preview.title })}</strong>
      <span>{t("knowledge.remove.effects", { ...preview.removes })}</span><span>{t("knowledge.remove.stored")}</span><span>{t("knowledge.remove.original")}</span>
      <OperatorOnly auth={access.auth} label={t("knowledge.remove.confirm")} danger busy={action.busy} onConfirm={(auth) => action.run(() => removeDocument(auth, access.project, preview), onRemoved)} />
      <button className="control-button" type="button" onClick={() => { setPreview(null); action.clear(); }}>{t("knowledge.remove.keep")}</button></div>}
    {Boolean(action.error) && <Failed error={action.error} onRetry={load} />}
  </div>;
}
