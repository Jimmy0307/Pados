// SPDX-License-Identifier: AGPL-3.0-only
// 外部整合 (External integrations) page: for each outside service what is set up, what is missing, the label with its
// evidence, the configuration to copy and the command that tests the real service. It reads; it changes nothing.
import { useState, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import { fill, fits, readIntegrations, toneOfIntegration, type Entry, type InputField, type Integration, type Integrations, type Template, type Values } from "./integrations";
import { Answer, type SectionProps } from "./operations-parts";
import { useLoad } from "./product-load";
import { Disabled, Section } from "./product-ui";
import { codeText, PageTitle } from "./work-ui";
import { StatusLabel } from "./status-label";

type OpenModels = { onOpenModels: () => void };

export function IntegrationsPage({ auth, onSessionLost, onOpenModels }: SectionProps & OpenModels): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const loaded = useLoad(allowed ? () => readIntegrations(auth) : null, [auth], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  return <>
    <PageTitle title={"integrations.title"} detail={"integrations.detail"} onRefresh={loaded.reload} />
    <Answer loaded={loaded}>{(data) => <IntegrationsView data={data} onOpenModels={onOpenModels} />}</Answer>
  </>;
}

export function IntegrationsView({ data, onOpenModels }: { data: Integrations } & OpenModels): ReactElement {
  const t = useT();
  return <div className="integrations" data-testid="integrations">
    <p>{t("integrations.note")}</p><p>{t("integrations.live")}</p>
    {data.integrations.map((item) => <Card key={item.integration_id} item={item} runbook={data.runbook} onOpenModels={onOpenModels} />)}
  </div>;
}

function Badge({ prefix, value }: { prefix: string; value: string }): ReactElement {
  const t = useT();
  return <li><span className={`control-status control-status-${toneOfIntegration(value)}`} data-code={value} title={value}>{codeText(t, `${prefix}.short`, value)}</span><small>{codeText(t, prefix, value)}</small></li>;
}

function Card({ item, runbook, onOpenModels }: { item: Integration; runbook: string } & OpenModels): ReactElement {
  const t = useT();
  const name = codeText(t, "integrations.name", item.integration_id);
  return <Section title={name} testId={`integration-${item.integration_id}`}>
    <p>{codeText(t, "integrations.about", item.integration_id)}</p>
    <ul className="res-list">
      <Badge prefix="integrations.state" value={item.state} />
      <Badge prefix="integrations.label" value={item.label} />
      <Badge prefix="integrations.label" value={item.live} />
    </ul>
    {item.entries.map((entry) => <EntryView key={entry.entry_id} entry={entry} />)}
    {item.edited_on === "providers" && <button className="control-button" type="button" onClick={onOpenModels}>{t("integrations.edit")}</button>}
    <Configuration item={item} name={name} />
    <details><summary>{t("integrations.evidence")}</summary><ul className="integration-paths">{item.evidence.map((path) => <li key={path}><code>{path}</code></li>)}</ul></details>
    <p>{t("integrations.runbook")} <code>{item.runbook}</code></p>
    <Copyable title={t("integrations.acceptance")} text={item.acceptance} label={t("integrations.copyNamed", { name: t("integrations.acceptance"), integration: name })} />
    <p className="control-muted">{t("integrations.acceptance.runbook", { path: runbook })}</p>
  </Section>;
}

function factText(t: Translate, value: string | number | boolean): string {
  return typeof value === "boolean" ? t(value ? "integrations.yes" : "integrations.no") : String(value);
}

function EntryView({ entry }: { entry: Entry }): ReactElement {
  const t = useT();
  const facts = Object.entries(entry.facts);
  return <div className="integration-entry">
    <p><strong>{entry.entry_id}</strong> <StatusLabel value={entry.state} tone={toneOfIntegration(entry.state)} /></p>
    {entry.code && <p role="alert"><code>{entry.code}</code>{entry.reason && <> <code>{entry.reason}</code></>}</p>}
    {entry.missing.length > 0 && <><small>{t("integrations.missing")}</small>
      <ul className="res-list">{entry.missing.map((item) => <li key={`${item.code}${item.name}`}>{item.name && <code>{item.name}</code>}<span>{codeText(t, "integrations.missing", item.code)}</span></li>)}</ul></>}
    {facts.length > 0 && <ul className="res-list">{facts.map(([key, value]) => <li key={key}><small>{codeText(t, "integrations.fact", key)}</small><span>{factText(t, value)}</span></li>)}</ul>}
  </div>;
}

function Configuration({ item, name }: { item: Integration; name: string }): ReactElement {
  const t = useT();
  const [values, setValues] = useState<Values>(() => Object.fromEntries(item.fields.map((field) => [field.name, field.value])));
  const set = (field: string, value: string) => setValues((previous) => ({ ...previous, [field]: value }));
  return <details className="integration-config"><summary>{t("integrations.configure")}</summary>
    <p className="control-muted">{t("integrations.configure.help")}</p>
    <div className="integration-fields">{item.fields.map((field) => <Input key={field.name} field={field} scope={item.integration_id} value={values[field.name] ?? ""} onChange={(value) => set(field.name, value)} />)}</div>
    {item.templates.map((template: Template) => <Copyable key={template.template_id} title={template.template_id} text={fill(template, item.fields, values)}
      label={t("integrations.copyNamed", { name: template.template_id, integration: name })} />)}
  </details>;
}

function Input({ field, scope, value, onChange }: { field: InputField; scope: string; value: string; onChange: (value: string) => void }): ReactElement {
  const t = useT();
  const good = fits(field, value.trim());
  const hint = `${scope}-${field.name}-hint`;
  return <label className="work-field"><span>{field.name}</span>
    <input className="control-input" type="text" name={`${scope}-${field.name}`} value={value} placeholder={field.example} autoComplete="off" spellCheck={false}
      aria-invalid={!good} aria-describedby={good ? undefined : hint} onChange={(event) => onChange(event.target.value)} />
    {!good && <small id={hint} role="alert">{t("integrations.input.bad", { example: field.example })}</small>}</label>;
}

function Copyable({ title, text, label }: { title: string; text: string; label: string }): ReactElement {
  const t = useT();
  const [copied, setCopied] = useState("");
  // Without clipboard access the text stays selectable. Changed text is not "copied" any more.
  const copy = () => { void navigator.clipboard?.writeText(text).then(() => setCopied(text), () => setCopied("")); };
  return <div className="ops-command"><small>{title}</small><pre tabIndex={0}><code>{text}</code></pre>
    <button className="control-button" type="button" aria-label={label} onClick={copy}>{t(copied === text ? "integrations.copied" : "integrations.copy")}</button></div>;
}
