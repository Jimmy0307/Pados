# PADOS final convergence: backlog, acceptance and owner decisions (2026-12-23)

> **2026-12-24:** what is complete, partial or missing is recorded only in `docs/completion/PADOS_MASTER_COMPLETION_MATRIX.md`. Where this file says
> COMPLETED, READY or "not built" and the matrix says something else, the matrix is right.

Branch `feat/final-convergence-sprint-20261223`, from `main` at `8dd1253`. Nothing here is merged, published or
approved. State of the software: **`PADOS_COMPLETION_PENDING_SOFTWARE_AND_EXTERNAL_GATES`** (section 6 says why).

Pull request #42 is frozen as the validated checkpoint: tag `checkpoint/pr42-01c48cf`, commit `01c48cf`, tree
`6905247b5abc5ee42fd72b5a91dc17ae568932d7`. Work continues on `feat/convergence-increment-2`.

This file is the index of the sprint. Details stay in the documents it names.

## 1. Where each deliverable lives

| Deliverable of the mandate | Document |
|---|---|
| Master spec | `ARCHITECTURE.md` (current); `docs/PADOS_MASTER_PLAN.md` is a July 2026 snapshot |
| Architecture | `ARCHITECTURE.md`; contracts in `docs/architecture/` |
| Development log | `CHANGELOG.md` |
| Feature completion matrix | `docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md` (November) and section 2 here (December) |
| Residual register | `docs/audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md`, last section |
| Security acceptance | `docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`, `SECURITY_REGISTER_2026-11-14.md`, `THREAT_MODEL_V1.md` |
| Final test report | section 4 |
| Release readiness | section 6 |
| Architecture diagram | `docs/architecture/public/*.mmd`; the factory: `development-factory-2026-12-23.mmd`. Archify was not installed, so Mermaid was kept |
| Release candidate package | section 5 |
| Commit inventory | section 7 |
| Owner decisions | section 8 |

Historical snapshots, not current specification: `docs/PADOS_CURRENT_STATUS.md`, `docs/PADOS_PHASE_ROADMAP.md`,
`docs/PADOS_MASTER_PLAN.md`, `docs/releases/*2026-11*`.

## 2. Backlog

### COMPLETED (code, tests and evidence on this branch)

| Track | Item |
|---|---|
| B | Windows Job Object containment for PDF and OCR workers; operator decisions by Windows SID (the 163 Windows failures are gone); TaskLoop lease renewal, retry and time budget; corpus retry; dependency upgrades for every alert open on 2026-12-23 |
| C | Circuit breaker for local models; `pados model list / register / authorize / revoke`, so authorizing a measured model needs no hand-written JSON |
| D | Exclusive inference mode; routing between small model, large model and tools |
| E | Development factory: goal, plan, isolated candidate, checks, cross-provider review, repair, Decision Requests, resume |
| F | Backup sets with verified restore; reranker SHADOW by default |
| G | `files` pack: Office, spreadsheet, code and Git data |
| H | zh-TW on every page; a work request can ask the authorized local model for a summary draft |
| I | Malware scanner setting works; person-at-the-terminal confirmation shared by factory and model authorization |
| J | Linux launcher; SBOM inside the runtime package; restore into a server older than the client programs |

### IMPLEMENTATION_REQUIRED (possible in software, not done)

| Track | Item |
|---|---|
| B | Dashboards and a running collector (`/metrics` and alert rules exist); log rotation; durable audit of identity events |
| C | Only Ollama is wired as a governed runtime; llama.cpp runs in exclusive mode only. No resource reservation and no cost record. Measuring a model is two scripts pinned to `qwen3:8b` |
| D | The exclusive-mode model has no measured profile. Split GGUF files are refused |
| E | `ProjectControllerService.run_cycle` has no production caller |
| F | A document held by one project cannot be registered in another (owner decision 5). Ingestion takes PDF only. Knowledge relationships are never written. Backup sets are not encrypted. DI-1, DI-2 and DI-3 |
| G | Packs have no entry in the web product. The AI Scientist exists only in PR #17 |
| H | Not built: goal, task and dependency editor; AI chat; settings page; adding or removing a provider; model management page; PDF preview. The page language resets on reload (it is kept in page memory on purpose) |
| I | A WebAuthn device is registered from the Remote page, but the operator still pastes its descriptor into a file. Training decisions fail closed on Windows |

### VALIDATION_REQUIRED

A native reader has not checked the zh-TW wording. No live Tesseract run on Windows. Scanned PDFs of real quality. A
real corpus for the reranker (DI-7).

### EXTERNAL_DEPENDENCY (NOT_LIVE_VALIDATED)

Entra ID and Google tenants; an enterprise AI gateway; a physical security key or phone; a real ClamAV; REA and
OpenMAIC runtimes; hosted CI on this branch; macOS.

### OUT_OF_SCOPE

Any redesign of the sealed authority core (R19-1 needs one). Model output as an accepted result (R19-6): a draft stays
a draft.

## 3. Critical path

```mermaid
flowchart LR
  A[Windows containment and SID] --> B[Full suite green on Windows]
  B --> C[Factory and model authorization]
  C --> D[Security reviews]
  D --> E[Package and clean install]
  E --> F[Owner review of the pull request]
  F --> G[Hosted CI on the merge commit]
  G --> H[Owner: release]
  I[Entra, Google, gateway, physical key] -.-> H
```

Everything left of F is software. F to H need the owner.

## 4. Test report

Commit under test: `01c48cfbe2e1dd6150cb66ad7fc0087bd64453dc`. Later commits on the branch change documents only.

| Check | Command | Result |
|---|---|---|
| Full Windows validation, 35 steps | `scripts/validation/windows_validate.py <worktree> <out> 56222 --profile full` | 34 steps exit 0; `pester` exit 3, see below |
| of which full Python suite | `pytest tests --ignore=tests/integration` | 5858 tests, 0 failures, 155 platform or opt-in skips, exit 0 |
| of which six PostgreSQL suites | `scripts/release/postgres_integration_gate.py` | exit 0 |
| of which web | `npm run typecheck`, `npm test`, `npm run lint`, `npm run build`, `npx playwright test` | exit 0; 263 unit tests |
| Launcher (Pester) | `Invoke-Pester -Path tests/launcher` | 3 of 56 failed inside the validation, because the calling shell held `PADOS_DB_*` variables for a test database and these win over `.env`. Run again without them: 56 passed, exit 0 |
| Hosted CI, Linux, Windows, macOS | [rc-ci run 51268494074](https://github.com/Jimmy0307/Pados/actions/runs/51268494074) | success, with the sandbox boundary tests on Linux and PostgreSQL 16 |
| CodeQL, dependency review, secret scan | pull request #42 | success |
| Independent review | two security reviews of the factory, one of model authorization, one code review | no CRITICAL or HIGH open; every finding of the last two fixed |

Live runs with real processes on Windows 11 and PostgreSQL 18, all exit 0:

| Run | Result |
|---|---|
| `scripts/dogfood/local_dogfood_e2e.py` | PASS |
| `scripts/dogfood/identity_e2e.py --playwright` | PASS; the real identity provider is NOT_LIVE_VALIDATED |
| `scripts/dogfood/product_flow_e2e.py --playwright` | PASS |
| `scripts/dogfood/work_map_resources_e2e.py --playwright` | PASS |
| `scripts/dogfood/gateway_simulated_e2e.py --playwright` | SIMULATED_E2E_PASS (simulated gateway) |
| `scripts/dogfood/local_summary_e2e.py --playwright`, qwen3:8b on Ollama | 12 of 12 PASS, on the working tree committed as this commit |

Logs, reports and the package are kept on the build computer in `PADOS-handoff/final-sprint-20261223/`, not in Git.

The historical Windows failures: the recorded list names 170 test cases. 169 now pass, none is skipped. The last one
checks a workflow file (`pages.yml`) that did not exist on `main` at the baseline. The 155 skips are listed one by one in
`docs/audits/SKIPPED_TESTS_2026-12-23.md`.

### The 17 acceptance steps

| Step | Evidence | Class |
|---|---|---|
| 1 Clean install; 2 databases; 3 start | `install.acceptance.js`, from the packed tarballs, offline, into a temporary home | LIVE |
| 4 Browser pairing | `identity_e2e.py`, `product_flow_e2e.py` with a real browser | LIVE |
| 5 Project; 8 plan; 9 work request; 10 approval; 11 worker; 12 evidence | `product_flow_e2e.py --playwright` | LIVE |
| 6 Import a document | Markdown: `product_flow_e2e.py`. PDF into the corpus: PostgreSQL suite `d4-handoff` | LIVE / integration |
| 7 Goal | `local_dogfood_e2e.py` (API). The web product has no goal editor | LIVE, API only |
| 13 ResultCandidate; 14 WebAuthn acceptance | `local_dogfood_e2e.py`: real server checks and real ES256 signatures, but a **software** authenticator in place of a phone or key | PARTIAL: physical device NOT_LIVE_VALIDATED |
| 15 Restart; 16 persistence | `local_dogfood_e2e.py`; install acceptance | LIVE |
| 17 Backup and restore | `test_backup_restore_postgres.py` on servers 16 and 18 | LIVE |

The steps are proven by several runs, not by one continuous session.

## 5. Release candidate package

Built by the hosted `rc-ci` workflow from the commit above, never published. Artifact `pados-rc-artifact` of run
51268494074; GitHub keeps it for 30 days. `scripts/release/rc_manifest.py verify` with the expected commit and tree: OK.

| Package | SHA-256 |
|---|---|
| `pados-ai-runtime-linux-x64-0.1.0-alpha.1.tgz` | `a188b714a3f843b7a826eff5d3e73ce368085a1323129d93e16fd8a17c17e173` |
| `pados-ai-runtime-win32-x64-0.1.0-alpha.1.tgz` | `1bb446ecea49a783d26f0c10c61cbf37e0af71f487dd4d6cd89f7805e8d1c2f0` |

- Install acceptance with a real database (install, start, restart, update, rollback): hosted Linux, and these exact
  Windows packages on Windows 11: 5 of 5 each.
- Contents: SBOM and license texts are inside. A search of the file lists found no `.env`, key, model, log, database or
  dump file; a search of the unpacked Windows package found no personal path or address.
- macOS packages are not built.

## 6. Readiness

| Label | Claimed | Why |
|---|---|---|
| `PADOS_SOFTWARE_COMPLETION_VALIDATED` | **No** | Section 2 still lists software that is not built |
| `PADOS_RELEASE_CANDIDATE_READY` | **No** | The owner has not reviewed the branch; section 2 lists external validation that is missing |
| `PADOS_COMPLETION_PENDING_EXTERNAL_GATES` | **No** | Software work is left |
| `PADOS_COMPLETION_PENDING_SOFTWARE_AND_EXTERNAL_GATES` | **Yes** | Section 2 |

Not Production Ready.

## 7. Commit inventory

| Commit | Subject |
|---|---|
| `d6ea387` | feat: contain untrusted workers in a Windows Job Object and issue operator decisions by SID |
| `9ae4cff` | fix: keep TaskLoops and corpus batches retryable |
| `8f2967b` | docs: record the closed Windows, TaskLoop and corpus residuals |
| `b9b09bd` | feat: add a governed Claude Code maker to the product loop |
| `ea19963` | feat: exclusive inference mode, backup sets and safer defaults |
| `5ec20e3` | feat: files capability pack for Office, spreadsheet, code and Git data |
| `ebfebe8` | feat(web): zh-TW by default on every operator and remote page |
| `b5a4aac` | feat(release): Linux launcher, runtime package SBOM, dependency ranges of PR 40 and 41 |
| `939fb80` | fix(runtime): circuit breaker for local models and a malware scanner setting that works |
| `a0e08e3` | feat: development factory with isolated candidates, sandboxed checks and cross-provider review |
| `4994de6` | feat: authorize a measured local model from the CLI and summarize in the Control Center |
| `b98b73f` | feat: health of optional projections and Prometheus alert rules |
| `d41a4fd` | fix: findings of the hosted CI |
| `884fc0e` | fix: restore a backup set into a server older than the client programs |
| `01c48cf` | fix: findings of the independent code review |

## 8. Owner decisions

> The state of 2026-12-23. The present list is `docs/completion/OWNER_DECISIONS.zh-TW.md`.

| # | Decision | Recommendation |
|---|---|---|
| 1 | Review and merge the pull request | Review the factory and `src/pados/cli/model.py` first; both let programs or models do more |
| 2 | Close PR #40 and #41 | Close after the merge: their content is on this branch |
| 3 | Older open pull requests (#3 to #7, #9 to #15, #17) | #17 (AI Scientist) needs a decision on its own; #15 (vite 8) conflicts |
| 4 | Dismiss 10 CodeQL alerts as false positives | Yes; reasons are in the security register |
| 5 | Let one document belong to several projects | Yes, as its own migration: it changes the primary schema of existing databases |
| 6 | Encrypt backup sets | Decide who keeps the key first; a lost key means a lost backup |
| 7 | A health endpoint on the remote listener that needs no login | Keep it closed |
| 8 | Delete old logs automatically, and after how long | Your data: nothing is deleted today |
| 9 | Sessions on by default for new installs | Yes, after you have used pairing yourself |
| 10 | Real tests: Entra ID, Google, enterprise gateway, security key, ClamAV, real corpus | Needs your accounts, devices and documents |
| 11 | License and the public name of a release | Before any publication |
