// SPDX-License-Identifier: AGPL-3.0-only
// The sections of the settings page, in order. To add one: a row with its title and either ``render`` (the section is
// shown inside the page) or ``page`` (a link to a page of its own). Nothing else has to change.
import type { ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { DisplaySection, StoredSection } from "./settings-parts";
import { SpendingPanel } from "./spending-panel";
import type { MessageKey } from "./i18n";
import type { Page } from "./navigation";
import type { SettingsView } from "./work-types";

export type SettingsContext = { auth: ControlAuth; view: SettingsView | null; onView: (view: SettingsView) => void; onReload: () => void; onSessionLost?: (error: unknown) => void };
export type SettingsSection = { id: string; title: MessageKey; detail?: MessageKey; render?: (context: SettingsContext) => ReactElement; page?: Page };

const stored = (id: string, title: MessageKey, detail?: MessageKey): SettingsSection => ({ id, title, detail, render: (context) => <StoredSection id={id} context={context} /> });

export const SETTINGS_SECTIONS: readonly SettingsSection[] = [
  { id: "display", title: "settings.section.display", detail: "settings.section.display.detail", render: () => <DisplaySection /> },
  stored("general", "settings.section.general"),
  stored("work", "settings.section.work"),
  stored("sessions", "settings.section.sessions"),
  stored("storage", "settings.section.storage"),
  stored("optional", "settings.section.optional"),
  { id: "spending", title: "settings.section.spending", render: (context) => <SpendingPanel auth={context.auth} /> },
  stored("protected", "settings.section.protected", "settings.section.protected.detail"),
  { id: "providers", title: "nav.providers", detail: "settings.section.providers.detail", page: "providers" },
  { id: "integrations", title: "nav.integrations", detail: "settings.section.integrations.detail", page: "integrations" },
  { id: "extensions", title: "nav.extensions", detail: "settings.section.extensions.detail", page: "extensions" },
  { id: "knowledge", title: "nav.knowledge", detail: "settings.section.knowledge.detail", page: "knowledge" },
  { id: "operations", title: "nav.operations", detail: "settings.section.operations.detail", page: "operations" },
  { id: "resources", title: "nav.resources", detail: "settings.section.resources.detail", page: "resources" },
  { id: "identity", title: "nav.identity", detail: "settings.section.identity.detail", page: "identity" },
];
