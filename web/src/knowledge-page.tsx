// SPDX-License-Identifier: AGPL-3.0-only
// 知識庫 (Knowledge) of one project: import, jobs, documents, search with evidence, and relationships. When the corpus
// database is not usable yet, the page says why and what to run; it never creates or migrates anything by itself.
import { useState, type ReactElement } from "react";
import { getJson, type Project } from "./api";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { getKnowledge, type Hit, type KnowledgeAccess, type KnowledgeStatus } from "./knowledge-api";
import { KnowledgeDocuments } from "./knowledge-documents";
import { FolderImport } from "./knowledge-folder";
import { ImportSection } from "./knowledge-import";
import { SearchByMeaning } from "./knowledge-meaning";
import { KnowledgeRelationships } from "./knowledge-relationships";
import { KnowledgeSearch } from "./knowledge-search";
import { KnowledgeUpkeep } from "./knowledge-upkeep";
import { labelled } from "./knowledge-view";
import { useLoad } from "./product-load";
import { Blocked, Chip, Disabled, Failed, Loading, Section } from "./product-ui";

type PageProps = { auth: ControlAuth; onSessionLost?: (error: unknown) => void; selected: string | null; onSelect: (project: string | null) => void;
  /** The document whose details are open: part of the page's address. */
  document?: string | null; onDocument?: (document: string | null) => void };

export function KnowledgePage({ auth, onSessionLost, selected, onSelect, document = null, onDocument }: PageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => getJson<{ projects: Project[] }>("/api/projects?page_size=100", auth) : null, [auth, allowed]);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  return <div className="knowledge">
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("knowledge.title")}</h1><p>{t("knowledge.detail")}</p></div></div>
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <Failed error={projects.error} onRetry={projects.reload} />}
    {projects.data && <label className="knowledge-project">{t("knowledge.project")}
      <select className="control-input" name="knowledge-project" value={selected ?? ""} onChange={(event) => onSelect(event.target.value || null)}>
        <option value="">{t("knowledge.project.choose")}</option>
        {projects.data.projects.map((project) => <option key={project.id} value={project.id}>{project.name || project.id}</option>)}
      </select></label>}
    {selected && <ProjectKnowledge key={selected} auth={auth} project={selected} onSessionLost={onSessionLost} document={document} onDocument={onDocument} />}
  </div>;
}

function ProjectKnowledge({ document, onDocument, ...access }: KnowledgeAccess & Pick<PageProps, "document" | "onDocument">): ReactElement {
  const t = useT();
  const status = useLoad(() => getKnowledge(access.auth, access.project), [access.auth, access.project], access.onSessionLost);
  const [changes, setChanges] = useState(0);
  // Passages a person picked in the search, offered as evidence for a relationship. Page memory only.
  const [picked, setPicked] = useState<Hit[]>([]);
  const pick = (hit: Hit): void => setPicked((items) => items.some((item) => item.evidence_id === hit.evidence_id) ? items.filter((item) => item.evidence_id !== hit.evidence_id) : [...items, hit]);
  const changed = (): void => setChanges((value) => value + 1);
  if (status.loading && !status.data) return <Loading />;
  if (status.error || !status.data) return <Failed error={status.error} onRetry={status.reload} />;
  const knowledge = status.data.knowledge;
  if (knowledge.state !== "READY") return <NotConfigured status={knowledge} onRetry={status.reload} />;
  return <>
    <Engines access={access} status={knowledge} onChanged={() => { status.reload(); changed(); }} />
    <ImportSection access={access} status={knowledge} changes={changes} onDocuments={changed} />
    <FolderImport access={access} status={knowledge} onDocuments={changed} />
    <KnowledgeSearch access={access} status={knowledge} picked={picked} onPick={pick} />
    <KnowledgeDocuments access={access} status={knowledge} changes={changes} onChanged={changed} document={document} onDocument={onDocument} />
    <KnowledgeUpkeep access={access} status={knowledge} changes={changes} onChanged={changed} />
    <KnowledgeRelationships access={access} picked={picked} changes={changes} onChanged={changed} />
  </>;
}

function NotConfigured({ status, onRetry }: { status: KnowledgeStatus; onRetry: () => void }): ReactElement {
  const t = useT();
  return <Blocked message={labelled("knowledge.unready", status.reason, t)} next={status.next_step ? labelled("knowledge.next", status.next_step, t) : undefined}>
    {status.command && <code data-testid="knowledge-command">{status.command}</code>}
    <button className="control-button" type="button" onClick={onRetry}>{t("state.retry")}</button>
  </Blocked>;
}

function Engines({ access, status, onChanged }: { access: KnowledgeAccess; status: KnowledgeStatus; onChanged: () => void }): ReactElement {
  const t = useT();
  const rows: Array<[string, string, string]> = [
    [t("knowledge.engine.search"), status.embedding.state === "READY" ? "READY" : "KEYWORD", status.embedding.state === "READY" ? t("knowledge.engine.hybrid", { model: status.embedding.model }) : t("knowledge.engine.keyword", { reason: status.embedding.state })],
    ["OCR", status.ocr.state, t(status.ocr.state === "CONFIGURED" ? "knowledge.engine.ocrUnproven" : "knowledge.engine.ocrMissing")],
    [t("knowledge.engine.malware"), status.malware_scanner, t(`knowledge.malware.${status.malware_scanner}`)],
  ];
  return <Section title={t("knowledge.engines")} testId="knowledge-engines">
    {rows.map(([name, state, text]) => <div className="control-row" key={name}><span>{name}</span><span><Chip value={state} /> {text}</span></div>)}
    <SearchByMeaning access={access} status={status} onChanged={onChanged} />
  </Section>;
}
