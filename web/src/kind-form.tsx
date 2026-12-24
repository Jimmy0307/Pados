// SPDX-License-Identifier: AGPL-3.0-only
// The form of one kind of work, drawn from the schema the server sent (work-kinds.ts).
import { useContext, useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { LocaleContext, useT } from "./i18n";
import { getDocument, listDocuments, type KnowledgeDocument, type Version } from "./knowledge-api";
import { pictureFiles } from "./pictures-api";
import { useLoad } from "./product-load";
import { Loading } from "./product-ui";
import { documentsOf, emptyRow, labelText, picturesOf, rowsOf, type KindColumn, type KindField, type KindInputs, type KindValue, type TableRow, type WorkKindView } from "./work-kinds";
import { codeText, WorkFailed } from "./work-ui";

const PAGE = 100;  // the most documents the server lists at once

type KindSelectProps = { kinds: readonly WorkKindView[]; value: string; onChange: (kindId: string) => void; name: string; manual?: string; label: string };

/** Every kind; one that cannot run for this project now stays in the list, switched off, with its reason below. */
export function KindSelect({ kinds, value, onChange, name, manual, label }: KindSelectProps): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const chosen = kinds.find((kind) => kind.id === value);
  const refused = kinds.filter((kind) => kind.refusal);
  return <div className="work-field"><label className="work-field">{label}<select className="control-input" name={name} value={value} onChange={(event) => onChange(event.target.value)}>
    {value && !chosen && <option value={value}>{kinds.length ? value : t("kind.reading")}</option>}
    {kinds.map((kind) => <option key={kind.id} value={kind.id} disabled={Boolean(kind.refusal) && kind.id !== value}>{labelText(kind.label, locale)}</option>)}
    {manual && <option value="">{manual}</option>}</select></label>
    {chosen && <small className="control-muted" data-testid="kind-help">{labelText(chosen.help, locale)} {t(chosen.runs === "LOCAL_MODEL" ? "kind.runs.model" : "kind.runs.tool")}</small>}
    {refused.map((kind) => <small key={kind.id} className="control-muted" data-testid="kind-refusal">{labelText(kind.label, locale)}: {codeText(t, "error", kind.refusal ?? "")}</small>)}
  </div>;
}

type KindFieldsProps = { auth: ControlAuth; projectId: string; kind: WorkKindView | undefined; values: KindInputs; onValues: (values: KindInputs) => void };

export function KindFields({ auth, projectId, kind, values, onValues }: KindFieldsProps): ReactElement | null {
  const locale = useContext(LocaleContext);
  if (!kind?.inputs.length) return null;
  return <>{kind.inputs.map((field) => {
    const change = (value: KindValue): void => onValues({ ...values, [field.name]: value });
    const value = values[field.name];
    const text = typeof value === "string" ? value : "";
    if (field.kind === "DOCUMENTS") return <DocumentsField key={field.name} auth={auth} projectId={projectId} field={field} value={value} onChange={change} />;
    if (field.kind === "PICTURES") return <PicturesField key={field.name} auth={auth} projectId={projectId} field={field} value={value} onChange={change} />;
    if (field.kind === "TABLE") return <TableField key={field.name} field={field} value={value} onChange={change} />;
    return <label key={field.name} className="work-field">{labelText(field.label, locale)}
      {field.kind === "CHOICE" ? <select className="control-input" name={`input-${field.name}`} value={text} onChange={(event) => change(event.target.value)}>
        {!field.required && <option value="" />}{field.choices.map((choice) => <option key={choice.value} value={choice.value}>{labelText(choice.label, locale)}</option>)}</select>
        : <TypedField field={field} text={text} onChange={change} />}
      {field.help && <small className="control-muted">{labelText(field.help, locale)}</small>}</label>;
  })}</>;
}

const ONE_LINE = 200;  // characters: a short text is one line, a pasted table or document gets more room
const LONG = 5_000;

function TypedField({ field, text, onChange }: { field: KindField; text: string; onChange: (value: string) => void }): ReactElement {
  const shared = { className: "control-input", name: `input-${field.name}`, value: text };
  if (field.kind === "NUMBER") return <input {...shared} type="number" min={field.minimum ?? 0} max={field.maximum} step="any" onChange={(event) => onChange(event.target.value)} />;
  if (field.maximum <= ONE_LINE) return <input {...shared} type="text" maxLength={field.maximum} onChange={(event) => onChange(event.target.value)} />;
  return <textarea {...shared} rows={field.maximum >= LONG ? 8 : 3} maxLength={field.maximum} onChange={(event) => onChange(event.target.value)} />;
}

type FieldProps = { field: KindField; value: KindValue | undefined; onChange: (value: KindValue) => void };

function DocumentsField({ auth, projectId, field, value, onChange }: FieldProps & { auth: ControlAuth; projectId: string }): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const [offset, setOffset] = useState(0);
  const found = useLoad(projectId ? () => listDocuments(auth, projectId, false, offset, PAGE) : null, [auth, projectId, offset]);
  const chosen = documentsOf(value);
  const usable = (item: KnowledgeDocument): boolean => fits(field, item.latest_version);
  const list = (found.data?.documents ?? []).filter(usable);
  const total = found.data?.total ?? 0;
  const toggle = (item: KnowledgeDocument): void => {
    if (chosen.some((one) => one.document_id === item.id)) return onChange(chosen.filter((one) => one.document_id !== item.id));
    const added = { document_id: item.id, version: item.latest_version?.ordinal ?? 1, title: item.title };
    onChange(field.maximum === 1 ? [added] : [...chosen, added]);
  };
  const pick = (item: KnowledgeDocument, version: number): void => onChange(chosen.map((one) => one.document_id === item.id ? { ...one, version } : one));
  return <fieldset className="product-capabilities" data-testid={`input-${field.name}`}><legend>{labelText(field.label, locale)} <small>{t("kind.documents.count", { count: chosen.length, max: field.maximum })}</small></legend>
    {field.help && <small className="control-muted">{labelText(field.help, locale)}</small>}
    {!projectId && <small className="control-muted">{t("work.cap.summarize.chooseProject")}</small>}
    {found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {found.data && !list.length && <small className="control-muted">{t(field.formats.length ? "kind.documents.noneOf" : "kind.documents.none", { formats: field.formats })}</small>}
    <div className="kind-documents">{list.map((item) => { const mine = chosen.find((one) => one.document_id === item.id);
      const latest = item.latest_version?.ordinal ?? 1;
      return <div key={item.id}><label><input type="checkbox" checked={Boolean(mine)} disabled={!mine && field.maximum > 1 && chosen.length >= field.maximum} onChange={() => toggle(item)} />
        {item.title} <small className="control-muted">{item.latest_version?.format} · {t("kind.documents.version", { version: mine?.version ?? latest })}{mine && mine.version !== latest && ` · ${t("kind.documents.newer", { version: latest })}`}</small></label>
        {mine && item.version_count > 1 && <VersionSelect auth={auth} projectId={projectId} field={field} item={item} version={mine.version} onChange={(version) => pick(item, version)} />}</div>; })}</div>
    {chosen.filter((one) => !list.some((item) => item.id === one.document_id)).map((one) => <label key={one.document_id}><input type="checkbox" checked onChange={() => onChange(chosen.filter((item) => item.document_id !== one.document_id))} />
      {one.title ?? one.document_id} <small className="control-muted">{t("kind.documents.version", { version: one.version })}</small></label>)}
    {total > PAGE && <div className="product-actions"><button className="control-button" type="button" disabled={!offset} onClick={() => setOffset(offset - PAGE)}>{t("kind.documents.previous")}</button>
      <button className="control-button" type="button" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>{t("kind.documents.next")}</button></div>}
  </fieldset>;
}

const fits = (field: KindField, version: Version | null): boolean => version?.text_status === "READY" && (!field.formats.length || field.formats.includes(version.format));

type VersionSelectProps = { auth: ControlAuth; projectId: string; field: KindField; item: KnowledgeDocument; version: number; onChange: (version: number) => void };

/** The versions that the project still has: an older one may have been removed, so the numbers can have gaps. */
function VersionSelect({ auth, projectId, field, item, version, onChange }: VersionSelectProps): ReactElement {
  const t = useT();
  const found = useLoad(() => getDocument(auth, projectId, item.id), [auth, projectId, item.id]);
  const kept = (found.data?.document.versions ?? []).filter((one) => fits(field, one)).map((one) => one.ordinal);
  if (found.error) return <WorkFailed error={found.error} onRetry={found.reload} />;
  return <select className="control-input" aria-label={t("kind.documents.chooseVersion", { title: item.title })} value={version} disabled={!found.data} onChange={(event) => onChange(Number(event.target.value))}>
    {(kept.includes(version) ? kept : [version, ...kept]).map((one) => <option key={one} value={one}>{t("kind.documents.version", { version: one })}</option>)}</select>;
}

/** Pictures of the project folder. The request keeps the exact file: one that changes later ends the step. */
function PicturesField({ auth, projectId, field, value, onChange }: FieldProps & { auth: ControlAuth; projectId: string }): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const found = useLoad(projectId ? () => pictureFiles(auth, projectId) : null, [auth, projectId]);
  const chosen = picturesOf(value).map((item) => item.path);
  const files = found.data?.files ?? [];
  const lost = found.data ? chosen.filter((path) => !files.some((file) => file.path === path)) : [];
  const toggle = (path: string): void => onChange((chosen.includes(path) ? chosen.filter((item) => item !== path) : [...chosen, path]).map((item) => ({ path: item })));
  return <fieldset className="product-capabilities" data-testid={`input-${field.name}`}><legend>{labelText(field.label, locale)} <small>{t("kind.documents.count", { count: chosen.length, max: field.maximum })}</small></legend>
    {field.help && <small className="control-muted">{labelText(field.help, locale)}</small>}
    {!projectId && <small className="control-muted">{t("work.cap.summarize.chooseProject")}</small>}
    {found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {found.data && !files.length && <small className="control-muted">{t("picture.noFiles")}</small>}
    <div className="kind-documents">{files.map((file) => <label key={file.path}><input type="checkbox" checked={chosen.includes(file.path)} disabled={!chosen.includes(file.path) && (file.too_large || chosen.length >= field.maximum)} onChange={() => toggle(file.path)} />
      {file.path}{file.too_large && <small className="control-muted"> {t("error.PICTURE_TOO_LARGE")}</small>}</label>)}
      {lost.map((path) => <label key={path}><input type="checkbox" checked onChange={() => toggle(path)} />{path} <small className="control-muted">{t("error.PICTURE_NOT_FOUND")}</small></label>)}</div>
  </fieldset>;
}

function TableField({ field, value, onChange }: FieldProps): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const rows = rowsOf(value);
  const set = (index: number, name: string, text: string): void => onChange(rows.map((row, at) => at === index ? { ...row, [name]: text } : row));
  const cell = (column: KindColumn, row: TableRow, index: number): ReactElement => <label key={column.name} className="work-field">{labelText(column.label, locale)}
    {column.choices.length ? <select className="control-input" name={`${field.name}-${index}-${column.name}`} value={row[column.name] ?? ""} onChange={(event) => set(index, column.name, event.target.value)}>
      {column.choices.map((choice) => <option key={choice.value} value={choice.value}>{labelText(choice.label, locale)}</option>)}</select>
      : <input className="control-input" name={`${field.name}-${index}-${column.name}`} maxLength={column.maximum} value={row[column.name] ?? ""} onChange={(event) => set(index, column.name, event.target.value)} />}</label>;
  return <fieldset className="product-capabilities" data-testid={`input-${field.name}`}><legend>{labelText(field.label, locale)}</legend>
    {field.help && <small className="control-muted">{labelText(field.help, locale)}</small>}
    {rows.map((row, index) => <div key={index} className="kind-row" role="group" aria-label={t("kind.row", { n: index + 1 })}><div className="work-fields">{field.columns.map((column) => cell(column, row, index))}</div>
      <button className="control-button" type="button" disabled={rows.length < 2} aria-label={t("kind.row.removeNamed", { n: index + 1 })} onClick={() => onChange(rows.filter((_, at) => at !== index))}>{t("kind.row.remove")}</button></div>)}
    <div className="product-actions"><button className="control-button" type="button" disabled={rows.length >= field.maximum} onClick={() => onChange([...rows, { ...emptyRow(field), ...choicesOf(field, rows.at(-1)) }])}>{t("kind.row.add")}</button></div>
  </fieldset>;
}

/** A new row keeps the list choices of the row above, because rows are usually entered in groups. */
function choicesOf(field: KindField, last: TableRow | undefined): TableRow {
  return last ? Object.fromEntries(field.columns.filter((column) => column.choices.length).map((column) => [column.name, last[column.name] ?? ""])) : {};
}
