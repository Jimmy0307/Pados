// SPDX-License-Identifier: AGPL-3.0-only
// Keeping the collection in order: whether original files are kept, old versions that nothing refers to, and documents of
// early installations that belong to no project yet. What deletes or opens something new asks for the control token.
import { useState, type ReactElement } from "react";
import { isOperatorAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { OperatorOnly, useAction } from "./knowledge-action";
import type { KnowledgeAccess, KnowledgeStatus } from "./knowledge-api";
import { LevelSelect } from "./knowledge-import";
import { deleteOriginals, getOriginals, keepOriginals, linkDocument, listUnlinked, previewOldVersions, removeOldVersions, type OldVersion, type OldVersions, type Unlinked } from "./knowledge-library-api";
import { allowedLevels } from "./knowledge-view";
import { useLoad } from "./product-load";
import { Completed, Empty, Failed, Loading, Section } from "./product-ui";
import type { Classification } from "./providers-api";
import { formatBytes } from "./resources";

type Props = { access: KnowledgeAccess; status: KnowledgeStatus; changes: number; onChanged: () => void };

export function KnowledgeUpkeep(props: Props): ReactElement {
  const t = useT();
  return <Section title={t("library.upkeep")} testId="knowledge-upkeep">
    <OriginalFiles {...props} />
    <OldVersionCleanup {...props} />
    <OldDocuments {...props} />
  </Section>;
}

function OriginalFiles({ access, changes, onChanged }: Props): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const action = useAction(access.onSessionLost);
  const found = useLoad(() => getOriginals(access.auth, access.project), [access.auth, access.project, changes], access.onSessionLost);
  const state = found.data?.originals;
  if (!state) return found.error ? <Failed error={found.error} onRetry={found.reload} /> : <Loading />;
  const after = (): void => { found.reload(); onChanged(); };
  return <details data-testid="originals"><summary>{t(state.keep ? "library.originals.on" : "library.originals.off")}</summary>
    <p>{t("library.originals.help")}</p>
    <p className="control-muted">{t("library.originals.usage", { files: state.files, size: formatBytes(state.bytes), limit: formatBytes(state.limit_bytes) })}
      {state.changed_at && <> {t("library.originals.changed", { by: state.changed_by ?? "", at: date(state.changed_at) })}</>}</p>
    <OperatorOnly auth={access.auth} label={t(state.keep ? "library.originals.stop" : "library.originals.start")} busy={action.busy}
      onConfirm={(auth) => action.run(() => keepOriginals(auth, access.project, !state.keep), after)}>
      <p className="control-muted">{t(state.keep ? "library.originals.stopHelp" : "library.originals.startHelp")}</p></OperatorOnly>
    {state.files > 0 && <details><summary>{t("library.originals.delete")}</summary><OperatorOnly auth={access.auth} danger busy={action.busy}
      label={t("library.originals.deleteConfirm", { files: state.files, size: formatBytes(state.bytes) })} onConfirm={(auth) => action.run(() => deleteOriginals(auth, access.project), after)}>
      <p>{t("library.originals.deleteHelp")}</p></OperatorOnly></details>}
    {Boolean(action.error) && <Failed error={action.error} />}
  </details>;
}

function VersionList({ items }: { items: readonly OldVersion[] }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <ul className="folder-files">{items.map((item) => <li key={`${item.document_id}-${item.version}`}><strong>{item.title}</strong> {t("knowledge.version.number", { number: item.version })} · {item.file_name} · {date(item.imported_at)}</li>)}</ul>;
}

function OldVersionCleanup({ access, onChanged }: Props): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [keep, setKeep] = useState(3);
  const [days, setDays] = useState(180);
  const [seen, setSeen] = useState<OldVersions | null>(null);
  const [removed, setRemoved] = useState<number | null>(null);
  const look = (): void => { setRemoved(null); setSeen(null); action.run(async () => setSeen((await previewOldVersions(access.auth, access.project, keep, days)).preview)); };
  const number = (value: string, least: number, most: number): number => Math.min(most, Math.max(least, Math.trunc(Number(value)) || least));
  return <details data-testid="old-versions"><summary>{t("library.versions")}</summary>
    <p>{t("library.versions.help")}</p>
    <form className="control-form" aria-label={t("library.versions")} onSubmit={(event) => { event.preventDefault(); look(); }}>
      <label>{t("library.versions.keep")}<input className="control-input" type="number" min={1} max={100} required value={keep} onChange={(event) => { setKeep(number(event.target.value, 1, 100)); setSeen(null); }} /></label>
      <label>{t("library.versions.days")}<input className="control-input" type="number" min={0} max={36500} required value={days} onChange={(event) => { setDays(number(event.target.value, 0, 36500)); setSeen(null); }} /></label>
      <button className="control-button" type="submit" disabled={action.busy}>{t("library.versions.look")}</button></form>
    {action.busy && <Loading />}
    {seen && !seen.removes.length && <p className="product-empty">{t("library.versions.none")}</p>}
    {seen && seen.removes.length > 0 && <div className="product-state product-state-blocked" data-testid="old-versions-preview"><strong>{t("library.versions.removes", { count: seen.removes.length })}</strong>
      <VersionList items={seen.removes} /><span>{t("library.versions.effect")}</span>{seen.more && <span>{t("library.versions.more")}</span>}
      <OperatorOnly auth={access.auth} danger busy={action.busy} label={t("library.versions.confirm", { count: seen.removes.length })}
        onConfirm={(auth) => action.run(async () => { setRemoved((await removeOldVersions(auth, access.project, seen)).removed.versions); setSeen(null); }, onChanged)} /></div>}
    {seen && seen.kept_named.length > 0 && <details><summary>{t("library.versions.named", { count: seen.kept_named.length })}</summary><VersionList items={seen.kept_named} /></details>}
    {removed !== null && <Completed message={t("library.versions.removed", { count: removed })} />}
    {Boolean(action.error) && <Failed error={action.error} onRetry={look} />}
  </details>;
}

function OldDocuments({ access, status, onChanged }: Props): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const [found, setFound] = useState<{ documents: Unlinked[]; total: number } | null>(null);
  const [linked, setLinked] = useState<string | null>(null);
  const load = (auth: typeof access.auth): void => action.run(async () => setFound(await listUnlinked(auth)));
  const done = (title: string): void => {
    setLinked(title);
    onChanged();
    if (isOperatorAuth(access.auth)) load(access.auth);
    else setFound(null);  // the token was for one request only
  };
  return <details data-testid="unlinked"><summary>{t("library.unlinked")}</summary>
    <p>{t("library.unlinked.help")}</p>
    {!found && <OperatorOnly auth={access.auth} label={t("library.unlinked.look")} busy={action.busy} onConfirm={load} />}
    {linked && <Completed message={t("library.unlinked.done", { title: linked })} />}
    {found && !found.documents.length && <Empty messageKey="library.unlinked.none" />}
    {found && found.total > found.documents.length && <p className="control-muted">{t("library.unlinked.more", { shown: found.documents.length, total: found.total })}</p>}
    {found && <ul className="knowledge-list">{found.documents.map((item) => <OldDocument key={item.id} access={access} status={status} item={item} onLinked={() => done(item.title)} />)}</ul>}
    {Boolean(action.error) && <Failed error={action.error} />}
  </details>;
}

function OldDocument({ access, status, item, onLinked }: { access: KnowledgeAccess; status: KnowledgeStatus; item: Unlinked; onLinked: () => void }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const action = useAction(access.onSessionLost);
  const [level, setLevel] = useState<Classification>(status.project_classification);
  const foreign = item.recorded_project_id !== null && item.recorded_project_id !== access.project;
  return <li><div><strong>{item.title}</strong><small>{item.file_name} · {t("library.unlinked.size", { versions: item.versions, pages: item.pages })} · {date(item.stored_at)}</small>
    {foreign ? <p className="control-muted">{t("error.KNOWLEDGE_BELONGS_TO_OTHER_PROJECT")}</p>
      : <OperatorOnly auth={access.auth} label={t("library.unlinked.add")} busy={action.busy} onConfirm={(auth) => action.run(() => linkDocument(auth, access.project, item.id, level), onLinked)}>
        <LevelSelect label={t("knowledge.level")} value={level} options={allowedLevels(status.project_classification)} onChange={setLevel} /></OperatorOnly>}
    {Boolean(action.error) && <Failed error={action.error} />}</div></li>;
}
