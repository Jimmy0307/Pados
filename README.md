# PADOS

**Intelligent Mindmap-driven Portable Cognitive & Execution Operating System**

PADOS is a **Governed Cognitive & Execution Operating System** and an **AI Execution Authority Layer**. It orchestrates models, algorithms, tools, knowledge, compute, people, and policies around a user's work. It is not another chatbot or a frontend for one model provider.

Project: [Jimmy0307/Pados](https://github.com/Jimmy0307/Pados)

## Why PADOS

Single-model agents run into hardware limits, depend on cloud access, lock work into provider-specific formats, and leave tools and execution decisions fragmented. Their output can look finished without being verified or accepted.

PADOS keeps task intent and execution authority in the system. Models and other workers are replaceable resources in a governed path:

**Task → Capability → Resource → Execution → Verification → Outcome → Learning**

The system can preserve completed work, identify unresolved goals, and route only residual work when compatible capabilities and policy allow it.

PADOS has been informed by and validated against real-world enterprise local-AI and structured problem-solving deployments.

## Core Principles

- **MODEL OUTPUT != TRUTH**
- **EXECUTION COMPLETE != SEMANTIC ACCEPTANCE**
- **REMOTE CLIENT SENDS INTENT, NOT CONTEXT**
- **PROVIDER IS NOT AUTHORITY**
- **CI SUCCESS != DEPLOYMENT AUTHORIZATION**
- **DISCOVERED != VALIDATED**
- **PACK INSTALLED != AUTHORIZED**
- **PACK EXECUTION SUCCESS != SEMANTIC ACCEPTANCE**
- System orchestration governs execution; provider APIs do not define PADOS protocols or authority. A capability pack is not an authority.
- An optional provider being unavailable is not the platform being blocked: only the capability that depends on it degrades, and it fails closed.

## Architecture

```mermaid
flowchart LR
  UI[Web / PWA] -->|RemoteIntent| Home[Home Base / Remote Operations]
  Home --> Task[TaskEnvelope and Goal Graph]
  Task --> Planner[Planner and residual candidates]
  Planner --> Scheduler[Existing PADOS scheduler]
  Scheduler --> Fabric[Capability Fabric]
  Fabric --> Resources[Models, algorithms, OCR, tools, people, compute]
  Resources --> Verify[Verification]
  Verify --> Receipt[Execution and result receipts]
  Receipt --> Candidate[ResultCandidate]
  Candidate --> Human[Human or governed acceptance]
  Human --> CAS[Existing CAS semantic commit]
  CAS --> Memory[Memory]
  CAS --> Audit[Audit]
  CAS --> Learning[Outcome Learning]
  Learning -. advises .-> Planner
  Task -. rebuildable projection .-> Graph[Work Map / Work Graph]
  Receipt -. rebuildable projection .-> Graph
```

The browser sends bounded intent and reads authenticated projections. Home Base reconstructs context and applies existing policy, scheduler, receipt, audit, and CAS authority. The Work Graph is a rebuildable view, not a second source of truth.

## Work Map

The **PADOS Work Map** is the primary web and mobile surface. It presents work as a continuous topology from original intent through goals, workers, capabilities, results, residual work, decisions, and blockers. Pan and follow the lineage; select a node to inspect status, ownership, dependencies, evidence, receipts, and remaining work.

```text
Original task
  ├── Goal A ── capability / worker ── verified result
  ├── Goal B ── partial result ── residual Goal B.2 ── next eligible resource
  └── Goal C ── human decision required
```

The map displays only facts present in the current projection. Missing assignments or receipts remain visibly unassigned or unavailable.

## Residual Completion

If a resource completes part of a task, PADOS preserves the original intent, completed goals, partial results, artifacts, evidence, and provenance. Coverage analysis identifies remaining goals, and a residual task can be planned against those goals only. Policy refusals do not trigger a permissive model bypass. Composed work remains a `ResultCandidate` until verification and governed acceptance; only the existing CAS path commits semantic state.

## Capability Fabric

PADOS can coordinate capability types such as local and cloud language models, OCR, vision, code tools, retrieval, deterministic algorithms such as DRSA/FCM, MCP integrations, Office, and engineering tools. A deterministic algorithm is represented as an algorithm or tool resource, not as an LLM.

Recommendations do not install or authorize integrations. **Recommended, installed, registered, authorized, and selected are separate states.**

Capability Pack V1 (schema `pados.capability.pack.v1`) is the versioned packaging and registration convention for these capabilities. It declares existing capability and adapter descriptors and registers them through the existing registry; execution still runs only through the existing executor, verification, receipts and acceptance path. Optional external runtimes such as REA (capability discovery) and OpenMAIC (adaptive learning) supply evidence only; when one is absent or unhealthy, that capability reports unavailable or degraded and the rest of PADOS keeps operating.

## Local-First / Hardware-Aware

PADOS can use small models, specialized workers, quantized models, bounded context, and available local compute. Cloud escalation can be considered only where policy and task needs permit it. No benchmark claims are made here; local model performance remains pending measurement.

## Security / Governance

- One existing CAS authority and one semantic commit path.
- One existing scheduler and one capability router.
- Models cannot authorize themselves or commit semantic state.
- Sandboxed execution and classification boundaries remain system-enforced.
- `SecretRef` and server-side configuration keep provider keys out of the frontend.
- Remote clients send intent only; authentication, project authorization, scope checks, idempotency, audit, and receipts remain Home Base responsibilities.
- The static site distributes UI files only. It is not a backend, scheduler, database, authority, or provider gateway.
- Every approval or rejection requires a fresh WebAuthn step-up with user verification, bound by Home Base to the exact candidate, digest and ScopeVersion and consumed once. A compromised allowed static UI can still read the signed-in actor's in-memory access proof and act within non-decision grants; see [SECURITY.md](SECURITY.md) for residual risks.

Report security issues using the process in [SECURITY.md](SECURITY.md).

## Current Status

**Product convergence 2026-11-16: draft PRs #35 (identity sessions), #36 (product work loop UI), #37 (Work Map and
Resources) and #38 (provider setup and enterprise gateway adapter) are stacked and integrated at `1af18ba`. Not
merged; owner review pending. Each part passed its live end-to-end run on its branch head, and the integrated head
passes its unit, integration and web suites. Final Windows and Linux validation at the integrated head is still open.
Microsoft Entra ID and Google sign-in, and the enterprise gateway, are NOT_LIVE_VALIDATED. Windows Hello and Windows SID
binding are NOT_IMPLEMENTED. Production is NOT_READY. See the
[Product Acceptance Report](docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md) and the
[zh-TW operating guide](docs/product/OPERATING_GUIDE_zh-TW.md).**

**Release baseline 2026-11-14: the PR #20 to #25 stack is on `main` (PR #26, merge commit `1fd5608`), followed by security fixes (PRs #27 to #33). Local-supervised dogfood lanes that execute code pass on `main` on Windows 11 and VMware Linux; the runtime lane-gate tool still reports NOT_READY (a pull-request-only check is skipped on push, OWNER-GATE-1) and the Windows full suite keeps its 163 baseline-identical failures. Production is NOT_READY. Human code review of the cumulative diff was not performed (owner-authorized merge). See [the baseline](docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md).**

**P7 Authority Baseline: CLOSED at `main@e550141` (PR #16; PR #8 delivered the P7 capability discovery and learning loop). Current phase: Capability Expansion.**

**Local dogfood: CONDITIONAL GO at the immutable tag `PADOS_RC2_LOCAL_DOGFOOD_V1`, for local, supervised, non-sensitive use only ([dogfood boundary](docs/releases/PADOS_RC2_LOCAL_DOGFOOD_V1/DOGFOOD_BOUNDARY.md)). Controlled product dogfood: NOT YET DECLARED — Stage A product authority closure passes on VMware Linux (including live PostgreSQL and a live browser approval); Windows-native validation of the same commit is pending. Public release: PENDING owner and legal authorization. These are separate gates.**

The authority layer is frozen: `TaskEnvelope`, the scheduler, `CapabilityRegistry`, `CapabilityExecutor`, the router, policy, authorization and approval, execution receipts, verification, `ResultCandidate`, CAS semantic acceptance, audit, state and memory, and the P7 session-binding authority. Core is not expanded further. Capability Expansion makes capabilities governed, replaceable and measurable extensions around that layer. The first deliverables are Capability Pack V1 (`pados.capability.pack.v1`, a packaging and registration convention over the existing Capability Fabric, not a new authority) and the Structured Problem Solving reference pack, with 8D as its first profile. AI Scientist (draft PR #17) follows as a Pack V1 consumer for `RESEARCH_CAMPAIGN`; its real runtime is not yet validated.

| Area | Status |
| --- | --- |
| Authority layer (P7 Authority Baseline) | Closed and frozen at `main@e550141`; all required checks were green on the PR #16 head before merge |
| Capability discovery and learning loop (P7) | Merged in PR #8 and hardened in PR #16. REA and OpenMAIC are optional runtimes; their adapters are contract- and failure-tested against fakes. Real-runtime validation: NOT_VALIDATED |
| Capability Pack V1 and Structured Problem Solving pack | In progress (current phase) |
| Accepted foundation | Windows-native and VMware Linux baseline accepted at the frozen common-code checkpoint |
| Capability Fabric V1 | Cross-platform accepted |
| Task and protocol contracts | Contract-level acceptance from Product Completion V1; live multi-capability execution is not accepted |
| Residual completion and scheduler | Residual work is amended into the existing P6.10 TaskLoop (sole scheduler); authority-expanding residuals require re-approval |
| Approval security | Fresh WebAuthn step-up (user verification) with single-use, candidate- and ScopeVersion-bound proofs; the local dogfood E2E passes on Windows 11 and VMware Linux at `1fd5608` with the software authenticator (validated synthetic, not a hardware key). The guard holds in non-default PostgreSQL schemas (N-1, PR #27) |
| Composition and CAS | ResultCandidate -> verification -> step-up approval -> ResultReceipt -> existing StateProofService CAS (exactly once); governed rejection on the same audit chain |
| Work Map and assignment | Rebuildable lineage projection from task through residual, receipts, verification, approval and ResultReceipt to the accepted state (projection only); Work Map UI rendering of the full lineage is limited |
| Mobile Remote Operations | Live local E2E passed on VMware Linux: mobile PWA in Chromium -> guarded Home Base -> PostgreSQL -> CAS with a virtual WebAuthn authenticator |
| Product closure validation | Windows-native and VMware Linux validation of the same commit (`1fd5608`) recorded. Declaring controlled product dogfood remains an owner decision |
| Product database migration | Operational head `20261224_0029_library` (`pados.config`); the Quickstart lane migrations run in the local dogfood E2E on Windows and VMware Linux |
| Local supervised dogfood E2E | `scripts/dogfood/local_dogfood_e2e.py` over real processes and HTTP: install, migrations, doctor, an approved deterministic task to COMPLETED with receipts, ResultCandidate verification, a fresh WebAuthn step-up approval and the single CAS (ScopeVersion 0 -> 1), and restart persistence. Fail-closed negatives cover a broken reference, an uncovered step, a revoked or consumed approval, a standing session, a replayed proof and a finished loop. The WebAuthn device is the test software authenticator, not a phone or hardware key. Evidence per commit is on PR #19. |
| Approval lifecycle (RC2 SEC-4) | WORK_ROUTE approvals expire (`PADOS_APPROVAL_TTL_SECONDS`), can be revoked (`POST /control/approvals/{id}/revoke`) and are consumed by one TaskLoop; request and project status are checked at every route |
| Local model execution (RC2 SEC-9, MODEL-1) | The local-model call runs after the routing transaction commits. No chat provider is configured by default; mock is explicit and labeled. The pinned qwen3:8b artifact was re-measured on Ollama 0.40.13. Windows and VMware Linux derive the same profile independently, and a bounded live run on synthetic data passed through the measured binding, a temporary exact `model_ref` authorization and output validation. That run checked the model output against a validator and accepted nothing; model output is never submitted to the CAS. Evidence is on PR #19. |
| Product Loop and installer (RC2 ARCH-1/SEC-1, SEC-2, EXEC-1, INST-1) | Product Loop dispatch and commit need a human approval of the exact operation, re-checked before the CAS and single-use. Cloud dispatch is gated on project classification (default ceiling PUBLIC). A route whose worker has no executor is refused (`ROUTE_HAS_NO_EXECUTOR`). Re-running `pados init` never activates another runtime (`UPDATE_REQUIRED`) and migrates existing data only with `--migrate`. The Product Loop stays disabled by default. |
| Untrusted PDF parsing (P2-11) | pypdf 6.21.4; corpus upload, URL ingest and enterprise extraction parse PDFs in a bounded `python -I` worker, not in the API process (PR #32). Windows has no kernel memory cap for it yet (owner decision) |
| Model worker OS isolation (DI-1, opt-in) | Opt-in only. When enabled, kernel-enforced memory and process limits (Windows Job Object; Linux RLIMIT_AS and a seccomp filter that denies sockets), failing closed (PR #33). Windows network isolation and the embedder pin RAM limit are owner decisions; default-on is not proposed |
| Browser pairing and sessions (draft PR #35, flag off by default) | `pados device pair` once, then an HttpOnly server-side session replaces pasting the control token. The session is least-privilege (an allowlist) and can never accept a result. LIVE: Windows 11 identity E2E 26 PASS, VMware Linux 23 PASS (branch heads). SYNTHETIC: the allowlist and the SSO UI. Entra ID and Google: NOT_LIVE_VALIDATED. Windows Hello and SID binding: NOT_IMPLEMENTED |
| Product work loop in the Control Center (draft PR #36) | zh-TW first. Create a project with a name only, add Markdown, request → deterministic plan → approval → TaskLoop → Evidence → ResultCandidate waiting for the WebAuthn step-up. LIVE: product flow E2E 15/15 with live Playwright (branch head) |
| Work Map and Resources (draft PR #37) | Read-only projections: the 工作心智圖 mind map or list; and 資源與儲存, where every metric is MEASURED or UNKNOWN with a reason, with a cleanup preview only. LIVE: E2E 18/18 (branch head) |
| AI providers and enterprise gateway (draft PR #38) | AI 模型與連線 page: reachability and governed use shown separately. Gateway adapter: ADAPTER_READY and SIMULATED_E2E_PASS (15/15); ENTERPRISE_LIVE_NOT_VALIDATED. Real local model: a governed `qwen3:8b` run on Ollama 0.40.16 passed (LIVE, one Windows host) |
| Windows launcher (docs PR) | `scripts/windows/Start-PADOS.ps1`: checks, start, `-Status`, `-Stop`, `-DryRun`; never runs `pados init` or edits `.env`. It waits until each port is held by its own child and `/health/ready` returns a PADOS readiness report, and any failure or Ctrl+C during the start stops what it started. Pester 34/34 under PowerShell 5.1, including a start path with fake children from a checkout path with spaces and non-ASCII characters; a live run at `1af18ba` on its own ports |
| Static Pages build | Prepared in the prior product phase; not deployed |
| Live OCR backend | Text-layer PDFs: live on VMware Linux through the isolated OCR pack. Scanned PDFs: NOT_VALIDATED (no rasterizer or engine installed; Windows isolation fails closed) |
| Document intelligence (on `main`, EXPERIMENTAL, opt-in) | Governed dense retrieval, RRF fusion, cross-encoder rerank (SHADOW by default) and evidence-pack hand-off into the Structured Problem Solving pack and the existing ResultCandidate path. Pinned local models are live-validated on Windows and VMware Linux on a synthetic corpus only (`docs/packs/document_intelligence/`) |
| Herdr live UAT | Pending |
| Physical hotspot/cellular UAT | Pending |
| Local model benchmark | Pending measurement |
| Public redistribution | Pending. Repository license metadata does not satisfy the outstanding rights and owner-authorization gate |
| Public hygiene | Current export scan classified the tracked export, but the required private organization-marker rules were unavailable; the public boundary is not yet accepted |

Stage A product authority closure is implemented and validated on VMware Linux. Controlled product dogfood is declared only after the same commit passes Windows-native validation. Public release remains a separate gate and is not implied by local dogfood readiness.

## Quick Start

On Windows, the setup program installs PADOS without Node.js, Python or PostgreSQL:
[English](docs/install/WINDOWS_INSTALLER.md), [繁體中文](docs/install/WINDOWS_INSTALLER.zh-TW.md). It is not signed yet and there
is no public download yet; [packages/installer](packages/installer) builds it.

The commands below match the checked-in Python and web project setup. Full database provisioning and service configuration are in [docs/product/QUICKSTART.md](docs/product/QUICKSTART.md).

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -c requirements.lock -e ".[dev]"
.\.venv\Scripts\python -m pytest tests\work_protocol tests\remote -q

cd web
npm ci
npm run dev
```

On Windows, once `pados init`, PostgreSQL and the migrations are in place, `.\scripts\windows\Start-PADOS.ps1` checks the
prerequisites, starts `pados serve` and the web console, and opens `http://127.0.0.1:5173/operator.html` (`-DryRun`,
`-Status` and `-Stop` are also available). Step by step, in Traditional Chinese:
[docs/product/OPERATING_GUIDE_zh-TW.md](docs/product/OPERATING_GUIDE_zh-TW.md).

For a static production build, run `npm run build` from `web/`. The Pages build uses `/Pados/` by default; set `PADOS_PAGES_BASE=/` for a custom-domain root build.

## Development Environments

- **Windows native:** use the active validation or development worktree under `%USERPROFILE%\PADOS-worktrees`.
- **VMware Ubuntu:** use the active Linux development worktree or an isolated validation checkout.
- **WSL:** retired for active PADOS development.

The cross-platform baseline is shared code; platform-specific evidence is kept separately. Keep validation changes inside an isolated worktree rather than the protected canonical checkout.

## Web / PWA

GitHub Pages serves static frontend files only. The Work Map connects to an explicitly configured HTTPS PADOS Home Base using authenticated Remote Operations. The service worker caches the app shell and static assets; it does not cache project or API payloads. The frontend has no provider API keys and makes no provider calls.

For a cross-origin static deployment, Home Base must explicitly allow the exact Pages or custom-domain origin in its Remote Operations configuration. Wildcard origins are rejected.

## Repository Structure

- `src/pados/` — Python application and domain modules
- `tests/` — deterministic and integration tests
- `web/` — Work Map PWA and existing operator interface
- `migrations/` — database migrations
- `docs/` — architecture, operations, security, and product documentation
- `examples/` — safe configuration and demonstration inputs
- `scripts/` — development, validation, and release tools
- `.github/workflows/` — CI and static Pages workflow definitions

## Roadmap

- Capability Expansion (current phase): Capability Pack V1, the Structured Problem Solving reference pack, then AI Scientist as a Pack V1 consumer
- Controlled Dogfood after product and cross-platform gates close
- Local intelligence stack and measured model benchmarking
- OCR and vision engines of the OCR pack with a real model (pictures in AI Chat and picture drafts work with a local model)
- Embedding and reranker capabilities
- Skills and governed MCP integrations: single approved calls work ([guide](docs/capability/MCP_SKILLS_AND_RUNTIMES.md)); steps of longer plans are next
- Work Map refinement driven by real use
- Mac and additional Home Base expansion

## License

PADOS Core is licensed under the [GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`; see [`NOTICE`](NOTICE)). The copyright holder may also offer a separate commercial license; see [COMMERCIAL.md](COMMERCIAL.md). Future public SDKs or protocol schemas may be Apache-2.0 only in a separate `sdk/` directory with their own license file. Third-party components keep their own licenses ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). The full map, including how AGPL network use applies to server deployments, is in [LICENSING.md](LICENSING.md).

"PADOS" and the PADOS logo are reserved. The code license grants no trademark rights, and forks must not present themselves as the official PADOS product.

Repository publication clearance is still pending review of component provenance and redistribution rights. Do not treat the presence of a license file as public-release authorization.

## Safety / Responsible Use

Permissive or abliterated models may be evaluated as research or runtime resources. PADOS system policy, sandbox boundaries, authentication, and execution authorization remain in force regardless of model choice. PADOS is not a safety-bypass system.

## Contributing

Contributions will require a signed Contributor License Agreement once one is published (pending legal review); until then external code contributions are not accepted. Contributions should include deterministic tests, protocol and provenance updates where relevant, and evidence for claimed behavior. Do not bypass policy or approval gates to make a check pass. See [CONTRIBUTING.md](CONTRIBUTING.md).
