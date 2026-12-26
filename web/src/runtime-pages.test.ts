// SPDX-License-Identifier: AGPL-3.0-only
// Models, prices and provider set-up: the page shows the exact terminal command and never offers to authorize.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { HttpError } from "./http";
import { LocaleContext } from "./i18n";
import { ModelCard } from "./models-page";
import { usesFrom } from "./provider-setup";
import { formFrom, updateFrom } from "./providers-view";
import type { ProviderSettings } from "./providers-api";
import { priceFrom, type ModelRow } from "./runtime-api";

const row: ModelRow = { model: "qwen3:8b", digest: "sha256:" + "a".repeat(64), loaded: null, governance: "MEASURED_NOT_AUTHORIZED", profile_id: "mcp-1", reasons: [], authorized_by: [],
  authority: "MEASURED_PROFILE", explanation: "", model_ref: "ollama/qwen3:8b@sha256:aa", provider_id: "ollama-local", provider_kind: "ollama", provider_name: "Ollama", identity: "RUNTIME_REPORTED", checked_at: null,
  next: { step: "AUTHORIZE", command: "pados model authorize ollama/qwen3:8b@sha256:aa --project <project id>", code: null } };
const card = (value: ModelRow, allowed: string[] = []) => renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, createElement(ModelCard, { row: value,
  registrations: [{ node_id: "n", node_name: "n", authorized: true, max_classification: "INTERNAL", project_ids: ["p1"], allowed_models: allowed }] })));

describe("a model card", () => {
  it("shows the exact command and has no authorize button", () => {
    const html = card(row);
    expect(html).toContain("pados model authorize ollama/qwen3:8b@sha256:aa --project &lt;project id&gt;");
    expect(html).toContain("A person must confirm this at the terminal");
    expect(html.match(/<button/g)).toHaveLength(1);  // Copy
  });

  it("says what kind of number the measured memory is, and that an old one needs a new measurement", () => {
    const memory = { mib: 4294, basis: "OWN_MEMORY", at_least_mib: 3365, measure_again: false, command: null } as const;
    expect(card({ ...row, memory })).toContain("at most 4294 MiB, at least 3365 MiB");
    const old = card({ ...row, memory: { mib: 6361, basis: "WHOLE_CARD", at_least_mib: null, measure_again: true, command: "pados model measure ollama-local qwen3:8b" } });
    expect(old).toContain("the use of the whole graphics card");
    expect(old).toContain("pados model measure ollama-local qwen3:8b");
    expect(card({ ...row, memory: { mib: 700, basis: "PROCESSOR_ONLY", at_least_mib: null, measure_again: false, command: null } })).toContain("on the processor only");
  });

  it("shows how to take an authorization away and warns about a stated identity", () => {
    const html = card({ ...row, identity: "OWNER_DECLARED", next: { step: "READY", command: null, code: null } }, [row.model_ref ?? ""]);
    expect(html).toContain("pados model revoke ollama/qwen3:8b@sha256:aa");
    expect(html).toContain("cannot notice an exchanged model");
  });
});

describe("a price", () => {
  const form = { provider: "gw", model: "m", currency: "usd", input: "0.5", output: "2" };
  it("is only what the owner typed", () => {
    expect(priceFrom(form)).toEqual({ provider_id: "gw", model_name: "m", currency: "USD", input_per_million: "0.5", output_per_million: "2" });
  });
  it.each([{ input: "" }, { output: "-1" }, { currency: "$" }, { model: " " }, { input: "1e9" }])("refuses %o", (change) => {
    expect(priceFrom({ ...form, ...change })).toBeNull();
  });
});

describe("provider settings", () => {
  const settings: ProviderSettings = { provider_id: "cpp", kind: "llama_cpp_native", display_name: "cpp", enabled: false, endpoint: "http://127.0.0.1:8099", contract_path: null, timeout_seconds: 60,
    context_window: null, capability_requirement: "TEXT_CHAT", project_ids: ["*"], max_classification: "INTERNAL", limits: { max_concurrent_calls: 1, max_output_tokens: 512 }, auth_env: null, artifact_root: "/models" };
  it("send the model folder only for llama.cpp and never a launch entry", () => {
    expect(updateFrom("llama_cpp_native", formFrom(settings))).toMatchObject({ update: { artifact_root: "/models", capability_requirement: "TEXT_CHAT" } });
    const other = updateFrom("ollama", formFrom({ ...settings, launch: { model: "x" } }));
    expect("update" in other && ("artifact_root" in other.update || "launch" in other.update)).toBe(false);
  });
  it("lists what still uses a provider", () => {
    const uses = [{ kind: "CALL", name: "m", command: null }];
    expect(usesFrom(new HttpError("SERVER_ERROR", 409, "CONFLICT", "r", false, "NO", { code: "PROVIDER_IN_USE", uses }))).toEqual(uses);
    expect(usesFrom(new Error("x"))).toEqual([]);
  });
});
