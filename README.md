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

A remote browser sends bounded intent and reads authenticated projections. Home Base reconstructs context and applies existing policy, scheduler, receipt, audit, and CAS authority. The Work Graph is a rebuildable view, not a second source of truth.

The picture is the design. Not connected today: advice from outcome learning to the planner, and routing by residual goals (see [what no page or command reaches](docs/architecture/UNREACHED_MODULES.md)).

## Work Map

The **PADOS Work Map** is one of the pages of the Control Center, and the Remote console shows a small version of it. It presents work as a continuous topology from original intent through goals, workers, capabilities, results, residual work, decisions, and blockers. Pan and follow the lineage; select a node to inspect status, ownership, dependencies, evidence, receipts, and remaining work.

```text
Original task
  ├── Goal A ── capability / worker ── verified result
  ├── Goal B ── partial result ── residual Goal B.2 ── next eligible resource
  └── Goal C ── human decision required
```

The map displays only facts present in the current projection. Missing assignments or receipts remain visibly unassigned or unavailable.

## Residual Completion

If a resource completes part of a task, PADOS preserves the original intent, completed goals, partial results, artifacts, evidence, and provenance. Coverage analysis identifies remaining goals, and a residual task can be planned against those goals only. Policy refusals do not trigger a permissive model bypass. Composed work remains a `ResultCandidate` until verification and governed acceptance; only the existing CAS path commits semantic state.

Today you see this as **New plan from what is left**: after a failed run PADOS proposes a plan with the open tasks only, and it needs its own approval.

## Capability Fabric

PADOS can coordinate capability types such as local and cloud language models, OCR, vision, code tools, retrieval, deterministic algorithms such as DRSA/FCM, MCP integrations, Office, and engineering tools. A deterministic algorithm is represented as an algorithm or tool resource, not as an LLM.

Recommendations do not install or authorize integrations. **Recommended, installed, registered, authorized, and selected are separate states.**

A pack offers its abilities as **kinds of work** ([how](docs/product/WORK_KINDS.md)): a kind names its fields, its files and its limits, and it runs only after your approval. `pados abilities` lists what this computer can do now. The older registration format Capability Pack V1 stays in the code for its tests; nothing you can use goes through it ([list](docs/architecture/UNREACHED_MODULES.md)). Optional external runtimes such as REA (capability discovery) and OpenMAIC (adaptive learning) supply evidence only; when one is absent or unhealthy, that capability reports unavailable or degraded and the rest of PADOS keeps operating.

## Local-First / Hardware-Aware

PADOS can use small models, specialized workers, quantized models, bounded context, and available local compute. A cloud model is used only where you allow it. No benchmark claims are made here: how good and how fast a local model is depends on your computer, so PADOS measures it there before the model may do work.

## Security / Governance

- One existing CAS authority and one semantic commit path.
- One existing scheduler and one capability router.
- Models cannot authorize themselves or commit semantic state.
- Sandboxed execution and classification boundaries remain system-enforced.
- `SecretRef` and server-side configuration keep provider keys out of the frontend.
- Remote clients send intent only; authentication, project authorization, scope checks, idempotency, audit, and receipts remain Home Base responsibilities.
- The static site distributes UI files only. It is not a backend, scheduler, database, authority, or provider gateway.
- Accepting or rejecting a result requires a fresh WebAuthn step-up with user verification, bound by PADOS to the exact candidate, digest and ScopeVersion and consumed once. Approving that work may run needs the control token or a paired browser. A compromised allowed static UI can still read the signed-in actor's in-memory access proof and act within non-decision grants; see [SECURITY.md](SECURITY.md) for residual risks.

Report security issues using the process in [SECURITY.md](SECURITY.md).

## Current Status

**State: `PADOS_DEVELOPMENT_IN_PROGRESS`.** This is an alpha for one person on their own computer. It is not production-ready, no
release candidate is declared and nothing is published. The Windows setup program works, but its acceptance is still running.

What is complete, partial, missing or open is recorded row by row in the
[completion matrix](docs/completion/PADOS_MASTER_COMPLETION_MATRIX.md). Where this page and the matrix differ, the matrix is right.
Changes are in the [changelog](CHANGELOG.md); known risks and limits are in the
[residual register](docs/audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md) and the [threat model](docs/security/THREAT_MODEL_V1.md).

`main` ends with pull request #39 of 2026-11-16. The work since then, which this page describes, is on a branch that is not merged into
`main` yet.

| Area | What you can use now | What is missing or limited |
| --- | --- | --- |
| Install on Windows | A setup program and a portable ZIP bring everything, with a private PostgreSQL 18. An update makes a backup first and goes back by itself when it fails | Not signed. Acceptance still running. The ZIP keeps its data in your user profile, so it is not a portable workspace |
| Install with npm | Windows x64 and Linux x64, with your own PostgreSQL 16 or newer and pgvector | Not on the public npm registry. No macOS package |
| Projects and goals | Goals, tasks and their dependencies, plans, schedules, Today, the work map, search | A project can be archived, not deleted |
| Doing work | [Kinds of work](docs/product/WORK_KINDS.md): summaries, 8D and A3 reports, data analysis, Office files, DXF drawings, checks of a project, code navigation, research. Each runs only after your approval | No PDF output, no DWG or STEP. DXF was never tried with a file of a real CAD program |
| Accepting results | With a security key of your own (Windows Hello, passkey, USB key), in the Control Center or the Remote console. One path writes the accepted state | Tested with a software authenticator only |
| Knowledge | Import of files and whole folders, versions, search that leads back to the place in the document, search by meaning with an optional local model | Search results are not reordered by a model: that made the order worse in our measurement |
| Scans and pictures | PADOS brings PDFium. Tesseract reads the text; you install it with the languages that you want | Tried with synthetic English and Traditional Chinese pages. Real scans are not validated |
| AI Chat and models | Ollama and llama.cpp on this computer, cloud models and gateways that you add. A model is measured, and authorized by a person at a terminal, before it does work | Chat has no tools on purpose. Pictures made by a model were tested with a simulated server only |
| Second computer | [Join code, pinned certificate, one rule for each project](docs/local-compute/ADD_A_SECOND_COMPUTER.md) | Tested with a second process on one computer, never with two computers |
| Phone | The [Remote console](docs/remote/REMOTE_OPERATIONS_V1.md): look at work, send drafts, pause, cancel, accept with a key | You supply the private network and https. Never tried with a real phone. No push messages |
| Development factory | Claude Code or Codex work by an approved plan on a copy; checks run in a sandbox; the result is a branch and a draft pull request | Never merges. GitHub was simulated in the tests |
| MCP, skills, external programs | [One approved MCP call at a time](docs/capability/MCP_SKILLS_AND_RUNTIMES.md), reviewed skills, PADOS as an MCP server | A plan with several MCP steps is not possible. REA and OpenMAIC were never run for real |
| Backup | Backup sets, encrypted if you want, that are checked by reading them again; a restore can be switched back | Keys and passwords are not in a backup |
| Safety of programs | On Windows document readers run without a network and without access to your files. The checks of the factory run in a sandbox | On Linux the readers have limits but no such boundary. The search model on Windows has limits but no container |

Database heads: operational `20261224_0029_library`, corpus `20261224_0022_library` (`src/pados/config.py`).

### Not validated live

Nobody has tried these with the real thing. The code exists and passes tests with stand-ins:

- two physical computers, a real phone, a mobile network;
- Windows Hello, passkeys and USB security keys;
- Microsoft Entra ID, Google sign-in, an enterprise gateway, a paid model API, ClamAV;
- reading issues and opening pull requests in a real GitHub repository;
- real scans, DXF files of a CAD program, search quality on private documents;
- REA, OpenMAIC, a real Herdr, a cluster such as exo, an image server;
- macOS and Apple Silicon.

How the owner can check them: [external services](docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md) and
[two computers](docs/operations/DEVICE_ACCEPTANCE_RUNBOOK.md).

### What does not change

The authority layer is frozen: `TaskEnvelope`, the scheduler, `CapabilityRegistry`, `CapabilityExecutor`, the router, policy,
approval, receipts, verification, `ResultCandidate`, the CAS, audit, state and memory. New abilities are kinds of work around it.
Public release is a gate of its own: it needs the owner, a certificate for signing, and the review of rights.

Earlier states are dated records, not the present: [release baseline 2026-11-14](docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md),
[product acceptance 2026-11-16](docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md) and
[convergence 2026-12-23](docs/releases/PADOS_CONVERGENCE_2026-12-23.md).

## Quick Start

There are three ways to install PADOS and one way to work on it. There is no public download yet.

| Way | You need | Guide |
| --- | --- | --- |
| Setup program for Windows | Windows 10 or 11 (64-bit). No administrator rights, Node.js, Python or PostgreSQL | [English](docs/install/WINDOWS_INSTALLER.md), [繁體中文](docs/install/WINDOWS_INSTALLER.zh-TW.md) |
| Portable ZIP for Windows | The same. Unpack it and start `PADOS.exe`. The data lies in `%LOCALAPPDATA%\PADOS`, not beside the program | the same guide |
| npm package `@pados-ai/cli` | Node.js 20 or newer and a PostgreSQL 16 or newer with pgvector; Windows x64 or Linux x64. Until it is published, install from the `.tgz` files | [Installing with npm](docs/install/USER_INSTALLATION_GUIDE.md) |
| Source checkout | Python 3.12, Node.js, PostgreSQL with pgvector | below, and [QUICKSTART.md](docs/product/QUICKSTART.md) |

The setup program is not signed, so Windows warns about it: compare the SHA-256 first, and start it with a double click, not as
administrator. [packages/installer](packages/installer) builds the setup program and the ZIP.

From a source checkout:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -c requirements.lock -e ".[dev]"
.\.venv\Scripts\python -m pytest tests\work_protocol tests\remote -q

cd web
npm ci
npm run dev
```

On Windows, once `pados init`, PostgreSQL and the migrations are in place, `.\scripts\windows\Start-PADOS.ps1` checks the
prerequisites, starts `pados serve` and the web console of the checkout, and opens `http://127.0.0.1:5173/operator.html` (`-DryRun`,
`-Status` and `-Stop` are also available). An installed PADOS needs none of this: PADOS in the Start menu opens it, and `pados up` prints
its address, `http://localhost:<port>`. Step by step, in Traditional Chinese:
[docs/product/OPERATING_GUIDE_zh-TW.md](docs/product/OPERATING_GUIDE_zh-TW.md).

For a static production build, run `npm run build` from `web/`. The Pages build uses `/Pados/` by default; set `PADOS_PAGES_BASE=/` for a custom-domain root build.

## Development Environments

- **Windows native:** the main platform. Work in a worktree of your own, not in the protected canonical checkout.
- **Linux:** hosted runners and Ubuntu under WSL run the Linux tests. The evidence from a VMware machine is of November 2026.

The code is shared; evidence is kept for each platform separately.

## Web / PWA

PADOS serves its own pages. The Remote console can also be served as static files, for example by GitHub Pages; that site is prepared and not activated. It then connects to an explicitly configured HTTPS PADOS Home Base using authenticated Remote Operations. The service worker caches the app shell and static assets; it does not cache project or API payloads. The frontend has no provider API keys and makes no provider calls.

For a cross-origin static deployment, Home Base must explicitly allow the exact Pages or custom-domain origin in its Remote Operations configuration. Wildcard origins are rejected.

## Repository Structure

- `src/pados/` — Python application and domain modules
- `tests/` — deterministic and integration tests
- `web/` — Control Center and Remote console
- `packages/` — npm packages, runtime packages and the Windows setup program
- `migrations/` — database migrations
- `docs/` — architecture, operations, security, and product documentation
- `examples/` — safe configuration and demonstration inputs
- `scripts/` — development, validation, and release tools
- `.github/workflows/` — CI and static Pages workflow definitions

## Roadmap

[ROADMAP.md](ROADMAP.md) says what is done, what is open in software, what the owner has to decide and what needs something from
outside.

## License

PADOS Core is licensed under the [GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`; see [`NOTICE`](NOTICE)). The copyright holder may also offer a separate commercial license; see [COMMERCIAL.md](COMMERCIAL.md). Future public SDKs or protocol schemas may be Apache-2.0 only in a separate `sdk/` directory with their own license file. Third-party components keep their own licenses ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). The full map, including how AGPL network use applies to server deployments, is in [LICENSING.md](LICENSING.md).

"PADOS" and the PADOS logo are reserved. The code license grants no trademark rights, and forks must not present themselves as the official PADOS product.

Repository publication clearance is still pending review of component provenance and redistribution rights. Do not treat the presence of a license file as public-release authorization.

## Safety / Responsible Use

Permissive or abliterated models may be evaluated as research or runtime resources. PADOS system policy, sandbox boundaries, authentication, and execution authorization remain in force regardless of model choice. PADOS is not a safety-bypass system.

## Contributing

Contributions will require a signed Contributor License Agreement once one is published (pending legal review); until then external code contributions are not accepted. Contributions should include deterministic tests, protocol and provenance updates where relevant, and evidence for claimed behavior. Do not bypass policy or approval gates to make a check pass. See [CONTRIBUTING.md](CONTRIBUTING.md).
