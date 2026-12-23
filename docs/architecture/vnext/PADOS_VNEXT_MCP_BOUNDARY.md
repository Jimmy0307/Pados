# PADOS vNext MCP Boundary

Status: `PARTLY IMPLEMENTED` (2026-12-24). How to use it: `docs/capability/MCP_SKILLS_AND_RUNTIMES.md`.

| Part of this boundary | State |
| --- | --- |
| Inbound server, STDIO (`pados.mcp_server`) | Implemented: seven tools, one of them writes a task draft. Token per client with projects, scopes, data level and end date. |
| Inbound server, HTTP; OAuth and service identities | Not implemented. |
| Outbound gateway, STDIO and HTTP (`pados.mcp_gateway`) | Implemented for single calls: tools pinned by digest, one approval for one call, contained process, receipt. |
| Outbound calls inside a longer plan or by a dispatched agent | Not implemented. `Gateway.propose` and `Gateway.run` are the functions such a step would use. |
| Audit | Implemented in the control event log: caller, tool, outcome, input and output digests. |
| Rate limit | Only for drafts (50 a day for a client). |
| Network isolation of a server | Not implemented: a server can use the network and read the account's files. |

"Never directly writes PostgreSQL" holds as written below: the inbound tools call the application services of the Control Center.

## Two explicit directions

| Direction | Role | Rule |
| --- | --- | --- |
| Outbound MCP Client Gateway | PADOS or a dispatched agent calls a registered external MCP Server | Gateway evaluates project, execution, tool and data scopes before every call |
| Inbound PADOS MCP Server | Claude Code, Codex, IDE or another MCP client calls PADOS tools | Each tool maps to a Harness application command and never directly writes PostgreSQL |

## Common controls

- Authentication: OAuth, API key, service identity or approved local transport identity.
- Authorization: user/role, project, execution, tool and data-classification scopes.
- Transports: HTTP and STDIO initially; future MCP transport requires a registered adapter.
- Audit: caller, correlation ID, command/tool, input/output hashes, policy decision, timestamp and result.
- Safety: rate limit, timeout, response size bounds, failure classification, secrets redaction and high-risk human approval.
- Write capability: explicit per-tool scope; no implicit write authority from read access.

```mermaid
flowchart LR
    C["MCP Client or Agent"] --> GW["MCP Gateway"]
    GW --> P["Policy and Scope Check"]
    P --> HC["Harness Application Command"]
    HC --> DB[("PostgreSQL")]
    P --> O["Outbound MCP Transport"]
    O --> S["Registered MCP Server"]
    GW --> A["Audit and Evidence"]
```

MCP is neither the Harness nor a bypass around it.
