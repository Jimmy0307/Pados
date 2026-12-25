// SPDX-License-Identifier: AGPL-3.0-only
// Adding files to a project: what is accepted, the upload, and the jobs that read them (progress, errors, retry).
import { useEffect, useRef, useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { isSessionLost } from "./identity";
import { useAction } from "./knowledge-action";
import { importFile, jobAction, listJobs, reindex, type Job, type KnowledgeAccess, type KnowledgeStatus } from "./knowledge-api";
import { acceptList, allowedLevels, isOpen, jobText, POLL_MS, refusedFile, warningText, withEmptyPages } from "./knowledge-view";
import { useLoad } from "./product-load";
import { Chip, Empty, Failed, Loading, Section } from "./product-ui";
import type { Classification } from "./providers-api";
import { formatBytes } from "./resources";
import { statusText } from "./status-label";

export function ImportSection({ access, status, changes, onDocuments }: { access: KnowledgeAccess; status: KnowledgeStatus; changes: number; onDocuments: () => void }): ReactElement {
  const t = useT();
  const { auth, project, onSessionLost } = access;
  const jobs = useLoad(() => listJobs(auth, project), [auth, project, changes], onSessionLost, { keep: true });
  const running = Boolean(jobs.data?.jobs.some(isOpen));
  const { reload } = jobs;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(reload, POLL_MS);
    return () => clearInterval(timer);
  }, [running, reload]);
  // The document list is read again whenever a job reaches its end; `changes` brings jobs started elsewhere on the page.
  const finished = jobs.data?.jobs.filter((job) => !isOpen(job)).map((job) => job.id).join(" ");
  const known = useRef(finished);
  useEffect(() => {
    if (finished !== undefined && known.current !== undefined && finished !== known.current) onDocuments();
    known.current = finished;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finished]);
  return <Section title={t("knowledge.import")} testId="knowledge-import">
    <FormatHelp status={status} />
    <ImportForm access={access} status={status} onStarted={reload} />
    <JobList access={access} jobs={jobs.data?.jobs ?? []} error={jobs.error} onChanged={reload} />
  </Section>;
}

function FormatHelp({ status }: { status: KnowledgeStatus }): ReactElement {
  const t = useT();
  return <details className="knowledge-formats"><summary>{t("knowledge.formats")}</summary><ul>
    {status.formats.map((format) => <li key={format.label}>{format.label} ({format.extensions.join(" ")}) · {formatBytes(format.max_bytes)}
      {format.needs_ocr && status.ocr.state !== "CONFIGURED" && <> · {t("knowledge.formats.ocr")}</>}</li>)}
  </ul><p className="control-muted">{t("knowledge.formats.safety")}</p></details>;
}

/** Used for a new document, and with ``documentId`` for a new version of one (which keeps its title and level). */
export function ImportForm({ access, status, documentId, onStarted }: { access: KnowledgeAccess; status: KnowledgeStatus; documentId?: string; onStarted: () => void }): ReactElement {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [title, setTitle] = useState("");
  const [level, setLevel] = useState<Classification>(status.project_classification);
  const [sending, setSending] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const refused = files.map((file) => ({ file, reason: refusedFile(file, status.formats) })).filter((item) => item.reason);

  async function send(): Promise<void> {
    setError(null);
    let left = files;
    try {
      for (const file of files) {
        setSending(file.name);
        await importFile(access.auth, access.project, file, documentId ? { documentId } : { classification: level, title: files.length === 1 ? title : "" });
        left = left.filter((item) => item !== file);
        onStarted();
      }
      setTitle("");
      if (input.current) input.current.value = "";
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) access.onSessionLost?.(failure);
    } finally {
      setFiles(left);  // only what was not accepted yet stays selected
      setSending(null);
    }
  }
  return <form className="control-form" aria-label={t(documentId ? "knowledge.version.new" : "knowledge.import")} onSubmit={(event) => { event.preventDefault(); void send(); }}>
    <label>{t(documentId ? "knowledge.version.file" : "knowledge.import.files")}
      <input ref={input} className="control-input" type="file" multiple={!documentId} accept={acceptList(status.formats)} onChange={(event) => setFiles(Array.from(event.target.files ?? []))} /></label>
    {!documentId && <><label>{t("knowledge.import.title")}<input className="control-input" value={title} maxLength={500} disabled={files.length > 1} onChange={(event) => setTitle(event.target.value)} /></label>
      <LevelSelect label={t("knowledge.level")} value={level} options={allowedLevels(status.project_classification)} onChange={setLevel} /></>}
    {refused.map(({ file, reason }) => reason && <p className="control-error" role="alert" key={file.name}>{file.name}: {t(reason)}</p>)}
    <button className="control-button product-primary" type="submit" disabled={!files.length || refused.length > 0 || sending !== null}>{t(documentId ? "knowledge.version.add" : "knowledge.import.start")}</button>
    {sending && <Loading label={t("knowledge.import.sending", { file: sending })} />}
    {Boolean(error) && <Failed error={error} onRetry={files.length ? () => void send() : undefined} />}
  </form>;
}

export function LevelSelect({ label, value, options, onChange }: { label: string; value: Classification; options: Classification[]; onChange: (value: Classification) => void }): ReactElement {
  const t = useT();
  return <label>{label}<select className="control-input" value={value} onChange={(event) => onChange(event.target.value as Classification)}>
    {options.map((option) => <option key={option} value={option}>{statusText(t, option)}</option>)}</select></label>;
}

function JobList({ access, jobs, error, onChanged }: { access: KnowledgeAccess; jobs: Job[]; error: unknown; onChanged: () => void }): ReactElement {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const act = (call: () => Promise<unknown>): void => action.run(call, onChanged);
  const open = jobs.filter((job) => job.status !== "SUCCEEDED" && job.status !== "CANCELLED");
  const past = jobs.filter((job) => !open.includes(job));
  const empty = withEmptyPages(past);
  const row = (job: Job): ReactElement => <JobRow key={job.id} job={job} onRetry={() => act(() => jobAction(access.auth, access.project, job.id, "retry"))} onCancel={() => act(() => jobAction(access.auth, access.project, job.id, "cancel"))} />;
  return <div data-testid="knowledge-jobs"><h3>{t("knowledge.jobs")}</h3>
    {Boolean(error) && <Failed error={error} onRetry={onChanged} />}
    {Boolean(action.error) && <Failed error={action.error} />}
    {!jobs.length && !error && <Empty messageKey="knowledge.jobs.none" />}
    <ul className="knowledge-list" aria-live="polite">{open.map(row)}</ul>
    {past.length > 0 && <details><summary>{t("knowledge.jobs.past", { count: past.length })}{empty > 0 && ` · ${t("knowledge.jobs.past.pages", { count: empty })}`}</summary><ul className="knowledge-list">{past.map(row)}</ul></details>}
    <button className="control-button" type="button" disabled={action.busy} onClick={() => act(() => reindex(access.auth, access.project, null))}>{t("knowledge.reindex.project")}</button>
  </div>;
}

function JobRow({ job, onRetry, onCancel }: { job: Job; onRetry: () => void; onCancel: () => void }): ReactElement {
  const t = useT();
  return <li data-status={job.status}>
    <div><strong>{job.file_name ?? t("knowledge.reindex")}</strong><span><Chip value={job.status} /> {jobText(job, t)}</span>
      {job.progress.total > 0 && isOpen(job) && <progress value={job.progress.done} max={job.progress.total} aria-label={jobText(job, t)} />}
      {job.warnings.map((warning) => <small key={warning}>{warningText(warning, t)}</small>)}
      {job.error_code && <small><code>{job.error_code}</code> · {t("knowledge.job.attempts", { count: job.attempts })}</small>}
      {job.status === "RUNNING" && <small>{t("knowledge.job.stop.note")}</small>}</div>
    <div className="knowledge-buttons">
      {job.retryable && <button className="control-button" type="button" onClick={onRetry}>{t("state.retry")}</button>}
      {(isOpen(job) || job.retryable) && <button className="control-button" type="button" onClick={onCancel}>{t(job.status === "RUNNING" ? "knowledge.job.stop" : "knowledge.job.cancel")}</button>}
    </div>
  </li>;
}
