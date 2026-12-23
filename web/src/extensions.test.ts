// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { clientCommands, inCommand, runtimeCommands, serverCommands, skillCommands, toneOfExtension, type McpServer } from "./extensions";

const server: McpServer = { server_id: "local", transport: "stdio", where: "python.exe", state: "ENABLED", project_ids: ["p"], max_classification: "PUBLIC", discovered_at: null,
  tools: [{ name: "add", state: "DISCOVERED", validated: false }, { name: "x; rm -rf ~", state: "CHANGED", validated: false }, { name: "odd", state: "UNSUPPORTED", validated: false }, { name: "ok", state: "AUTHORISED", validated: true }] };

describe("commands of the extensions page", () => {
  it("never puts a server's words into a command", () => {
    const commands = serverCommands(server);
    expect(commands).toEqual(["pados mcp server discover local", "pados mcp tool approve local add", "pados mcp tool approve local <TOOL>", "pados mcp server disable local"]);
    expect(["$(x)", "a b", "--help", "`x`", "", "é"].map((name) => inCommand(name, "TOOL"))).toEqual(Array(6).fill("<TOOL>"));
  });

  it("offers what fits the state", () => {
    expect(serverCommands({ ...server, state: "DISABLED" })[0]).toBe("pados mcp server enable local");
    const client = { name: "codex", state: "REVOKED", scopes: [], project_ids: [], max_classification: "PUBLIC", expires_at: "" };
    expect(clientCommands(client)).toEqual([]);
    expect(clientCommands({ ...client, state: "ACTIVE" })).toEqual(["pados mcp client revoke codex"]);
    const runtime = { name: "rea", state: "NOT_CONFIGURED", evidence: "NOT_LIVE_VALIDATED", project_ids: [], max_classification: null, expected_version: null };
    expect(runtimeCommands(runtime)).toEqual(["pados external set-rea --help"]);
    expect(runtimeCommands({ ...runtime, state: "DISABLED" })).toEqual(["pados external enable rea"]);
    const skill = { name: "s", version: "1.0.0", purpose: "", inputs: [], requires: [], licence: "", source: "", sha256: "", projects: [{ project_id: "p1", state: "CHANGED" }, { project_id: "p2", state: "ENABLED" }] };
    expect(skillCommands(skill)).toEqual(["pados skill show s", "pados skill enable s --project p1"]);
  });

  it("does not colour a discovery or a stand-in as good", () => {
    expect(["DISCOVERED", "NOT_LIVE_VALIDATED", "UNSUPPORTED", "CHANGED"].map(toneOfExtension)).toEqual(["unknown", "warning", "unknown", "warning"]);
    expect(["AUTHORISED", "FAILED"].map(toneOfExtension)).toEqual(["ok", "error"]);
  });
});
