// SPDX-License-Identifier: AGPL-3.0-only
// 外部整合 (External integrations): the read route and the templates. The page has no write call: who may sign in, who may
// approve and which scanner runs are files that the operator writes. Everything a person types stays in the page.
import type { ControlAuth } from "./control-auth";
import { controlRequest } from "./control-actions";

export type Missing = { code: string; name: string };
export type Entry = { entry_id: string; state: string; code: string | null; reason: string | null; missing: Missing[]; facts: Record<string, string | number | boolean> };
export type InputField = { name: string; example: string; pattern: string; value: string };
export type Template = { template_id: string; format: string; text: string };
export type Integration = {
  integration_id: string; label: string; live: string; evidence: string[]; runbook: string; acceptance: string;
  templates: Template[]; fields: InputField[]; edited_on: string | null; state: string; entries: Entry[];
};
export type Integrations = { runbook: string; integrations: Integration[] };
export type Values = Record<string, string>;

export function readIntegrations(auth: ControlAuth, fetcher?: typeof fetch): Promise<Integrations> {
  return controlRequest<Integrations>("/control/integrations", auth, {}, fetcher);
}

/** The form of a value, checked as the server's own pattern says. An empty value is not wrong: its mark stays. */
export function fits(field: InputField, value: string): boolean {
  return !value || new RegExp(`^(?:${field.pattern})$`).test(value);
}

/** The template with every fitting value filled in. A missing or unfitting one keeps its mark, so it cannot be overlooked. */
export function fill(template: Template, fields: readonly InputField[], values: Values): string {
  const typed = new Map(fields.map((field) => [field.name, { field, value: (values[field.name] ?? field.value).trim() }]));
  return template.text.replace(/<([a-z_]+)>/g, (mark: string, name: string) => {
    const found = typed.get(name);
    if (!found || !found.value || !fits(found.field, found.value)) return mark;
    return template.format === "json" ? JSON.stringify(found.value).slice(1, -1) : found.value;
  });
}

/** Only a refusal is red and only "not live" is yellow. Nothing here is green: a configuration or a stand-in proves nothing. */
export function toneOfIntegration(value: string): "error" | "warning" | "unknown" {
  return value === "INVALID" ? "error" : value === "NOT_LIVE_VALIDATED" ? "warning" : "unknown";
}
