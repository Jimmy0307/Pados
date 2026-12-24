// SPDX-License-Identifier: AGPL-3.0-only
// 擴充功能 (Extensions) page: programs that may ask PADOS, servers and skills PADOS may use, and optional runtimes, each
// with its real state and the command that changes it. It reads one route and writes nothing.
import { useState, type ReactElement, type ReactNode } from "react";
import { hasControlAuth } from "./control-auth";
import { clientCommands, readExtensions, runtimeCommands, serverCommands, skillCommands, stepCommand, toneOfExtension, type Extensions, type ExternalRuntime, type McpClient, type McpServer, type McpStep, type Part, type Skill } from "./extensions";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { Answer, type SectionProps } from "./operations-parts";
import { useLoad } from "./product-load";
import { Disabled, Section } from "./product-ui";
import { ServerText, StatusLabel } from "./status-label";
import { codeText, PageTitle } from "./work-ui";

type OpenApproval = { onOpenApproval: (approvalId: string) => void };

export function ExtensionsPage({ auth, onSessionLost, onOpenApproval }: SectionProps & OpenApproval): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const loaded = useLoad(allowed ? () => readExtensions(auth) : null, [auth], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  return <>
    <PageTitle title={"extensions.title"} detail={"extensions.detail"} onRefresh={loaded.reload} />
    <Answer loaded={loaded}>{(data) => <ExtensionsView data={data} onOpenApproval={onOpenApproval} />}</Answer>
  </>;
}

export function ExtensionsView({ data, onOpenApproval }: { data: Extensions } & OpenApproval): ReactElement {
  const t = useT();
  return <div className="integrations" data-testid="extensions">
    <p>{t("extensions.note")}</p>
    <Group id="clients" part={data.clients} add="pados mcp client add claude-code --project PROJECT_ID --token-file FILE">{(item: McpClient) => <ClientView key={item.name} item={item} />}</Group>
    <Group id="servers" part={data.servers} add="pados mcp server add NAME --project PROJECT_ID -- PROGRAM ARGUMENTS">{(item: McpServer) => <ServerView key={item.server_id} item={item} />}</Group>
    <Group id="steps" part={data.steps} add="pados mcp step propose SERVER TOOL --project PROJECT_ID --arguments-file FILE">{(item: McpStep) => <StepView key={item.step_id} item={item} onOpenApproval={onOpenApproval} />}</Group>
    <Group id="skills" part={data.skills} add="pados skill add FILE.md">{(item: Skill) => <SkillView key={item.name} item={item} />}</Group>
    <Group id="runtimes" part={data.runtimes}>{(item: ExternalRuntime) => <RuntimeView key={item.name} item={item} />}</Group>
  </div>;
}

function Group<Item>({ id, part, add, children }: { id: string; part: Part<Item>; add?: string; children: (item: Item) => ReactNode }): ReactElement {
  const t = useT();
  return <Section title={codeText(t, "extensions.group", id)} testId={`extensions-${id}`}>
    <p>{codeText(t, "extensions.about", id)}</p>
    {part.code && <p role="alert">{t("extensions.unreadable")} <ServerText value={part.code} /></p>}
    {!part.code && part.items.length === 0 && <p className="control-muted">{t("extensions.none")}</p>}
    {part.items.map(children)}
    {add && <Commands title={t("extensions.add")} commands={[add]} />}
  </Section>;
}

function StateLabel({ value }: { value: string }): ReactElement {
  const t = useT();
  return <span className={`control-status control-status-${toneOfExtension(value)}`} data-code={value} title={value}>{codeText(t, "extensions.state", value)}</span>;
}

function State({ value }: { value: string }): ReactElement {
  return <li><StateLabel value={value} /></li>;
}

function Entry({ name, children }: { name: string; children: ReactNode }): ReactElement {
  return <div className="integration-entry"><p><strong>{name}</strong></p>{children}</div>;
}

function Reach({ projects, level }: { projects: string[]; level: string | null }): ReactElement {
  const t = useT();
  return <>
    {level && <li><small>{t("extensions.level")}</small><StatusLabel value={level} /></li>}
    {projects.map((project) => <li key={project}><small>{t("extensions.project")}</small><code>{project}</code></li>)}
  </>;
}

function ClientView({ item }: { item: McpClient }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  return <Entry name={item.name}><ul className="res-list">
    <State value={item.state} />
    {item.scopes.map((scope) => <li key={scope}><code>{scope}</code><small>{codeText(t, "extensions.scope", scope)}</small></li>)}
    <Reach projects={item.project_ids} level={item.max_classification} />
    <li><small>{t("extensions.expires")}</small><span>{formatDate(item.expires_at)}</span></li>
  </ul><Commands commands={clientCommands(item)} /></Entry>;
}

function ServerView({ item }: { item: McpServer }): ReactElement {
  const t = useT();
  return <Entry name={item.server_id}><ul className="res-list">
    <State value={item.state} />
    <li><small>{item.transport}</small><code>{item.where}</code></li>
    <Reach projects={item.project_ids} level={item.max_classification} />
  </ul>
    {item.tools.length === 0 && <p className="control-muted">{t("extensions.noTools")}</p>}
    {item.tools.map((tool) => <div key={tool.name}><p><code>{tool.name}</code></p>
      <ul className="res-list"><State value={tool.state} />{tool.validated && <State value="VALIDATED" />}</ul></div>)}
    <Commands commands={serverCommands(item)} /></Entry>;
}

function StepView({ item, onOpenApproval }: { item: McpStep } & OpenApproval): ReactElement {
  const t = useT();
  return <Entry name={`${item.server_id} / ${item.tool}`}>
    <ul className="res-list"><State value={item.status} />{item.code && <li><ServerText value={item.code} /></li>}<Reach projects={[item.project_id]} level={null} /></ul>
    {item.status === "PROPOSED" && <button className="control-button" type="button" onClick={() => onOpenApproval(item.approval_id)}>{t("extensions.openApproval")}</button>}
    <Commands commands={[stepCommand(item)]} />
  </Entry>;
}

function SkillView({ item }: { item: Skill }): ReactElement {
  const t = useT();
  return <Entry name={`${item.name} ${item.version}`}>
    <p><ServerText value={item.purpose} /></p>
    <ul className="res-list">
      {item.projects.length === 0 && <State value="NOT_ENABLED" />}
      {item.projects.map((project) => <li key={project.project_id}><StateLabel value={project.state} /><code>{project.project_id}</code></li>)}
      <li><small>{t("extensions.licence")}</small><span>{item.licence}</span></li>
      <li><small>{t("extensions.source")}</small><span>{item.source}</span></li>
      {item.requires.length > 0 && <li><small>{t("extensions.requires")}</small><span>{item.requires.join(", ")}</span></li>}
      <li><small>{t("extensions.digest")}</small><code>{item.sha256.slice(0, 12)}</code></li>
    </ul><Commands commands={skillCommands(item)} /></Entry>;
}

function RuntimeView({ item }: { item: ExternalRuntime }): ReactElement {
  const t = useT();
  return <Entry name={codeText(t, "extensions.runtime", item.name)}><ul className="res-list">
    <State value={item.state} /><State value={item.evidence} /><Reach projects={item.project_ids} level={item.max_classification} />
  </ul><Commands commands={runtimeCommands(item)} /></Entry>;
}

function Commands({ commands, title }: { commands: string[]; title?: string }): ReactElement | null {
  const t = useT();
  const [copied, setCopied] = useState("");
  if (commands.length === 0) return null;
  // Without clipboard access the text stays selectable.
  const copy = (text: string) => { void navigator.clipboard?.writeText(text).then(() => setCopied(text), () => setCopied("")); };
  return <details><summary>{title ?? t("extensions.commands")}</summary>{commands.map((text) => <div className="ops-command" key={text}><pre tabIndex={0}><code>{text}</code></pre>
    <button className="control-button" type="button" aria-label={t("extensions.copyNamed", { command: text })} onClick={() => copy(text)}>{t(copied === text ? "extensions.copied" : "extensions.copy")}</button></div>)}</details>;
}
