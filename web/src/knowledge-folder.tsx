// SPDX-License-Identifier: AGPL-3.0-only
// Importing a whole folder: choose it, see what is new, changed, unchanged or refused, then import with a result for each
// file. Choosing the same folder later brings only what is new or changed. Nothing is ever deleted from here.
import { useEffect, useRef, useState, type ReactElement } from "react";
import { chosenFolder, levelOf, listed, lowerFiles, MAX_FILES, sendFiles, tooLarge, type FileResult, type Folder, type LowerChoice } from "./folder-import";
import { useT } from "./i18n";
import type { ControlAuth } from "./control-auth";
import { isOperatorAuth } from "./control-auth";
import { isSessionLost } from "./identity";
import { classifyDocument, type KnowledgeAccess, type KnowledgeStatus } from "./knowledge-api";
import { LevelSelect } from "./knowledge-import";
import { linkFolder, planFolder, type FileState, type FolderPlan, type ListedFile, type PlannedFile } from "./knowledge-library-api";
import { allowedLevels, codeText, warningText } from "./knowledge-view";
import { Completed, Failed, Loading, Section } from "./product-ui";
import { StatusLabel } from "./status-label";
import type { Classification } from "./providers-api";

const STATES: readonly FileState[] = ["NEW", "CHANGED", "UNCHANGED", "OLDER", "KNOWN", "COPY", "REFUSED"];
const SENT: ReadonlySet<FileState> = new Set(["NEW", "CHANGED"]);
type Compared = { folder: Folder; files: ListedFile[]; plan: FolderPlan };
type Props = { access: KnowledgeAccess; status: KnowledgeStatus; onDocuments: () => void };

export function FolderImport({ access, status, onDocuments }: Props): ReactElement {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const [reading, setReading] = useState<{ done: number; total: number } | null>(null);
  const [compared, setCompared] = useState<Compared | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => { if (input.current) input.current.webkitdirectory = true; }, []);  // not an attribute React knows
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const fail = (caught: unknown): void => { setError(caught); if (isSessionLost(caught)) access.onSessionLost?.(caught); };

  async function compare(folder: Folder, name: string): Promise<void> {
    setError(null); setRefused(null); setCompared(null);
    if (!folder.files.length) { setRefused(t("library.folder.empty")); return; }
    if (tooLarge(folder)) { setRefused(t("library.folder.tooLarge", { count: folder.files.length, max: MAX_FILES })); return; }
    setReading({ done: 0, total: folder.files.length });
    try {
      const files = await listed(folder.files, status.formats, (done) => setReading({ done, total: folder.files.length }));
      const { plan } = await planFolder(access.auth, access.project, name, files);
      if (alive.current) setCompared({ folder: { ...folder, name }, files, plan });
    } catch (caught) {
      if (caught instanceof DOMException) setRefused(t("library.folder.unreadable"));
      else fail(caught);
    } finally {
      setReading(null);
    }
  }
  const chosen = (): void => {
    const folder = chosenFolder(Array.from(input.current?.files ?? []));
    if (folder) void compare(folder, folder.name);
    if (input.current) input.current.value = "";  // the same folder can be chosen again
  };
  return <Section title={t("library.folder")} testId="folder-import">
    <p className="control-muted">{t("library.folder.help", { max: MAX_FILES })}</p>
    <label>{t("library.folder.choose")}<input ref={input} className="control-input" type="file" multiple disabled={reading !== null} onChange={chosen} /></label>
    {reading && <><Loading label={t("library.folder.reading", reading)} /><progress value={reading.done} max={reading.total} aria-label={t("library.folder.reading", reading)} /></>}
    {refused && <p className="control-error" role="alert">{refused}</p>}
    {Boolean(error) && <Failed error={error} />}
    {compared && <Comparison key={compared.plan.folder} access={access} status={status} compared={compared} onDocuments={onDocuments} onAgain={(name) => { void compare(compared.folder, name); }} />}
  </Section>;
}

type ComparisonProps = { access: KnowledgeAccess; status: KnowledgeStatus; compared: Compared; onDocuments: () => void; onAgain: (name: string) => void };

function Comparison({ access, status, compared, onDocuments, onAgain }: ComparisonProps): ReactElement {
  const t = useT();
  const { folder, files, plan } = compared;
  const [name, setName] = useState(plan.folder);
  const [level, setLevel] = useState<Classification>(status.project_classification);
  const [choice, setChoice] = useState<LowerChoice | null>(null);
  const [typed, setTyped] = useState("");  // the control token of a paired browser, for raising documents only
  const [results, setResults] = useState<ReadonlyMap<string, FileResult>>(new Map());
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [linked, setLinked] = useState(plan.counts.KNOWN === 0);
  const stop = useRef(false);
  const interrupted = useRef(false);
  const closed = useRef(false);
  const raised = useRef(false);
  useEffect(() => { closed.current = false; return () => { closed.current = true; }; }, []);
  const wanted = plan.files.filter((item) => SENT.has(item.state)).map((item) => item.path);
  const done = [...results.values()].filter((item) => item.state === "DONE").length;
  const failed = [...results.values()].filter((item) => item.state === "FAILED");
  const left = wanted.filter((path) => results.get(path)?.state !== "DONE");

  const lower = lowerFiles(plan.files, level);
  const operator: ControlAuth = isOperatorAuth(access.auth) ? access.auth : typed.trim();
  const undecided = lower.length > 0 && !results.size && (!choice || (choice === "RAISE" && !operator));

  const keepResult = (result: FileResult): void => setResults((before) => new Map(before).set(result.path, result));
  /** After an interruption the server may hold a file whose answer never arrived. Marks those as done and returns the others. */
  async function notStored(paths: readonly string[]): Promise<string[]> {
    const now = (await planFolder(access.auth, access.project, plan.folder, files)).plan;
    const stored = new Set(now.files.filter((item) => item.state === "UNCHANGED").map((item) => item.path));
    paths.filter((path) => stored.has(path)).forEach((path) => keepResult({ path, state: "DONE", code: null, warnings: [] }));
    return paths.filter((path) => !stored.has(path));
  }
  async function run(): Promise<void> {
    setError(null); setRunning(true); stop.current = false;
    try {
      if (!linked) { await linkFolder(access.auth, access.project, plan.folder, files); setLinked(true); }
      const again = interrupted.current;
      const missing = again ? await notStored(left) : left;
      interrupted.current = true;
      const digests = new Map(files.map((item) => [item.path, item.sha256]));
      const byPath = new Map(folder.files.map((item) => [item.path, item]));
      const send = missing.flatMap((path) => byPath.get(path) ?? []);
      const twice: string[] = [];
      if (choice === "RAISE" && !raised.current) {
        for (const item of lower) if (item.document_id) await classifyDocument(operator, access.project, item.document_id, level);
        raised.current = true;
      }
      setTyped("");
      await sendFiles({ auth: access.auth, project: access.project, folder: plan.folder, levelOf: levelOf(lower, level, choice), digestOf: (path) => digests.get(path) ?? "" }, send,
        (result) => { if (result.code === "KNOWLEDGE_ALREADY_IN_PROJECT") twice.push(result.path); keepResult(result); }, { stopped: () => stop.current || closed.current, closed: () => closed.current });
      if (again && twice.length) await notStored(twice);  // sent again while the first one was still being read
    } catch (caught) {
      setError(caught);
      if (isSessionLost(caught)) access.onSessionLost?.(caught);
    } finally {
      setRunning(false);
      onDocuments();
    }
  }
  const finished = !running && !left.length && linked;
  return <div data-testid="folder-plan">
    <h3>{t(plan.known_folder ? "library.folder.again" : "library.folder.first", { name: plan.folder })}</h3>
    {folder.hidden > 0 && <p className="control-muted">{t("library.folder.hidden", { count: folder.hidden })}</p>}
    {STATES.filter((state) => plan.counts[state] > 0).map((state) => <StateFiles key={state} state={state} plan={plan} results={results} />)}
    {plan.gone.length > 0 && <details><summary>{t("library.folder.gone", { count: plan.gone.length })}</summary><ul className="folder-files">{plan.gone.map((item) => <li key={item.path}>{item.path}</li>)}</ul></details>}
    {!results.size && !running && <form className="control-form" onSubmit={(event) => { event.preventDefault(); if (name.trim() && name.trim() !== plan.folder) onAgain(name.trim()); }}>
      <label>{t("library.folder.name")}<input className="control-input" value={name} maxLength={100} onChange={(event) => setName(event.target.value)} /></label>
      {name.trim() !== plan.folder && <button className="control-button" type="submit" disabled={!name.trim()}>{t("library.folder.compare")}</button>}
      <LevelSelect label={t("library.folder.level")} value={level} options={allowedLevels(status.project_classification)} onChange={(next) => { setLevel(next); setChoice(null); raised.current = false; }} />
      {lower.length > 0 && <LowerDocuments files={lower} level={level} choice={choice} onChoice={setChoice} />}
      {lower.length > 0 && choice === "RAISE" && !isOperatorAuth(access.auth) && <label>{t("knowledge.operatorOnly")}<input className="control-input" type="password" autoComplete="off" value={typed} onChange={(event) => setTyped(event.target.value)} /></label>}</form>}
    {(left.length > 0 || !linked) && !running && <button className="control-button product-primary" type="button" disabled={name.trim() !== plan.folder || undecided} onClick={() => { void run(); }}>
      {results.size ? t("library.folder.continue", { count: left.length }) : left.length ? t("library.folder.start", { count: left.length }) : t("library.folder.link")}</button>}
    {(running || results.size > 0) && <div aria-live="polite"><progress value={results.size - (running ? 0 : failed.length)} max={wanted.length} aria-label={t("library.folder.progress", { done, total: wanted.length })} />
      <p>{t("library.folder.progress", { done, total: wanted.length })}{failed.length > 0 && <> {t("library.folder.failed", { count: failed.length })}</>}</p></div>}
    {running && <><p className="control-muted">{t("library.folder.stay")}</p><button className="control-button" type="button" onClick={() => { stop.current = true; }}>{t("library.folder.stop")}</button></>}
    {failed.length > 0 && <ul className="folder-files" data-testid="folder-failed">{failed.map((item) => <li key={item.path}><strong>{item.path}</strong> {codeText(item.code, t)}</li>)}</ul>}
    {Boolean(error) && <Failed error={error} />}
    {finished && <Completed message={t(wanted.length ? "library.folder.done" : "library.folder.nothing", { count: done })} />}
  </div>;
}

function LowerDocuments({ files, level, choice, onChoice }: { files: PlannedFile[]; level: Classification; choice: LowerChoice | null; onChoice: (choice: LowerChoice) => void }): ReactElement {
  const t = useT();
  return <fieldset className="folder-lower" data-testid="folder-lower"><legend>{t("library.lower.title", { count: files.length })}</legend>
    <ul className="folder-files">{files.map((item) => <li key={item.path}>{item.path} {item.classification && <StatusLabel value={item.classification} tone="unknown" />}</li>)}</ul>
    {(["RAISE", "KEEP"] as const).map((item) => <label key={item}><input type="radio" name="folder-lower" checked={choice === item} onChange={() => onChoice(item)} /> {t(`library.lower.${item}`, { level })}</label>)}
  </fieldset>;
}

function StateFiles({ state, plan, results }: { state: FileState; plan: FolderPlan; results: ReadonlyMap<string, FileResult> }): ReactElement {
  const t = useT();
  return <details open={state === "REFUSED"} data-state={state}><summary>{t(`library.state.${state}`, { count: plan.counts[state] })}</summary>
    <ul className="folder-files">{plan.files.filter((item) => item.state === state).map((item) => {
      const result = results.get(item.path);
      return <li key={item.path}>{item.path}
        {item.code && <small> {codeText(item.code, t)}</small>}
        {item.same_as && <small> {t("library.folder.sameAs", { path: item.same_as })}</small>}
        {item.removed_before && <small> {t("library.folder.removedBefore")}</small>}
        {result?.state === "DONE" && <small> {t("library.folder.stored")}</small>}
        {result?.warnings.map((warning) => <small key={warning}> {warningText(warning, t)}</small>)}</li>;
    })}</ul></details>;
}
