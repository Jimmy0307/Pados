// SPDX-License-Identifier: AGPL-3.0-only
// Spending limits, the cloud offer, the cloud form and the size estimate: nothing is invented and nothing goes by itself.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { limitFrom, type CloudOffer, type CloudOffers } from "./ai-options-api";
import { CloudPanel } from "./cloud-offer";
import { cloudApiFrom } from "./cloud-provider";
import { LocaleContext } from "./i18n";
import { roughTokens } from "./model-advice";

const html = (element: ReactElement) => renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
const offer: CloudOffer = { offer_id: "o1", provider_id: "acme", provider_name: "Acme", model: "big", destination: "https://api.example.com",
  leaves: { earlier_turns: 2, summary: false, estimated_tokens: 900, documents: ["docs/plan.md"], left_out: 0 },
  classification: { project: "INTERNAL", highest_that_may_leave: "INTERNAL", permitted: true },
  cost: { basis: "UNKNOWN", currency: null, likely: null, most: null, used: null, limit: null, limit_currency: null, month: "2026-12", refusal: null } };
const panel = (found: Partial<CloudOffers>) => html(createElement(CloudPanel, { busy: false, onApprove: () => undefined, onClose: () => undefined,
  found: { offers: [offer], reasons: ["NO_LOCAL_MODEL"], refusal: null, local: [], classification: "INTERNAL", ...found } }));

describe("a spending limit", () => {
  it("is what the owner typed, and zero is a limit", () => {
    expect(limitFrom({ provider: "acme", currency: "usd", amount: "0" })).toEqual({ provider_id: "acme", currency: "USD", amount: "0" });
  });
  it.each([{ provider: "" }, { currency: "$" }, { amount: "" }, { amount: "-1" }, { amount: "1e3" }])("refuses %o", (change) => {
    expect(limitFrom({ provider: "acme", currency: "USD", amount: "5", ...change })).toBeNull();
  });
});

describe("the cloud offer", () => {
  it("shows what leaves and an unknown cost as unknown, and cannot be sent before a person agrees", () => {
    const shown = panel({});
    expect(shown).toContain("https://api.example.com");
    expect(shown).toContain("docs/plan.md");
    expect(shown).toContain("Cost unknown");
    expect(shown).toMatch(/<button[^>]*disabled=""[^>]*>Send this one question/);
  });
  it("has no send button when the limit refuses it or the data must stay", () => {
    expect(panel({ offers: [{ ...offer, cost: { ...offer.cost, refusal: "SPENDING_LIMIT_REACHED" } }] })).not.toContain("Send this one question");
    const stays = panel({ offers: [], reasons: [], refusal: "CLASSIFICATION_STAYS_LOCAL" });
    expect(stays).toContain("never leaves this computer");
    expect(stays).not.toContain("Send this one question");
  });
});

describe("the cloud form", () => {
  const form = { id: "acme", name: "", url: "https://api.example.com/v1", env: "ACME_API_KEY", context: "32000", output: "1024", field: "max_tokens" as const, temperature: true, level: "PUBLIC" as const };
  it("makes a request with the name of the key", () => {
    expect(cloudApiFrom(form, [])).toMatchObject({ api: { provider_id: "acme", auth_env: "ACME_API_KEY", context_tokens: 32000, max_classification: "PUBLIC" } });
  });
  it("refuses a key in place of its name, plain http, a user name in the address and a taken name", () => {
    expect(cloudApiFrom({ ...form, env: "sk-not-a-name" }, [])).toEqual({ problem: "error.PROVIDER_AUTH_ENV_NAME_INVALID" });
    for (const url of ["http://api.example.com", "https://user:pw@api.example.com", "https://api.example.com?key=1"]) {
      expect(cloudApiFrom({ ...form, url }, [])).toEqual({ problem: "error.PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS" });
    }
    expect(cloudApiFrom(form, ["acme"])).toEqual({ problem: "providers.add.exists" });
  });
});

it("a text's size counts each Chinese character", () => {
  expect(roughTokens("你好嗎")).toBe(3);
  expect(roughTokens("abcdef")).toBe(2);
});
