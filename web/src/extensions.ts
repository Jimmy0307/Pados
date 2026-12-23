// SPDX-License-Identifier: AGPL-3.0-only
// 擴充功能 (Extensions): the read route and the commands. The page has no write call: each change gives a program access or
// takes it away, and a person makes it at the terminal of the PADOS computer.
import type { ControlAuth } from "./control-auth";
import { controlRequest } from "./control-actions";

export type Part<Item> = { code: string | null; items: Item[] };
export type McpClient = { name: string; state: string; scopes: string[]; project_ids: string[]; max_classification: string; expires_at: string };
export type McpTool = { name: string; state: string; validated: boolean };
export type McpServer = { server_id: string; transport: string; where: string; state: string; project_ids: string[]; max_classification: string; discovered_at: string | null; tools: McpTool[] };
export type McpStep = { step_id: string; server_id: string; tool: string; project_id: string; status: string; code: string | null; approval_id: string };
export type Skill = { name: string; version: string; purpose: string; inputs: string[]; requires: string[]; licence: string; source: string; sha256: string; projects: { project_id: string; state: string }[] };
export type ExternalRuntime = { name: string; state: string; evidence: string; project_ids: string[]; max_classification: string | null; expected_version: string | null };
export type Extensions = { clients: Part<McpClient>; servers: Part<McpServer>; steps: Part<McpStep>; skills: Part<Skill>; runtimes: Part<ExternalRuntime> };

export function readExtensions(auth: ControlAuth, fetcher?: typeof fetch): Promise<Extensions> {
  return controlRequest<Extensions>("/control/extensions", auth, {}, fetcher);
}

const GOOD: ReadonlySet<string> = new Set(["ACTIVE", "ENABLED", "AUTHORISED", "VALIDATED", "COMPLETED"]);
const LOOK: ReadonlySet<string> = new Set(["CHANGED", "EXPIRED", "PROPOSED", "RUNNING", "NOT_LIVE_VALIDATED"]);

export function toneOfExtension(value: string): "ok" | "warning" | "error" | "unknown" {
  return GOOD.has(value) ? "ok" : LOOK.has(value) ? "warning" : value === "FAILED" ? "error" : "unknown";
}

/** A name a stranger chose may only stand in a command when no shell reads anything into it. */
export function inCommand(name: string, mark: string): string {
  return /^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(name) ? name : `<${mark}>`;
}

/** The words of one command of the PADOS terminal program; they are the same in every language. */
export function command(...words: string[]): string {
  return ["pados", ...words].join(" ");
}

const toolName = (tool: McpTool): string => inCommand(tool.name, "TOOL");

export function clientCommands(item: McpClient): string[] {
  return item.state === "REVOKED" ? [] : [command("mcp", "client", "revoke", inCommand(item.name, "NAME"))];
}

export function serverCommands(item: McpServer): string[] {
  const id = inCommand(item.server_id, "SERVER");
  if (item.state === "DISABLED") return [command("mcp", "server", "enable", id), command("mcp", "server", "remove", id)];
  const open = item.tools.filter((tool) => tool.state === "DISCOVERED" || tool.state === "CHANGED");
  return [command("mcp", "server", "discover", id), ...open.map((tool) => command("mcp", "tool", "approve", id, toolName(tool))), command("mcp", "server", "disable", id)];
}

export function skillCommands(item: Skill): string[] {
  const name = inCommand(item.name, "NAME");
  const changed = item.projects.filter((project) => project.state === "CHANGED");
  return [command("skill", "show", name), ...(changed.length ? changed.map((project) => project.project_id) : ["PROJECT_ID"]).map((project) => command("skill", "enable", name, "--project", project))];
}

export function runtimeCommands(item: ExternalRuntime): string[] {
  const setter = item.name === "rea" ? "set-rea" : "set-openmaic";
  if (item.state === "NOT_CONFIGURED") return [command("external", setter, "--help")];
  return item.state === "DISABLED" ? [command("external", "enable", item.name)] : [command("external", "health", item.name), command("external", "disable", item.name)];
}

export function stepCommand(item: McpStep): string {
  return command("mcp", "step", item.status === "PROPOSED" ? "run" : "show", item.step_id);
}
