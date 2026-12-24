# PADOS Roadmap

> **2026-12-24:** what is complete, partial or missing is recorded only in `docs/completion/PADOS_MASTER_COMPLETION_MATRIX.md`. Where this file says
> COMPLETED, READY or "not built" and the matrix says something else, the matrix is right.

## P7 Authority Baseline: CLOSED

Canonical baseline: `main@e550141` (PR #16, post-merge authorization and runtime hardening; PR #8 delivered the P7
capability discovery and learning loop). The authority layer is frozen: `TaskEnvelope`, scheduler,
`CapabilityRegistry`, `CapabilityExecutor`, router, policy, authorization and approval, execution receipts,
verification, `ResultCandidate`, CAS semantic acceptance, audit, state and memory, and the P7 session-binding
authority. Core is not expanded further.

## Capability Expansion: CURRENT PHASE

Capabilities become governed, replaceable, measurable extensions around the frozen authority layer.

- Capability Pack V1 (schema `pados.capability.pack.v1`): a versioned packaging and registration convention over the
  existing Capability Fabric, not a new authority
  (`docs/superpowers/specs/2026-10-31-capability-pack-v1-design.md`)
- Structured Problem Solving reference pack, with 8D as the first profile
- Research campaigns with the user's own documents (`docs/product/SCHEDULES_AND_RESEARCH.md`). Not included: an external AI
  Scientist runtime (draft PR #17, not validated) and running experiment code, which needs its own sandbox and approval

Invariants: MODEL OUTPUT != TRUTH; EXECUTION COMPLETE != SEMANTIC ACCEPTANCE; PROVIDER IS NOT AUTHORITY;
DISCOVERED != VALIDATED; PACK INSTALLED != AUTHORIZED; PACK EXECUTION SUCCESS != SEMANTIC ACCEPTANCE. A capability
pack is not an authority. An optional provider being unavailable (for example the REA or OpenMAIC external runtime)
degrades only the capability that depends on it, fail-closed; it does not block the platform.

## Product Completion V1

Close cross-platform validation for task protocols, residual completion, Work Graph projection, existing-scheduler integration, authenticated mobile intents, recommendation governance, and the deterministic end-to-end loop. Keep the accepted Core, policy, CAS, audit, memory, and Capability Fabric foundations frozen.

## Release Baseline 2026-11-14

`main` carries the PR #20 to #25 stack (PR #26) and the follow-up security fixes; local-supervised dogfood lanes that execute code pass on Windows 11 and VMware Linux, the lane-gate tool reports NOT_READY (OWNER-GATE-1), the Windows full suite keeps 163 baseline-identical failures, and production is NOT_READY (docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md). Next, in order: owner decisions OWNER-GATE-1, OWNER-WIN-JOB, OWNER-NET and OWNER-DI; the tracked P2/P3 residuals; then any default-on proposal for the document-intelligence worker.

## Product Convergence 2026-11-16 (draft, not merged)

The draft stack PR #35 → #36 → #37 → #38, integrated at `1af18ba`, plus the documentation and launcher PR. It makes the
Local Control Center usable without PowerShell, SQL or JSON after installation and pairing:

- browser pairing and least-privilege sessions (#35);
- the zh-TW product work loop, from project to the WebAuthn decision (#36);
- the Work Map and Resources projections (#37);
- the AI 模型與連線 provider page, the enterprise gateway adapter, and a governed real local model run (#38);
- a Windows launcher and an operating guide.

Status and evidence: `docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md`. Next, in order:

1. Final Windows and Linux validation at the integrated head (the report's FINAL VALIDATION section).
2. Owner review of #35 to #38 and of the documentation PR.
3. Owner decisions: the session default, the session allowlist, HTTPS beyond single-user hosts, and the candidate demo
   order.
4. Live enterprise gateway acceptance once VPN access exists (`docs/local-compute/ENTERPRISE_GATEWAY_LIVE_ACCEPTANCE.md`).
5. Real Entra ID and Google validation.
6. Phase 3: the Windows SID channel and Windows Hello (NOT_IMPLEMENTED).

Production stays NOT_READY.

## Final Convergence Sprint 2026-12-23 (branch, not merged)

- Done: Windows full suite without failures, worker isolation, lease renewal, corpus retry, exclusive inference mode,
  local runtime circuit breaker, development factory, files pack, Linux launcher, runtime SBOM.
- Open rows and owner decisions: `docs/audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md`, last section.

## Controlled Dogfood

Begin only after critical and high findings are closed, the task-to-acceptance path is validated on Windows and VMware Linux, mobile remote intent behavior is verified, and repository/publication boundaries are reviewed.

Separately, local dogfood is a CONDITIONAL GO at the immutable tag `PADOS_RC2_LOCAL_DOGFOOD_V1`, for local,
supervised, non-sensitive use only (`docs/releases/PADOS_RC2_LOCAL_DOGFOOD_V1/DOGFOOD_BOUNDARY.md`).

## Capability and Runtime Expansion

- Local intelligence stack and measured model benchmarks (Stage B Local Intelligence V1: ACCEPTED; see
  `docs/architecture/MEASURED_CAPABILITY_EXECUTION_CONTRACT.md`)
- Storage Flexibility V1: small authoritative state locally, large assets by reference
  (`docs/architecture/STORAGE_FLEXIBILITY_V1.md`)
- Enterprise interop: the Enterprise Local Runtime Adapter pattern
  (`docs/architecture/ENTERPRISE_LOCAL_RUNTIME_INTEROP.md`, `pados.local_intelligence.runtime_evidence`) and
  the Governed Outcome Learning Adapter pattern (`docs/architecture/GOVERNED_OUTCOME_LEARNING_INTEROP.md`,
  `pados.learning.external_outcomes`). Generic reference adapters are in place. Deployment-specific connectors
  stay with their owners.
- Live OCR and Vision engines: the text-layer path is live on Linux. Scanned-PDF OCR is NOT_VALIDATED: a
  rasterizer adapter and a Tesseract worker are needed (DI-4), and no live Windows run was made.
- Embedding and reranker capabilities: EXPERIMENTAL in PR #24. Pinned local FastEmbed/ONNX models are
  live-validated on Windows and VMware Linux on a synthetic corpus. Rerank stays SHADOW. Next: subprocess
  isolation (DI-1), an embedding cache when measured need appears (DI-3), and a real-corpus evaluation (DI-7).
- Capability Packs (Pack V1 is the current phase; see above) and deterministic algorithm integrations
- Governed Skills and MCP: registration, review and authorization are in place (`docs/capability/MCP_SKILLS_AND_RUNTIMES.md`).
  Next: MCP calls and skills as steps of a longer plan, network isolation of MCP servers, inbound HTTP.
- Office and engineering adapters, including CAD capability evaluation

Large models and optional OCR/Vision engines are runtime expansion work; they are not prerequisites for deterministic product-contract validation.

## Usage-Driven Product Work

- Refine Work Map navigation, topology, and mobile task controls from dogfood evidence.
- Add Mac and additional Home Base environments after platform-specific validation.
- Expand live network, hotspot, and intermittent-connectivity UAT.

## Engineering Operability

The operability remediation (OP-001 to OP-010) is on `main` (landed through PR #26 on 2026-11-14); OP-004 (deadline propagation) is partial, with its limits listed. Status, remaining work and unblock conditions for each item and for the PR #19 residuals are in
`docs/audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md`. Infrastructure-dependent follow-ups:

- A running metrics collector and dashboards. Alert rules exist (`deploy/observability/pados-alerts.yml`).
- Pack manifest schema v2 for retry limits and health intervals (OP-009), an owner decision.
- Cross-database approval fencing for the Product Loop (R19-1), an owner-approved design.
- Health contracts for the remote listener and the learning loop (C07, C12).

The current backlog, critical path and owner decisions: `docs/releases/PADOS_CONVERGENCE_2026-12-23.md`.

## Pending Evidence

- Live OCR backend
- Herdr live UAT
- Physical hotspot/cellular UAT
- Local model benchmark: done on the Windows reference node (Stage B); other devices pending
- Real REA and OpenMAIC runtime validation: `NOT_VALIDATED`; the adapters are contract- and failure-tested against
  fakes only
- AI Scientist real runtime validation
- Public redistribution rights and license decision
