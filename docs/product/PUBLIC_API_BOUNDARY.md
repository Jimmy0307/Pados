# Public API boundary (0.1.0a1)

Every externally visible name is classified as one of:

- **PUBLIC_STABLE**: covered by the compatibility policy.
- **PUBLIC_EXPERIMENTAL**: may change in 0.x with a changelog entry.
- **INTERNAL**: not a product contract.
- **LEGACY_COMPATIBILITY**: kept for existing deployments; not for new use.

Before 1.0 nothing is frozen by semver, but PUBLIC_STABLE items change only with a migration note (see VERSIONING_POLICY.md and COMPATIBILITY_POLICY.md).

## Product principles (stable)

- `MODEL OUTPUT != TRUTH`
- `EXECUTION COMPLETE != SEMANTIC ACCEPTANCE`
- Project state changes only through: ExecutionReceipt → verification → ResultReceipt → validation → expected ScopeVersion → CAS → immutable audit.

## CLI (`pados`)

| Command | Class |
|---|---|
| `pados version`, `pados init`, `pados doctor`, `pados serve` | PUBLIC_STABLE (first-run path) |
| `pados node serve`, `pados node probe` | PUBLIC_EXPERIMENTAL |
| `pados project create`, `pados project initialize-proof-scope` | PUBLIC_STABLE (local setup; proof scope requires a separate loopback database) |
| `pados memory …` (`project-register`, `fact-add`, `promote`, `decision-add`, `artifact-register`, `event-add`, `search`, `stale`) | PUBLIC_EXPERIMENTAL |
| `pados context assemble / inspect` | PUBLIC_EXPERIMENTAL |
| `pados worker list / health / capabilities / diagnose` | PUBLIC_EXPERIMENTAL (diagnostics) |
| `pados mcp …`, `pados skill …`, `pados external …` | PUBLIC_EXPERIMENTAL |
| `pados loop …` (P6.10 task loop) | LEGACY_COMPATIBILITY |
| `Start-PADOS*.ps1` launchers | LEGACY_COMPATIBILITY (Windows convenience) |

## HTTP API (loopback only; the control token is required for control and product-loop surfaces)

| Surface | Class |
|---|---|
| `GET /health`, `GET /ready` | PUBLIC_STABLE |
| `POST /product-loop/runs`, `GET /product-loop/runs/{id}` | INTERNAL: off by default, no page uses them ([list](../architecture/UNREACHED_MODULES.md)). See below for what holds when they are on |
| `GET /api/mission-control`, `GET /api/decision-inbox`, `GET /api/projects` | PUBLIC_EXPERIMENTAL (projections; `projection_only: true`) |
| `mission-control.enterprise`, `mission-control.compute_nodes` blocks | PUBLIC_EXPERIMENTAL (optional; absent when not configured) |
| `/control/*` (approvals, jobs, loops, …) | PUBLIC_EXPERIMENTAL |
| `/api/graph/*`, `/context/assemble`, `/control/projections/render`, `/control/sync/events` | INTERNAL: no page uses them ([list](../architecture/UNREACHED_MODULES.md)) |
| `/api/corpus/*`, `/memory/*`, other `/api/*` | INTERNAL until reviewed individually |
| `/control/chat/*`, `/control/projects/{id}/knowledge/*`, `/control/providers/*`, `/control/models/*`, `/control/projects/{id}/goals/*`, `/control/projects/{id}/{planning,milestones,rename,archive,restore,export,import,progress}`, `/control/today`, `/control/project-order`, `/control/search`, `/control/search/text`, `/control/decisions`, `/control/recovery`, `/control/settings`, `/control/operations/*`, `GET /control/extensions` | PUBLIC_EXPERIMENTAL |
| `/docs`, `/redoc`, `/openapi.json` | INTERNAL (developer aids) |

**What needs no credential.** Only the health checks and the static files of the web pages. Since 2026-12-24 every other
route needs the control token or a paired browser, also for reading. All of them answer only when the request comes from
this computer and names it (`localhost`, `127.0.0.1`, `[::1]`), so a web page on another site cannot read them.

### Product Loop dispatch authority (RC2 ARCH-1 / SEC-1, SEC-2)

The Product Loop routes stay disabled unless `PADOS_PRODUCT_LOOP_ENABLED=true`. When enabled:
- `authorized: true` only asks for dispatch. The service dispatches, and later commits through the CAS, only when
  `approval_ref` names an `APPROVED` control approval in the run's project whose `proposal_hash` equals
  `pados.product_loop.authorization.product_dispatch_hash(request)`. That is the canonical hash of the whole
  requested operation (goal, scope, workspace root, file changes, acceptance criteria, revisions, attempt budget,
  human gate, idempotency key and any supplied context), domain-separated as `pados.product-loop-dispatch.v1`.
  Without it the run ends `AUTHORITY_BLOCK` and the Maker is never called. Other approvals are refused before
  dispatch: one for another operation (`APPROVAL_SUBJECT_MISMATCH`), another project
  (`APPROVAL_REF_NOT_BOUND_TO_SCOPE`), or one that is not approved (`APPROVAL_REF_NOT_APPROVED`).
- The approval is checked again immediately before the CAS commit. If it was withdrawn during the attempt, the run ends
  `AUTHORITY_BLOCK` / `NOT_COMMITTED`. The two checks and the commit are separate transactions on separate
  databases: a withdrawal in the instant between the last check and the commit is not caught.
- An approval already recorded on a committed semantic-audit row cannot dispatch again (`APPROVAL_CONSUMED`), including
  after a restart.
- Before the cloud Codex worker receives anything, the project's recorded `classification`, raised by any bundled
  enterprise evidence, must parse and be within `PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION`. The default is
  `PUBLIC`; projects default to `internal`, so an unlabelled project is not released. A missing or unknown
  classification refuses, as does a ceiling of `RESTRICTED` or an unknown ceiling. The refusal is
  `CLOUD_EGRESS_*` (BLOCKED, `AUTHORITY_BLOCK`). Workspace file contents are not classified; the project label is the
  operator's statement about them.

### Control approvals and work routing (approval subject binding)

A control approval authorizes routing work only when it is bound to an immutable `WORK_ROUTE`
subject (`pados.approval-subject.v1`). `POST /control/approvals` accepts an optional `subject`:

- `project_id`, `request_id`: the subject's project must equal the approval's, and the work request
  must exist in that project.
- `actor.surfaces` (`CONTROL_API`, `TASK_LOOP`) and `actor.worker_types`: the requesting surface and
  the worker types that may execute. Only the named worker types are routing candidates, so an
  unapproved worker type, including a cloud one, is never selected.
- `operations[]`: `(step_sequence, capability_id, command_id, max_risk_level)`. A route must match one
  operation exactly and must not exceed its risk level. The control API always routes with
  `step_sequence = null`. The P6.10 loop routes with the plan step's root sequence (residual steps
  inherit their parent's operation).
- `scope_version_ref` (`scope:N`, optional): when set, the route is refused unless the current
  ScopeVersion is exactly `N`, and also when no scope head can be read.

The server sets `proposal_hash` to the canonical hash of the subject. A different client-supplied
`proposal_hash` gets 409 `APPROVAL_SUBJECT_HASH_MISMATCH`. Once written, the subject, its hash and the
approval's project cannot be changed (a database trigger rejects the UPDATE). Approvals without a
subject are still accepted for non-routing uses, such as result candidates and gates, but they can
never route work.

A `WORK_ROUTE` approval authorizes new work only while all of these hold, checked under a row lock at every route
and again before every TaskLoop step:
- **Not expired.** Approving it sets `expires_at` to now plus `PADOS_APPROVAL_TTL_SECONDS`. The default is 24 h; the
  allowed range is 5 min to 7 days. After that, routes are refused with `APPROVAL_EXPIRED`.
- **Not revoked.** `POST /control/approvals/{id}/revoke` (`version`, `reason`, `idempotency_key`) moves a pending or
  approved `WORK_ROUTE` approval to `CANCELLED`. Routes are then refused with `APPROVAL_REVOKED`. Subject-less
  approvals cannot be revoked here (`APPROVAL_NOT_REVOCABLE`).
- **Not consumed.**
  - The first TaskLoop created from the approval consumes it. A second loop, or a direct route, is refused with
    `APPROVAL_CONSUMED`; a database trigger keeps the binding write-once.
  - On the control API, each approved operation routes once. A replay with the same idempotency key returns the same
    job.
- **Request and project can take work.** A `CANCELLED` or `SUPERSEDED` work request is refused with
  `REQUEST_NOT_ROUTABLE`. A project whose status is not active is refused with `PROJECT_NOT_ACTIVE`.

A running loop whose approval expires, is revoked or is bound elsewhere stops before its next route. It moves to
`WAITING_HUMAN`, records the reason, and runs nothing.

Further rules:
- Revocation does not cancel a job that already finished.
- A routed local-model job is checked again just before the model is called. Its deadline, its approval and the
  SHA-256 of its handoff must still hold. Otherwise the job closes without a model call (`TIMED_OUT`,
  `APPROVAL_REVOKED`/`APPROVAL_EXPIRED`, `HANDOFF_EVIDENCE_TAMPERED`).
- A direct operation is one-shot even when its job fails; a retry needs a new approval.
- Approvals decided before migration `20261101_0020` expire 24 h after their decision.

`CONTROL_API` is a structural binding to the requesting surface, not a user identity: the control API
has no authenticated user. `POST /control/work-requests/{id}/route` always routes as
`CONTROL_API` with no step, whatever the client sends.

`POST /control/loops/{loop_id}/result-candidate` is a local control-token operation that composes and verifies the
completed TaskLoop's ResultCandidate. The server reads the project's current ScopeVersion; the caller cannot supply
or override it. The response contains only the candidate identity and digests, verification status, and pending
approval reference; it never returns the candidate body. A passed candidate is submitted for human review, while a
failed verification creates no approval. This operation does not accept a candidate or write a semantic commit.
Acceptance remains exclusively on the existing WebAuthn step-up and CAS path.

The route endpoint refuses with 403 and one of these codes, checked in this order before any worker is
selected or any job is created:

| Code | Meaning |
|---|---|
| `APPROVAL_REF_NOT_FOUND` | No approval exists with that id |
| `APPROVAL_PROJECT_MISMATCH` | The approval belongs to another project |
| `APPROVAL_NOT_APPROVED` | The approval status is not `APPROVED` |
| `APPROVAL_SUBJECT_UNBOUND` | The approval has no `WORK_ROUTE` subject (legacy approvals fail closed) |
| `APPROVAL_SUBJECT_TAMPERED` | The stored subject is invalid or does not hash to `proposal_hash` |
| `APPROVAL_REQUEST_MISMATCH` | The subject names another work request, or the request is already bound to another approval |
| `APPROVAL_ACTOR_MISMATCH` | The requesting surface is not in `actor.surfaces` |
| `APPROVAL_SCOPE_MISMATCH` | No operation matches the step, capability and command, or the risk exceeds `max_risk_level` |
| `APPROVAL_SCOPE_VERSION_STALE` | `scope_version_ref` does not equal the current ScopeVersion, or none can be read |

The project-busy check (`BLOCKED_PROJECT_BUSY`) runs only after all of these, so a denied route always
reports its own code. Every refusal is recorded as a `ROUTE_REFUSED` event in `control_sync_events`.
The event is written on an independent transaction, so it survives the rollback of the refused
request. Approvals stay reusable within their subject (loop retries re-route the same step).

### P6.10 model handoff and waiting

P6.10 `TaskLoop` remains the sole scheduler, and `pados.worker.router.select_worker` remains the sole router.
An `OLLAMA` job executes only after D2 resolves a measured binding for the request's project and the
measured chat provider completes one bounded call. `SUMMARIZE` uses `TEXT_SUMMARY`; `CLASSIFY_REQUEST`
uses `STRUCTURED_OUTPUT`. Binding refusals finish the job as `BLOCKED`; no approval is inferred or granted.
The loop sends a blocked step to `WAITING_HUMAN` before applying the negative-progress pause threshold.
`CLAUDE_CODE` and `CODEX_CLI` have no executor in this process, and neither does a `DETERMINISTIC_TOOL` route without
a registered command. A route that selects such a worker is refused with `ROUTE_HAS_NO_EXECUTOR` (403, with a
`ROUTE_REFUSED` audit event) before any job, context packet or handoff exists, so nothing waits in `ROUTED` for an
executor that will never come (RC2 EXEC-1).

When a routed job remains `ROUTED`, `QUEUED`, `RUNNING` or `VALIDATING`, `step()` returns
`status=RUNNING`, `decision=WAIT_FOR_JOB` with the same iteration and job IDs. The loop stores that
iteration as `RUNNING` and waits for a later `step()` call; it writes no progress delta, execution
receipt or loop decision while waiting. On a terminal job, the same iteration continues through the
existing receipt and decision path: `SUCCEEDED` maps to `PASSED`, `TIMED_OUT` to `TIMED_OUT`, `BLOCKED`
to `BLOCKED`, and `FAILED` or `CANCELLED` to `FAILED`.

Before route admission and while resuming a waiting iteration, P6.10 expires active jobs whose
`queued_at + timeout_seconds` deadline has passed. Expiry records `TIMED_OUT` with
`JOB_DEADLINE_EXCEEDED`, allowing the existing project-busy gate to admit later work.

## Contracts and schemas

| Contract | Class |
|---|---|
| ExecutionReceipt (`schema_version "1"`), ResultReceipt, ScopeVersion/CAS semantics, semantic audit chain | PUBLIC_STABLE (semantics); storage layout INTERNAL |
| `pados.approval-subject.v1` (`WORK_ROUTE` control approval subject) | PUBLIC_EXPERIMENTAL |
| Tools of `pados mcp serve` (MCP 2025-11-25 and 2025-06-18, stdio) | PUBLIC_EXPERIMENTAL |
| `pados.enterprise.capability-manifest.v1` | PUBLIC_EXPERIMENTAL |
| `pados.enterprise.retrieval.v1` request/response | PUBLIC_EXPERIMENTAL |
| `pados.enterprise.config.v1` | PUBLIC_EXPERIMENTAL |
| `pados.compute-node.protocol.v1` (`/health`, `/capabilities`, `/models`, `/execute`, `/jobs`, `/artifacts`) | PUBLIC_EXPERIMENTAL |
| `pados.compute-node.config.v1`, `pados.compute-nodes.registry.v1` | PUBLIC_EXPERIMENTAL |
| `pados.compute-node.execution-receipt.v1` | PUBLIC_EXPERIMENTAL |
| `pados.compute-node.batch.v1` | PUBLIC_EXPERIMENTAL |
| Database table layouts, Alembic revision ids | INTERNAL (the migration *procedure* is public) |

## Python packages

| Package | Class |
|---|---|
| `pados.enterprise` (manifest, classification, authorization adapter, retrieval, rerank, lineage, budget, secrets, observability) | PUBLIC_EXPERIMENTAL SDK |
| `pados.compute_node` (manifest, backends protocol, provider, registry, public) | PUBLIC_EXPERIMENTAL SDK |
| `pados.compute_node.identity_providers` (`NodeIdentityProvider`, `SecurityProfile`, `IdentityProfile`) | PUBLIC_EXPERIMENTAL |
| `pados.versions` | PUBLIC_STABLE |
| `pados.worker`, `pados.product_loop`, `pados.state_proof`, `pados.execution`, `pados.memory`, `pados.operations`, all others | INTERNAL |

## Internal compatibility mapping: `WorkerType.OLLAMA`

The frozen Worker Router has no compute-node worker type. `LocalInferenceProvider` presents eligible (node, model) pairs to it as its existing *local-model worker class* `WorkerType.OLLAMA`. This is **INTERNAL / LEGACY_COMPATIBILITY**. The router schema is not changed for naming.

The public identity of a node-backed executor uses capability and provider terms only. `pados.compute_node.public` is the single translation boundary:

| Public term | Meaning |
|---|---|
| `COMPUTE_NODE` | Executor kind for node-backed work (`public_worker_view()`) |
| `LOCAL_INFERENCE` | Capability |
| `PADOS_LOCAL_INFERENCE` | Provider id in receipts |
| `OLLAMA_BACKEND`, `OPENAI_COMPATIBLE_BACKEND`, `LLAMA_CPP_BACKEND`, `MLX_BACKEND`, `DETERMINISTIC_BACKEND` | Backend labels (node config kinds `ollama`, `openai_compatible`, `llama_cpp`, `mlx_openai_compatible`, `deterministic`) |

**Guard.** A test asserts that `WorkerType` does not appear in the node doctor, Mission Control projection, node receipts or UI panel (`tests/productization/test_productization.py`).
