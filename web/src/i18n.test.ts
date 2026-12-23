// SPDX-License-Identifier: AGPL-3.0-only
// Both languages stay complete: the same keys, the same {placeholders}, no key defined twice; and the pages take their
// visible text from the catalogue, so no English sentence is left behind when the page is in zh-TW (the default).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import { describe, expect, it } from "vitest";
import { CATALOGUE_MODULES, englishKeys, missingTranslations, translate } from "./i18n";
import { RichText } from "./i18n/page-locale";

const placeholders = (text: string): string[] => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort();

describe("the message catalogues", () => {
  it("have the same keys in both languages, each defined once", () => {
    expect(missingTranslations("zh-TW")).toEqual([]);
    expect(missingTranslations("en")).toEqual([]);
    const defined = Object.values(CATALOGUE_MODULES).flatMap((module) => Object.keys(module));
    expect(defined.length).toBe(new Set(defined).size);
    expect(defined.length).toBe(englishKeys().length);
  });

  it("have the same placeholders in both languages", () => {
    const different = englishKeys().filter((key) =>
      placeholders(translate("en", key)).join() !== placeholders(translate("zh-TW", key)).join());
    expect(different).toEqual([]);
  });

  it("fill a sentence's placeholders with elements in either word order", () => {
    const html = renderToStaticMarkup(createElement(RichText, { text: "在 {place} 執行 {command}。{other}",
      parts: { command: createElement("code", null, "x"), place: "這裡" } }));
    expect(html).toBe("在 這裡 執行 <code>x</code>。{other}");
  });
});

// Text a person sees: JSX text, visible attributes, and any string or template that reads like an English phrase.
const VISIBLE_ATTRIBUTES = new Set(["aria-label", "placeholder", "title", "alt", "label", "detail", "empty"]);
const WORD = /[A-Za-z]{2,}/;
const PHRASE = /[A-Za-z]{2,}[,;:]? [a-z]{2,}/;
const CHINESE = /[\u4e00-\u9fff]/;
// Names, and values that are not messages: the product's name, the device labels sent to the server as data, the
// technical detail of errors that are matched by their code (http.ts describes them), a command or pattern the user
// types, a file type and a CSS value.
const ALLOWED = new Set(["PADOS", "XXXXX-XXXXX", "https://pados.example.com", "Edge browser", "Firefox browser", "Chrome browser", "Safari browser",
  "pados device pair", "pados model revoke", "PDF", "top left"]);

function hardCodedText(name: string, source: string): string[] {
  const file = ts.createSourceFile(name, source, ts.ScriptTarget.ES2022, true, name.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const found: string[] = [];
  const report = (node: ts.Node, text: string) => {
    if (!ALLOWED.has(text.trim())) found.push(`${name}:${file.getLineAndCharacterOfPosition(node.getStart()).line + 1} ${text.trim()}`);
  };
  const visit = (node: ts.Node): void => {
    if (ts.isImportDeclaration(node) || ts.isTypeNode(node)) return;
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.SuperKeyword) return;  // an error's own message
    if (ts.isNewExpression(node) && node.expression.getText() === "Error") return;  // matched by code, see above
    if (ts.isCallExpression(node) && node.expression.getText() === "invalid") return;
    if (ts.isJsxAttribute(node)) {
      const attribute = node.name.getText();
      if (attribute === "className") return;
      if (VISIBLE_ATTRIBUTES.has(attribute) && node.initializer && ts.isStringLiteral(node.initializer)
        && (WORD.test(node.initializer.text) || CHINESE.test(node.initializer.text))) report(node, node.initializer.text);
    }
    if (ts.isJsxText(node) && (WORD.test(node.text) || CHINESE.test(node.text))) report(node, node.text);
    const literal = ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node);
    if (literal && !(node.parent && ts.isJsxAttribute(node.parent)) && (PHRASE.test(node.text) || CHINESE.test(node.text))) report(node, node.text);
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
}

describe("the pages' own text", () => {
  const sources = import.meta.glob([
    "./main.tsx", "./control-center.tsx", "./control-actions.tsx", "./identity-panel.tsx", "./enterprise-panel.tsx",
    "./compute-nodes-panel.tsx", "./sso-panel.tsx", "./remote-main.tsx", "./remote-console.tsx", "./identity.ts", "./sso.ts",
    "./chat-page.tsx", "./chat-answer.tsx", "./chat-form.tsx", "./models-page.tsx", "./usage-page.tsx", "./provider-setup.tsx",
    "./page-links.ts", "./remote-api.ts", "./authorization.ts", "./control-auth.ts", "./project-placeholder.ts", "./http.ts",
    "./knowledge-page.tsx", "./knowledge-import.tsx", "./knowledge-documents.tsx", "./knowledge-search.tsx",
    "./knowledge-relationships.tsx", "./knowledge-action.tsx", "./knowledge-view.ts", "./integrations.ts", "./integrations-page.tsx",
    "./ai-options-api.ts", "./command-text.tsx", "./spending-panel.tsx", "./exclusive-panel.tsx", "./model-advice.tsx", "./cloud-offer.tsx",
    "./cloud-provider.tsx",
  ], { query: "?raw", import: "default", eager: true }) as Record<string, string>;

  it("finds hard-coded text when there is some", () => {
    expect(hardCodedText("x.tsx", 'const a = <p title="Close it">Hello</p>; const b = busy ? "Saving the file" : `${n} files selected`; const c = "已完成";'))
      .toHaveLength(5);
    expect(hardCodedText("x.tsx", 'const a = <p className="rc-note big">{t("remote.intro")}</p>;')).toEqual([]);
  });

  it("comes from the catalogue", () => {
    expect(Object.keys(sources)).toHaveLength(39);
    expect(Object.entries(sources).flatMap(([name, source]) => hardCodedText(name, source))).toEqual([]);
  });
});
