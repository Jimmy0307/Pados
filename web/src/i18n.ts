// SPDX-License-Identifier: AGPL-3.0-only
// A small message catalogue for the product work loop: Traditional Chinese (zh-TW) first, English in full through
// the page's language switch. Technical terms (TaskLoop, ResultCandidate, WebAuthn, step-up, Evidence, SHA-256) stay
// in English on purpose. No dependency; the chosen locale is one of the two kept preferences (./preferences.ts).
// Each surface keeps its messages in ./i18n/*.ts, merged here with type safety:
// a zh-TW message missing from any of them does not compile.
import { createContext, useContext } from "react";
import { actionsEn, actionsZhTW } from "./i18n/actions";
import { controlEn, controlZhTW } from "./i18n/control";
import { corpusEn, corpusZhTW } from "./i18n/corpus";
import { identityEn, identityZhTW } from "./i18n/identity";
import { everydayEn, everydayZhTW } from "./i18n/everyday";
import { extensionsEn, extensionsZhTW } from "./i18n/extensions";
import { integrationsEn, integrationsZhTW } from "./i18n/integrations";
import { keysEn, keysZhTW } from "./i18n/keys";
import { knowledgeEn, knowledgeZhTW } from "./i18n/knowledge";
import { libraryEn, libraryZhTW } from "./i18n/library";
import { memoryEn, memoryZhTW } from "./i18n/memory";
import { operationsEn, operationsZhTW } from "./i18n/operations";
import { planningEn, planningZhTW } from "./i18n/planning";
import { productEn } from "./i18n/product-en";
import { productZhTW } from "./i18n/product-zh-tw";
import { remoteEn, remoteZhTW } from "./i18n/remote";
import { automationEn, automationZhTW } from "./i18n/automation";
import { codesEn, codesZhTW } from "./i18n/codes";
import { shellEn, shellZhTW } from "./i18n/shell";
import { factoryEn, factoryZhTW } from "./i18n/factory";
import { executionEn, executionZhTW } from "./i18n/execution";
import { engineEn, engineZhTW } from "./i18n/engine";
import { languageServersEn, languageServersZhTW } from "./i18n/language-servers";
import { kindsEn, kindsZhTW } from "./i18n/kinds";
import { workEn, workZhTW } from "./i18n/work";
import { devicesEn, devicesZhTW } from "./i18n/devices";
import { aiOptionsEn, aiOptionsZhTW } from "./i18n/ai-options";
import { picturesEn, picturesZhTW } from "./i18n/pictures";
import { localModelsEn, localModelsZhTW } from "./i18n/local-models";
import { runtimeEn, runtimeZhTW } from "./i18n/runtime";

export type Locale = "zh-TW" | "en";
export const DEFAULT_LOCALE: Locale = "zh-TW";
/** A list of names is joined the way the language does it. */
export type Params = Record<string, string | number | readonly string[]>;
const LIST_SEPARATOR: Record<Locale, string> = { "zh-TW": "、", en: ", " };

const en = { ...productEn, ...actionsEn, ...controlEn, ...corpusEn, ...identityEn, ...integrationsEn, ...extensionsEn, ...keysEn, ...knowledgeEn, ...libraryEn, ...memoryEn, ...remoteEn, ...workEn, ...executionEn, ...kindsEn, ...engineEn, ...languageServersEn, ...operationsEn, ...runtimeEn, ...picturesEn, ...planningEn, ...aiOptionsEn, ...codesEn, ...shellEn, ...automationEn, ...factoryEn, ...everydayEn, ...devicesEn, ...localModelsEn } as const;

export type MessageKey = keyof typeof en;

const zhTW: Record<MessageKey, string> = { ...productZhTW, ...actionsZhTW, ...controlZhTW, ...corpusZhTW, ...identityZhTW, ...integrationsZhTW, ...extensionsZhTW, ...keysZhTW, ...knowledgeZhTW, ...libraryZhTW, ...memoryZhTW, ...remoteZhTW, ...workZhTW, ...executionZhTW, ...kindsZhTW, ...engineZhTW, ...languageServersZhTW, ...operationsZhTW, ...runtimeZhTW, ...picturesZhTW, ...planningZhTW, ...aiOptionsZhTW, ...codesZhTW, ...shellZhTW, ...automationZhTW, ...factoryZhTW, ...everydayZhTW, ...devicesZhTW, ...localModelsZhTW };

const catalogues: Record<Locale, Record<MessageKey, string>> = { "zh-TW": zhTW, en };

/** The catalogue modules by surface (the tests check that no key is defined twice). */
export const CATALOGUE_MODULES = { productEn, actionsEn, controlEn, corpusEn, identityEn, integrationsEn, extensionsEn, keysEn, knowledgeEn, libraryEn, memoryEn, remoteEn, workEn, executionEn, kindsEn, engineEn, languageServersEn, operationsEn, runtimeEn, picturesEn, planningEn, aiOptionsEn, codesEn, shellEn, automationEn, factoryEn, everydayEn, devicesEn, localModelsEn } as const;

export function hasMessage(key: string): key is MessageKey {
  return Object.prototype.hasOwnProperty.call(en, key);
}

/** The message in ``locale``, or the key itself when it is not a message; ``{name}`` placeholders take ``params``. */
export function translate(locale: Locale, key: MessageKey, params: Params = {}): string {
  const template: string = catalogues[locale][key] ?? key;
  return template.replace(/\{(\w+)\}/g, (whole, name: string) => {
    const value = params[name];
    if (value === undefined) return whole;
    return typeof value === "object" ? value.join(LIST_SEPARATOR[locale]) : String(value);
  });
}

export type Translate = (key: MessageKey, params?: Params) => string;

/** ``translate`` for one locale, for code outside a component (and tests). */
export function translator(locale: Locale): Translate {
  return (key, params) => translate(locale, key, params);
}

export const LocaleContext = createContext<Locale>(DEFAULT_LOCALE);

export function useT(): Translate {
  const locale = useContext(LocaleContext);
  return translator(locale);
}

export function englishKeys(): MessageKey[] {
  return Object.keys(en) as MessageKey[];
}

export function missingTranslations(locale: Locale): MessageKey[] {
  return englishKeys().filter((key) => catalogues[locale][key] === undefined);
}
