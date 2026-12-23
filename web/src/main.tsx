// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useMemo, useState, type ChangeEvent, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import {
  authorizeBatch,
  createBatch,
  getBatch,
  getCorpusStatus,
  getEvidence,
  ingestBatch,
  listBatches,
  listDocuments,
  listProjects,
  retryBatch,
  reviewBatch,
  scanBatch,
  searchCorpus,
  apiFailureText,
  type ApiError,
  type Batch,
  type CorpusStatus,
  type Document,
  type Project,
  type SearchResult,
} from "./api";
import { getAuthorizationEligibility } from "./authorization";
import { ControlCenter } from "./control-center";
import type { ControlAuth, SessionAuth } from "./control-auth";
import { useIdentity } from "./identity-panel";
import { LocaleContext, useT, type Locale, type MessageKey } from "./i18n";
import { LocaleSwitch, SetLocaleContext, usePageLocale } from "./i18n/page-locale";
import { openedBySsoReturn } from "./sso-panel";
import { projectPlaceholder } from "./project-placeholder";
import "./styles.css";
import "./work.css";
import "./theme.css";

type LocaleProps = { locale: Locale; onLocale: (locale: Locale) => void };

function App({ locale, onLocale }: LocaleProps) {
  const t = useT();
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsState, setProjectsState] = useState({ loaded: false, failed: false });
  const [projectId, setProjectId] = useState("");
  const [status, setStatus] = useState<CorpusStatus | null>(null);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [selectedBatch, setSelectedBatch] = useState<Batch | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [evidence, setEvidence] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState<MessageKey | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [surface, setSurface] = useState<"operator" | "control">(() => (openedBySsoReturn() ? "control" : "operator"));  // back from SSO sign-in

  // Projects, batches and documents need this browser's paired session, like the Control Center.
  const identity = useIdentity();
  const csrfToken = identity.view.phase === "paired" ? identity.view.session.csrfToken : "";
  const session = useMemo<SessionAuth | null>(() => (csrfToken ? { kind: "session", csrfToken } : null), [csrfToken]);
  const auth: ControlAuth = session ?? "";  // every action below is offered to a paired browser only
  const unpaired = !session && identity.view.phase !== "loading";

  const activeProject = useMemo(() => projects.find((item) => item.id === projectId), [projects, projectId]);

  useEffect(() => {
    if (!session) {
      setProjects([]);
      setProjectsState({ loaded: false, failed: false });
      setProjectId("");
      setStatus(null);
      setBatches([]);
      setDocuments([]);
      return;
    }
    listProjects()
      .then((response) => {
        setProjects(response.projects);
        setProjectsState({ loaded: true, failed: false });
        if (response.projects.length) setProjectId(response.projects[0].id);
      })
      .catch((failure) => {
        setProjectsState({ loaded: true, failed: true });
        setError(failure);
      });
  }, [session]);

  async function refresh() {
    if (!projectId || !session) return;
    setError(null);
    const [statusResponse, batchResponse, documentResponse] = await Promise.all([
      getCorpusStatus(projectId),
      listBatches(projectId),
      listDocuments(projectId),
    ]);
    setStatus(statusResponse.corpus);
    setBatches(batchResponse.batches);
    setDocuments(documentResponse.documents);
    if (selectedBatch && selectedBatch.project_id === projectId) {
      const refreshed = await getBatch(projectId, selectedBatch.batch_id);
      setSelectedBatch(refreshed.batch);
    }
  }

  useEffect(() => {
    setSelectedBatch(null);
    setResults([]);
    setEvidence(null);
    refresh().catch(setError);
  }, [projectId, session]);

  async function runAction(label: MessageKey, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await action();
      await refresh();
      if (selectedBatch) setSelectedBatch((await getBatch(projectId, selectedBatch.batch_id)).batch);
    } catch (caught) {
      setError(caught as ApiError);
    } finally {
      setBusy(null);
    }
  }

  function onFiles(event: ChangeEvent<HTMLInputElement>) {
    setFiles(Array.from(event.target.files || []));
  }

  async function upload() {
    if (!projectId || !files.length) return;
    await runAction("corpus.busy.staging", async () => {
      const created = await createBatch(auth, projectId, files);
      setSelectedBatch(created.batch);
      setFiles([]);
    });
  }

  async function selectBatch(batch: Batch) {
    setError(null);
    try {
      setSelectedBatch((await getBatch(projectId, batch.batch_id)).batch);
    } catch (caught) {
      setSelectedBatch(batch);
      setError(caught as ApiError);
    }
  }

  async function review() {
    if (!selectedBatch) return;
    await runAction("corpus.busy.review", async () => {
      const response = await reviewBatch(auth, projectId, selectedBatch.batch_id, (selectedBatch.files || []).map((item) => item.relative_path));
      setSelectedBatch(response.batch);
    });
  }

  async function authorize(ingestAfter: boolean) {
    if (!selectedBatch) return;
    await runAction(ingestAfter ? "corpus.busy.authorizeIngest" : "corpus.busy.authorize", async () => {
      await authorizeBatch(auth, projectId, selectedBatch);
      if (ingestAfter) await ingestBatch(auth, projectId, selectedBatch.batch_id);
    });
  }

  async function search() {
    if (!projectId || !session || !query.trim()) return;
    await runAction("corpus.busy.search", async () => {
      const response = await searchCorpus(session, projectId, query.trim());
      setResults(response.results);
    });
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">{t("corpus.eyebrow")}</p>
          <h1>{t(surface === "control" ? "corpus.title.control" : "corpus.title")}</h1>
        </div>
        <div className="runtime-actions"><button className={surface === "operator" ? "surface-active" : ""} onClick={() => setSurface("operator")}>{t("corpus.surface.operator")}</button><button className={surface === "control" ? "surface-active" : ""} onClick={() => setSurface("control")}>{t("corpus.surface.control")}</button><LocaleSwitch locale={locale} onChange={onLocale} /><div className="runtime-pill"><span className="pulse" /> {t("corpus.localhostOnly")} · {status?.embedding_policy || "KEYWORD_ONLY"}</div></div>
      </header>

      {surface === "operator" ? (
      <main className="workspace">
        <aside className="sidebar panel">
          <label className="field-label" htmlFor="project">{t("corpus.project")}</label>
          <select id="project" value={projectId} onChange={(event) => setProjectId(event.target.value)}>
            {!projects.length && <option value="">{unpaired ? t("corpus.pairOpen") : projectPlaceholder({ ...projectsState, count: 0 }, t)}</option>}
            {projects.map((project) => <option key={project.id} value={project.id}>{project.name || project.slug || project.id}</option>)}
          </select>
          <div className="side-note">
            <strong>{t("corpus.boundary")}</strong>
            <p>{t("corpus.boundary.help")}</p>
          </div>
          <div className="side-note compact">
            <span className="status-dot" /> {t("corpus.rootActive")}
          </div>
        </aside>

        <section className="content">
          {error && <div className="alert error" role="alert"><strong>{error.code || t("corpus.requestFailed")}</strong> {apiFailureText(error, t)}{error.request_id && <small> {t("corpus.requestRef", { id: error.request_id })}</small>}</div>}
          {unpaired && <section className="panel pair-panel"><PairFirst onOpen={() => setSurface("control")} /></section>}
          {busy && <div className="alert progress" role="status">{t(busy)}</div>}
          <section className="hero panel">
            <div>
              <p className="eyebrow">{t("corpus.hero.eyebrow")}</p>
              <h2>{activeProject?.name || t("corpus.hero.select")}</h2>
              <p>{t("corpus.hero.help")}</p>
            </div>
            <div className="hero-badge">{t("corpus.hero.pdf")}<br /><span>{t("corpus.hero.ocr")}</span></div>
          </section>

          <section className="metrics-grid">
            <Metric label={t("corpus.metric.documents")} value={status?.counts.documents} />
            <Metric label={t("corpus.metric.pages")} value={status?.counts.pages} />
            <Metric label={t("corpus.metric.chunks")} value={status?.counts.chunks} />
            <Metric label={t("corpus.metric.evidence")} value={status?.counts.evidence_spans} />
            <Metric label={t("corpus.metric.pending")} value={status?.pending_review_batches} accent />
          </section>

          <div className="two-column">
            <section className="panel upload-panel">
              <div className="section-heading"><div><p className="eyebrow">{t("corpus.stage.eyebrow")}</p><h3>{t("corpus.stage.title")}</h3></div><span className="ceiling">{t("corpus.stage.max")}</span></div>
              <label className="dropzone" htmlFor="files">
                <span className="upload-icon">＋</span>
                <strong>{files.length ? t(files.length === 1 ? "corpus.stage.selected.one" : "corpus.stage.selected.many", { count: files.length }) : t("corpus.stage.choose")}</strong>
                <span>{t("corpus.stage.copied")}</span>
                <input id="files" type="file" accept="application/pdf,.pdf" multiple onChange={onFiles} />
              </label>
              {files.length > 0 && <div className="file-list">{files.map((file) => <span key={`${file.name}-${file.size}`}>{file.name}<small>{formatBytes(file.size)}</small></span>)}</div>}
              <button className="button primary" disabled={!files.length || !session || !!busy} onClick={upload}>{t("corpus.stage.submit")}</button>
              <p className="microcopy">{t("corpus.stage.help")}</p>
            </section>

            <section className="panel policy-panel">
              <div className="section-heading"><div><p className="eyebrow">{t("corpus.policy.eyebrow")}</p><h3>{t("corpus.policy.title")}</h3></div><span className="lock">{t("corpus.policy.locked")}</span></div>
              <PolicyRow label={t("corpus.policy.parser")} value="TEXT_FIRST_PYPDF" />
              <PolicyRow label={t("corpus.policy.retrieval")} value="KEYWORD_ONLY" />
              <PolicyRow label={t("corpus.policy.ocr")} value="DISABLED" />
              <PolicyRow label={t("corpus.policy.migration")} value="DISABLED" />
              <PolicyRow label={t("corpus.policy.target")} value={status?.database || t("corpus.policy.targetDefault")} />
              <p className="microcopy">{t("corpus.policy.help")}</p>
            </section>
          </div>

          <section className="panel batch-panel">
            <div className="section-heading"><div><p className="eyebrow">{t("corpus.batch.eyebrow")}</p><h3>{t("corpus.batch.title")}</h3></div><button className="button ghost" disabled={!!busy} onClick={() => refresh().catch(setError)}>{t("corpus.batch.refresh")}</button></div>
            <div className="table-wrap"><table><thead><tr><th>{t("corpus.batch.col.batch")}</th><th>{t("corpus.batch.col.state")}</th><th>{t("corpus.batch.col.files")}</th><th>{t("corpus.batch.col.idempotency")}</th><th /></tr></thead><tbody>
              {batches.map((batch) => <tr key={batch.batch_id} className={selectedBatch?.batch_id === batch.batch_id ? "selected-row" : ""} onClick={() => selectBatch(batch)}><td><code>{batch.batch_id.slice(0, 8)}</code></td><td><StateBadge state={batch.status} /></td><td>{batch.files?.length ?? (batch.database_record ? t("corpus.batch.existing") : 0)}</td><td>{batch.idempotency || "—"}</td><td><button className="link-button" onClick={(event) => { event.stopPropagation(); selectBatch(batch); }}>{t("corpus.batch.inspect")}</button></td></tr>)}
              {!batches.length && <tr><td colSpan={5} className="empty">{t("corpus.batch.empty")}</td></tr>}
            </tbody></table></div>
            {selectedBatch && <BatchInspector batch={selectedBatch} busy={!!busy} onScan={() => runAction("corpus.busy.scan", () => scanBatch(auth, projectId, selectedBatch.batch_id))} onReview={review} onCancel={() => setSelectedBatch(null)} onAuthorize={() => authorize(false)} onAuthorizeIngest={() => authorize(true)} onIngest={() => runAction("corpus.busy.ingest", () => ingestBatch(auth, projectId, selectedBatch.batch_id))} onRetry={() => runAction("corpus.busy.retry", () => retryBatch(auth, projectId, selectedBatch.batch_id))} />}
          </section>

          <section className="panel search-panel">
            <div className="section-heading"><div><p className="eyebrow">{t("corpus.search.eyebrow")}</p><h3>{t("corpus.search.title")}</h3></div><span className="ceiling">{t("corpus.search.deterministic")}</span></div>
            <form className="search-bar" onSubmit={(event) => { event.preventDefault(); search().catch(setError); }}><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("corpus.search.placeholder")} aria-label={t("corpus.search.label")} /><button className="button primary" disabled={!query.trim() || !session || !!busy}>{t("corpus.search.submit")}</button></form>
            {unpaired && <PairFirst onOpen={() => setSurface("control")} />}
            <div className="results">{results.map((result) => <article className="result-card" key={result.evidence_span_id}><div className="result-meta"><span>{result.source_filename}</span><span>{t("corpus.search.page", { page: result.page_number })}</span><button className="link-button" onClick={() => getEvidence(projectId, result.evidence_span_id).then((response) => setEvidence(response.evidence)).catch(setError)}>{t("corpus.search.open")}</button></div><p>{result.matched_excerpt}</p><small>{t("corpus.search.explain", { method: String(result.match_explanation.method), id: result.evidence_span_id.slice(0, 8) })}</small></article>)}{query && !results.length && <p className="empty">{t("corpus.search.none")}</p>}</div>
          </section>

          <section className="panel documents-panel">
            <div className="section-heading"><div><p className="eyebrow">{t("corpus.docs.eyebrow")}</p><h3>{t("corpus.docs.title")}</h3></div><span className="ceiling">{t("corpus.docs.scoped")}</span></div>
            <div className="document-grid">{documents.map((document) => <div className="document-card" key={document.id}><span className="doc-type">PDF</span><strong>{document.canonical_title || t("corpus.docs.untitled")}</strong><small>{t("corpus.docs.size", { pages: document.pages || 0, chunks: document.chunks || 0 })}</small><StateBadge state={document.status || "PUBLISHED"} /></div>)}{unpaired && <PairFirst onOpen={() => setSurface("control")} />}{session && !documents.length && <p className="empty">{t("corpus.docs.empty")}</p>}</div>
          </section>
        </section>
      </main>
      ) : (
        <ControlCenter onBack={() => { setSurface("operator"); void identity.refresh(); }} />
      )}
      {evidence && <div className="drawer-backdrop" role="presentation" onClick={() => setEvidence(null)}><aside className="evidence-drawer" role="dialog" aria-modal="true" aria-label={t("corpus.evidence.label")} onClick={(event) => event.stopPropagation()}><div className="section-heading"><div><p className="eyebrow">{t("corpus.evidence.eyebrow")}</p><h3>{t("corpus.evidence.title")}</h3></div><button className="icon-button" onClick={() => setEvidence(null)} aria-label={t("corpus.evidence.close")}>×</button></div><pre>{JSON.stringify(evidence, null, 2)}</pre></aside></div>}
    </div>
  );
}

function Metric({ label, value, accent = false }: { label: string; value?: number; accent?: boolean }) {
  return <div className={`metric panel ${accent ? "accent" : ""}`}><span>{label}</span><strong>{value ?? "—"}</strong></div>;
}

function PairFirst({ onOpen }: { onOpen: () => void }) {
  const t = useT();
  return <p className="microcopy">{t("corpus.pairFirst")} <button className="link-button" type="button" onClick={onOpen}>{t("corpus.pairOpen")}</button></p>;
}

function PolicyRow({ label, value }: { label: string; value: string }) {
  return <div className="policy-row"><span>{label}</span><strong>{value}</strong></div>;
}

function StateBadge({ state }: { state: string }) {
  return <span className={`state state-${state.toLowerCase().replaceAll("_", "-")}`}>{state.replaceAll("_", " ")}</span>;
}

function BatchInspector({ batch, busy, onScan, onReview, onCancel, onAuthorize, onAuthorizeIngest, onIngest, onRetry }: { batch: Batch; busy: boolean; onScan: () => void; onReview: () => void; onCancel: () => void; onAuthorize: () => void; onAuthorizeIngest: () => void; onIngest: () => void; onRetry: () => void }) {
  const t = useT();
  const files = batch.files || [];
  const canReview = batch.status === "SCANNED" || batch.status === "PENDING_HUMAN_AUTHORIZATION";
  const authorization = getAuthorizationEligibility(batch, busy);
  const canIngest = batch.status === "AUTHORIZED" || batch.status === "FAILED" || batch.status === "INGESTING";
  return <div className="inspector"><div className="inspector-heading"><div><span className="eyebrow">{t("corpus.batch.selected")}</span><h4>{batch.batch_id}</h4></div><StateBadge state={batch.status} /></div><div className="batch-files">{files.map((file) => <div key={file.relative_path}><span>{file.filename}</span><small>{file.duplicate_status} · {file.sha256.slice(0, 12)}…</small></div>)}</div><div className="action-row"><button className="button ghost" disabled={busy || batch.status === "PUBLISHED"} onClick={onScan}>{t("corpus.batch.scan")}</button><button className="button ghost" disabled={busy || !canReview} onClick={onReview}>{t("corpus.batch.review")}</button><button className="button ghost" disabled={busy || !canReview} onClick={onCancel}>{t("corpus.batch.cancel")}</button><button className="button secondary" disabled={!authorization.enabled} onClick={onAuthorize}>{t("corpus.batch.authorize")}</button><button className="button primary" disabled={!authorization.enabled} onClick={onAuthorizeIngest}>{t("corpus.batch.authorizeIngest")}</button><button className="button ghost" disabled={busy || !canIngest} onClick={batch.status === "FAILED" ? onRetry : onIngest}>{batch.status === "FAILED" ? t("corpus.batch.retry") : t("corpus.batch.ingest")}</button></div>{authorization.reasons.length > 0 && <ul className="microcopy" aria-label={t("corpus.batch.disabledReasons")}>{authorization.reasons.map((reason) => <li key={reason}>{t(reason)}</li>)}</ul>}<p className="microcopy">{t("corpus.batch.help")}</p></div>;
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function Root() : ReactNode {
  // One locale for both surfaces, kept in this browser (preferences.ts): switching between them keeps it.
  const [locale, setLocale] = usePageLocale();
  return <LocaleContext.Provider value={locale}><SetLocaleContext.Provider value={setLocale}><App locale={locale} onLocale={setLocale} /></SetLocaleContext.Provider></LocaleContext.Provider>;
}

createRoot(document.getElementById("root")!).render(<Root />);
