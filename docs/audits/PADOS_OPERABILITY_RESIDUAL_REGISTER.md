# PADOS Operability Residual Register

Sidecar to [`PADOS_ENGINEERING_OPERABILITY_AUDIT_2026-11-01.md`](PADOS_ENGINEERING_OPERABILITY_AUDIT_2026-11-01.md) and
the [remediation plan](../superpowers/plans/2026-11-01-pados-operability-remediation.md). The audit and the plan stay
frozen as imported (byte-identical to commit `9220e5d`). This file only adds tracking.

**The present is in the last section, [State on 2026-12-25](#state-on-2026-12-25).** The sections before it are the history, in the order in
which they were written; a row there can say OPEN and be closed below.

- Audit baseline: `6f5eecb6a98cc61edabdbba7a2a653ee0aa2d416`, as written in the plan.
- Implementation baseline for this round: `main` at `69716ed91237d0bc9ceba41404aedec42f4a7c3e`, the merge of PR #19 into
  the audit baseline. Findings that cite source lines refer to the audit baseline; this round changes the code at the
  implementation baseline.
- Not imported from `9220e5d`: the three architecture-explorer files under
  `runtime/artifacts/reports/pados-architecture-explorer-20261031/`. They are machine-local report artifacts, not
  product documentation. The audit's closing reference to that `index.html` points to the operator's local copy.

## OP numbering: audit backlog vs remediation plan

The audit backlog and the plan number two items differently. This round uses the **plan's** numbers for OP-001 to
OP-007, because the plan is the implementation contract, and the **audit's** numbers for OP-008 to OP-010, which exist
only in the audit.

| This round | Plan item | Audit backlog item |
|---|---|---|
| OP-001 | Cross-boundary context and error contract | OP-001 |
| OP-002 | Runtime validation gate | OP-002 |
| OP-003 | Health semantic convergence | OP-003 |
| OP-004 | Deadline, retry, idempotency and lease propagation | OP-004 |
| OP-005 | Failure injection and recovery runbooks | **OP-006** (recovery path) |
| OP-006 | CI operability gate | **OP-005** (CI proves no operability) |
| OP-007 | Browser request deadline and stale action | OP-007 |
| OP-008 | (not in plan) | OP-008 metrics and trace spans |
| OP-009 | (not in plan) | OP-009 pack/adapter operability contract |
| OP-010 | (not in plan) | OP-010 naming and documentation consistency |

## OP status (branch `feat/operability-remediation-20261101`)

"Implemented" means code, tests and docs are on the branch. It does not mean runtime acceptance. Per-lane runtime
evidence binds to one exact commit and is machine-local: the PR description lists it for the validated head, and
GitHub CI counts only once a run exists for that commit. "Partial" means part of the item is implemented and the
rest is listed with its limit.

| OP | Status | What landed | Remaining (with unblock condition) |
|---|---|---|---|
| OP-001 | Implemented | `pados.operability` context and `pados.error.v1` envelope across API, TaskLoop, worker jobs, capability executor, CLI, healthcheck and browser (OP-007). The trace is stored beside sealed content, never inside it. | None in scope. |
| OP-002 | Implemented | Lane registry, per-target gate (report and `--claim`), and an index builder and `verify`. Each lane's runner-record format and complete set of required checks are fixed in the registry (`source`), and `runtime_lane_sources.read_source` is the single interpreter: the gate re-reads the record on every report and `--claim`, so a hand-edited index (PASS / exit 0 over a failing record) or a spec that narrows the checks gives no PASS. Sources: Windows gate summary, VMware chain summary, E2E result (runner contract v1: the registry's exact step list, each once and PASS, a `full` run; a reduced run is NOT_VALIDATED), the PostgreSQL gate's v1 record (suite reports re-hashed, each bound to its own gate name and exact test paths, per-suite minimums), and a GitHub Actions bundle of the unmodified check-runs, jobs, workflow-runs and annotations responses (each required check bound to its workflow file, job and executed steps in this repository; freshness from the oldest required run; a dependency review that reports an environment blocker is NOT_VALIDATED). A completed failure is always FAIL, never hidden behind a not-validated reason. Every record must carry its own finish time and platform. A lane with no machine source can never PASS. The doc states that the gate proves binding, not content or authorship. CI runs the report. | Required `production` lanes stay NOT_VALIDATED or FAIL until their evidence exists (R19-3, R19-6, and the REA/OpenMAIC/AI-Scientist-v3 lanes). The record bytes are not authenticated (no signature): a forged record in the right format still binds; a SHA-256 proves byte identity, not who wrote the bytes or that the tests ran (pinned by a test). The GitHub workflow identity is the file's path at the commit; what it does is code under review. The Windows and VMware runners are in `scripts/validation/`; a test pins their gate names to the registry (L5). |
| OP-003 | Implemented | `/health/live` and `/health/ready` (`pados.health.v1`), bounded probes, no driver text in `/health`, and an optional `corpus_database` check (probed only once the operational lane answers; an absent database is NOT_CONFIGURED). | C07 (remote listener), C12 (learning) and C17 (optional projections) have no health contract of their own; C08 still lacks a contract record. |
| OP-004 | Partial | Parent deadlines reach PostgreSQL statements (`statement_timeout` per transaction, honest `write_occurred`), registered command workers, model provider calls and compute-node calls; bounded retry; idempotency content conflicts for messages, work requests, approvals, task goals, task plans and loops, and a replay records no second capture event. A route key reused for a different route is refused by the audited approval-binding check, not by a generic conflict. A mutation inventory (approval decisions are STATE_GUARDED). TaskLoop lease renewal and fencing for every step: an owner-less operator step acts as the loop's starting owner and is fenced like any other; a deferred model result is recorded only while the stepping owner still holds the lease (otherwise the job goes back to ROUTED for the holder, `LOOP_LEASE_LOST`), and the resumed iteration re-checks it; `LOOP_STARTED` names only an owner that got the lease. | Deadline limits: persisted job deadlines do not take the parent budget (by design), sessions outside `session_scope` and work handed to another thread carry none, and the statement timeout is per statement. (Closed in `9ae4cff`: the lease is now renewed during a long model call.) Owner-less steps share the starting owner's identity, so two operator surfaces on one loop are serialised (row lock, single active iteration) but not fenced from each other; a multi-instance scheduler must pass its instance id. Cross-database fencing (R19-1). |
| OP-005 | Implemented | Deterministic failure injection (`failure_injection` marker) and recovery runbooks for every component, including the Product Loop, learning loop, capability packs and optional projections. | Where the code offers no recovery tool (truncating an unanchored advice-log entry, reclassifying a project), the runbook says so. |
| OP-006 | Implemented | `operability_gate.py` with 17 components, run in CI; dangling references fail and gaps stay INCOMPLETE. | 4 components INCOMPLETE with named gaps: C07 and C12 and C17 (health), C08 (contract record). COMPLETE means the records exist; C06 and C13 still report their runtime lanes as NOT_VALIDATED. |
| OP-007 | Implemented | `web/src/http.ts`: request id and envelope; a read deadline that covers the body; writes with no client deadline; REQUEST_TIMEOUT / WRITE_OUTCOME_UNKNOWN / SESSION_STALE; safe-read-only retry; duplicate-write protection scoped per client (two remote sign-ins never share a request or a step-up challenge). The remote CORS allow-list carries the new headers, and remote PWA notices give per-outcome guidance with the request id. | None in scope. |
| OP-008 | Foundation implemented | Bounded metrics catalog (method label limited to standard methods, a cap of 2048 series per metric), `/metrics`, and W3C `traceparent` propagation in logs and downstream headers. | Exporter, dashboards, alerts and span export need deployment infrastructure. Other processes do not serve `/metrics` yet. |
| OP-009 | Implemented | Cross-pack contract (`pack_operability.py`): a checker per output, retryable codes transient-shaped, refusals never retryable, health is a bool. | Retry limits and health intervals need a manifest schema v2: an owner decision, since it changes every pack digest. |
| OP-010 | Implemented | Glossary, and a doc reference lint over all of `docs/` (0 findings) run in CI. | Persisted field names are not renamed (by design). |

## Independent review (2026-11-02)

An independent review of `origin/main...feat/operability-remediation-20261101` found no breach of the context
invariant: trace stays beside sealed content and never enters receipts, ledger hashes or CAS. Its eight findings and
their outcomes:

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | HIGH | Owner-less loop steps renewed or revived any holder's lease, blocking takeovers | Fixed in `2262f95`, with PostgreSQL tests that failed before the fix |
| 2 | HIGH | Remote CORS refused the new browser headers, breaking the cross-origin Remote console | Fixed in `fed562e`, with a preflight test that failed before the fix |
| 3 | MEDIUM | Writes inherited the 15 s read deadline, and the budget header capped server model calls | Fixed in `76c2ba5`, with a test that failed before the fix |
| 4 | MEDIUM | The lane index took PASS, commit and freshness from the spec author | Fixed in `b5f1c8d`: PASS only from a machine-written runner record |
| 5 | MEDIUM | Task goal and loop creates silently returned the old row on key reuse | Fixed in `2262f95` (approval decisions reclassified), with tests that failed before the fix. A named route conflict added there was reverted: it pre-empted the audited RC2 D1 approval-binding refusal, and the VMware PostgreSQL gate caught it. |
| 6 | LOW-MEDIUM | Arbitrary request methods could fill the metrics series cap | Fixed in `f3a8765` |
| 7 | LOW | Each readiness request started a probe thread; a hung database accumulated them | Fixed in `f3a8765` (one probe in flight per app) |
| 8 | LOW | The browser read deadline stopped at the response headers | Fixed in `76c2ba5`, with a test that failed before the fix |

## Pre-merge review (2026-11-03)

Six problems were found in the review of the branch before merge. The two P1 bypasses were reproduced on copies of
the `402aa45` evidence before the fix: the hand-edited index gave `PASS / VERIFIED`, and the `ruff`-only spec built a
PASS. Each fix has a regression test that failed on the previous code. The one exception, R19-7's Windows run, is
noted below.

| Finding | Fix |
|---|---|
| P1: the lane gate trusted a hand-edited index, and a spec could choose the gates that make a lane PASS | `39269ee`: registry-bound sources, re-read at the gate |
| P1: owner-less TaskLoop steps were never fenced; the deferred model completion dropped the owner | `577603c`, refined in `1a7d957` |
| P2: the remote single-flight map was shared between clients | `b1ec08f` |
| P2: the parent deadline did not reach PostgreSQL or command workers | `6a58380`, refined in `4e83d5d`. OP-004 is marked Partial with its limits |
| P2: an idempotent replay recorded a second capture event | `7cccfa7`, with a cross-transaction case in `15a29b4` |
| R19-7 candidate: the Markdown reference probe blocked on a FIFO | `785fc28`. VMware/Linux: the old probe hit the 20 s guard and the fix passed. On Windows the test is skipped (no FIFOs) |

An independent review of `402aa45..59ab085` found no CRITICAL or HIGH issues:

| # | Severity | Finding | Outcome |
|---|---|---|---|
| M1 | MEDIUM | A GitHub check-runs record from a fork (same SHA, same app) read as PASS | Fixed in `a8ab8c4`: the repository is bound and the app id pinned |
| M2 | MEDIUM | `write_occurred` was NO after an earlier commit in the same scope | Fixed in `4e83d5d` |
| M3 | MEDIUM | A fenced owner wrote FAILED onto the new holder's job | Fixed in `1a7d957`: the job is handed back as ROUTED, re-run and completed |
| M4 | MEDIUM | The optional Corpus probe could starve the required readiness checks | Fixed in `8e39a8f` |
| L1–L4 | LOW | A default platform, an mtime fallback for staleness, no suite minimums, and WSL invisible to the PostgreSQL record | Fixed in `a8ab8c4` |
| L5 | LOW | The Windows and VMware runners are not in the repository, so the gate names are not cross-checked | Fixed (branch `feat/runtime-hardening-20261111`): `scripts/validation/` holds the Windows runner, its lane-record converter and the VMware chain; `tests/release_supply_chain/test_validation_runners.py` keeps their gate names equal to the registry's required checks |
| L6 | LOW | `LOOP_STARTED` could name an owner that never got the lease | Fixed in `1a7d957` |
| L7 | LOW | The statement timeout is per statement | Documented (OP-004, Partial) |
| L8 | LOW | `xmax = 0` replay was tested only within one transaction | Test added in `15a29b4` |

## Pre-merge review, round 2 (2026-11-04)

Codex re-checked `9c91a88`. The hand-written index and narrowed-gate fixes held; three binding gaps remained. Each
was reproduced on the real `9c91a88` evidence before the fix (a 24-step Windows E2E record cut to one step, the
residual suite report copied into the migration slot and re-hashed, one required check 40 days old: all read as
PASS) and refused after it.

| Finding | Fix and test |
|---|---|
| E2E required steps were not bound; a `--skip-acceptance-suite` run could stand in for the full lane | `c6ef880`: the registry lists the step list (a test keeps it equal to the runner's), the runner records `runner_contract` and `run_mode`; missing, repeated, unexpected and renamed steps and a reduced run are refused (`test_op002_lane_source_identity.py`) |
| A PostgreSQL suite report was bound by hash, commit and counts only | `c6ef880`: gate name and exact test paths per suite, none missing or empty (`SUITE_PATHS`, kept equal to the registry by a test); cross-suite copy, wrong, missing, extra and reordered paths, too few tests |
| GitHub freshness came from the newest check, and a check was matched by name, repository, commit and app only | `c6ef880`: per-check freshness (oldest decides; any future run fails), workflow file, job and step identity, `SOURCE_CHECK_NOT_EXECUTED` and `SOURCE_CHECK_ENVIRONMENT_BLOCKED`. PR #21's dependency review at `3b01111` really executed and still reads as PASS |

Independent review of this round (no CRITICAL or HIGH):

| ID | Severity | Finding | Status |
|---|---|---|---|
| R2-M1 | MEDIUM | A failed required GitHub check behind an incomplete one, or a failed reduced E2E run, read as NOT_VALIDATED | Fixed in `ae1a3c4` (failed parts first; RED on the previous reader, 5 tests) |
| R2-L3 | LOW | Re-run attempts relied on the API default | `ae1a3c4`: the collector asks `filter=latest` |
| R2-L4 | LOW | Duplicate check-run ids were accepted | `ae1a3c4`: refused |
| R2-L5 | LOW | How the jobs API reports a failed `continue-on-error` step is unconfirmed | Both outcomes are NOT_VALIDATED (documented); not pinned with a captured failing payload |

Running the Playwright suite (not part of CI) also showed two Remote console regressions from OP-007: network loss and
timeouts arrive as `RemoteApiError`, so the console never showed OFFLINE or RECONNECTING. Fixed in `5ca7711`
(`homeBaseUnreachable`); the refused-task spec now expects the OP-007 wording.

## Standard adoption checklist (§10), branch status

The checklist in [`PADOS_SERVICE_ENGINEERING_STANDARD.md`](../PADOS_SERVICE_ENGINEERING_STANDARD.md) is per component;
it stays unticked there. This is the status of the shared mechanisms each component now inherits. Per-component
coverage is the operability gate report (`scripts/release/operability_gate.py`).

| Checklist line | Status | Where |
|---|---|---|
| Purpose, I/O, state, dependencies, API, events, resources, security documented | Partial: contracts resolve for 17 components, with 5 listed gaps across 4 components | `scripts/release/operability_contracts.v1.json` |
| Request/correlation/run/project ids preserved across boundaries | Met | OP-001; `docs/operations/CONTEXT_AND_ERROR_RUNBOOK.md` |
| Structured, redacted logs for outcome, refusal, retry, timeout, lease loss, recovery | Met for the shared paths | OP-001, OP-004, OP-005 |
| Metrics and trace spans with bounded labels and documented ownership | Foundation met; no exporter | OP-008; `docs/operations/METRICS_AND_TRACE.md` |
| Stable error codes, category, retryability, safe message, write/evidence semantics | Met | `pados.error.v1`; OP-001, OP-007 |
| Deadline, retry, idempotency, lease/heartbeat explicit and tested | Partial: met in one database with the listed deadline limits; cross-database open (R19-1) | OP-004 |
| Startup/liveness/readiness/degraded health tested | Met for the core API, including the optional Corpus lane; C07, C12 and C17 have no health contract | OP-003 |
| Failure injection and recovery tests, or N/A justified | Failure-injection references and recovery runbooks resolve for all 17 components | OP-005, OP-006 |
| Runbook distinguishes evidence from assumptions | Met where present | `docs/operations/RECOVERY_RUNBOOKS.md` |
| CI/CD enforces the contract and reports skipped/not-validated lanes | Met | OP-002, OP-006, OP-010 CI steps |

## Local usability (branch `feat/local-usability-20261103`, PR #21)

Scope: one user, this computer, supervised, synthetic or non-sensitive data. Found by walking the journeys on
Windows 11 from a fresh clone (round 1), then by Codex review of `3b01111` (round 2).

| ID | Finding | Status |
|---|---|---|
| F1 | `pados doctor --json` printed a log event after the JSON | Fixed (`39789de`, `c1e90d6`): CLI log events go to standard error |
| F2 | The quickstart's web URL is the Remote sign-in | Fixed (`b08cf6f`, `3b01111`): the sign-in links the local console; the launcher opens `/operator.html` |
| F3 | An empty project list said "Loading projects…" forever | Fixed (`b08cf6f`) |
| F4 | The control token could decide a ResultCandidate's approval and strand the candidate (no CAS bypass) | Fixed (`2d4937f`): `RESULT_ACCEPTANCE_REQUIRES_STEP_UP` |
| F5 | A step on a paused or cancelled loop said only "conflict" | Fixed (`eea457a`): `LOOP_NOT_RUNNING: the loop is …` |
| F6 | The E2E never checked `/health/live` and `/health/ready` | Fixed (`a4da7e7`) |
| U1 | The inbox's Open for a result acceptance pointed at an API route | Fixed (`5603cf7`): inbox items carry `open`; it opens the Remote console's Actions view, whose sign-in names what is needed (a Remote sign-in and an enrolled WebAuthn device). Playwright and unit tests |
| U2 | Page links were absolute and left a sub-path build (`/Pados/`) | Fixed (`5603cf7`): joined to Vite's `BASE_URL`; checked in Chromium on a `/Pados/` build |
| U3 | An unknown `PADOS_LOG_LEVEL` crashed every command, `--help`, `init` and `doctor` included | Fixed (`929aacf`, value no longer echoed in `fc95ac4`); `doctor` outside the checkout now says `WORKTREE_IMPORT_PATH_MISMATCH` |
| U4 | Comments said the step-up proof is consumed in the decision transaction | Corrected (`93d6af7`, `fc95ac4`): consumption commits on its own, the approval and candidate decision commit together later, and a REJECT has a third step. Not atomic; a PostgreSQL test pins the failure between them (proof spent, nothing decided, replay refused, a fresh step-up decides) |
| U5 | The web launcher ran uvicorn directly, skipping `pados serve`'s start-up refusals | Fixed (`1544b76`, `fc95ac4`): it runs `pados serve`; Pester covers the default token, a non-loopback host and a unique token (Pester is not part of CI) |
| U6 | Work requests and approvals needed API scripts | Fixed (`a86d860`): the Control Center creates work requests and approves, rejects or revises work package approvals through the existing `/control` routes and control token, after the person confirms the exact approval; result approvals stay step-up only |
| U7 | A work request made in the Control Center had no TaskEnvelope, so after its approval a plan bound to a product goal (the ResultCandidate path) was refused with `TASK_ENVELOPE_REQUIRED_FOR_RUNTIME_BINDING` (found in the 2026-11-09 human walkthrough) | Fixed: the form asks for the capability the work needs; `POST /control/work-requests` with `requested_capability` captures the envelope server-side through the existing intake helper (as the Remote console does), bound to the project's classification and the current ScopeVersion; a retry with the same key (also a concurrent one) returns the stored record. Requests without a capability are stored as before. The capability only narrows: a bound step needing another one is refused before it routes (`CAPABILITY_BINDING_INVALID`). The Remote console task list now selects remote intents only, so local tasks cannot fill its limit. Limits: the envelope keeps its capture-time ScopeVersion (a stale request needs a new one); locally captured tasks do not appear in the Remote console task list. Unit, PostgreSQL (`d1-binding`) and Playwright tests |
| U8 | The live dogfood E2E gave each `/api/health` probe 2 seconds, but one answer takes about 2-3.5 s on the validation hosts (it opens fresh engines for two databases and reads metrics), so a healthy server could fail the run (VMware `-claude-20261110-r2` at `af6d0b3`: `pados serve did not become healthy`) | Fixed in the E2E harness: a probe may wait up to 30 s for its answer, the whole wait is bounded at 300 s, and a server that exits is still refused at once. Product behavior is unchanged. Unit tests. The slow endpoint itself was then fixed in branch `feat/runtime-hardening-20261111` (`ed21a75`):
  - One engine per database.
  - The table list is read once.
  - Plain `count(*)` with no table reflection. |
| U9 | When the live dogfood E2E failed while starting `pados serve`, it left that server running: the caller's cleanup had no handle to it. The server kept the API port, and the next run's health probe was answered by it (VMware `-claude-20261111` at `eb112a3`: 403 for every token, not ready, against a removed database) | Fixed in the E2E harness: a server that does not become healthy is stopped before the error is raised, and a run refuses to start when anything already listens on its API port, so a run only ever talks to the server it started. Product behavior is unchanged. Unit tests |
| R2-M2 | (review) A build served from another host would have sent the typed control token there | Fixed (`448427f`): the token field and every control request refuse off loopback (`CONTROL_TOKEN_LOCAL_ONLY`) |
| R2-L6–L9 | (review) the reject step, the echoed log value, a `localhost` backend, one idempotency key per request and late approval responses | Fixed (`fc95ac4`, `448427f`) |

Still open for local use (each needs a product or owner decision, not a code fix in scope):

| Gap | Why | Unblock |
|---|---|---|
| Approval requests (WORK_ROUTE subjects), goals, plans and loops have no form | Writing the subject (capability, command, worker, maximum risk) decides what work may run | A product decision on which commands a person may request from the console, then a form over `POST /control/approvals` **2026-12-24:** goals, tasks, plans and work requests have pages now; a person chooses from the offered kinds of work. |
| Project creation is CLI-only | No API route creates a project | Decide whether projects are created from the web. **2026-12-24:** closed, projects are created on the page Projects. |
| A result is accepted only in the Remote console | Needs `PADOS_REMOTE_CONFIG`, an actor and an enrolled WebAuthn device | The owner configures Remote Operations and enrols a device. **2026-12-24:** the Control Center accepts results with a security key registered on this computer (`docs/identity/ACCEPTANCE_KEYS.md`). |
| The control token is pasted into the console each time | Kept in page memory only, by design | A local session exchange would be new authority design. **2026-12-24:** closed, a browser is paired once (`pados device pair`, or by the setup program). |
| Graceful stop (Ctrl+C) was not exercised; only a hard stop and restart | Interactive | A manual check by the owner |
| Real local model run (`qwen3:8b`) | Needs a new, exact, temporary `model_ref` authorization | The owner's decision (model, project, purpose, expiry, revocation). **2026-12-23:** run, see LOCAL-AI-SETUP below. |

## Residuals carried from PR #19 (still OPEN; merging PR #19 did not resolve them)

| ID | Residual | Status | Why it stays open | Tracked with |
|---|---|---|---|---|
| R19-1 | **Cross-database revocation race.** The Product Loop re-checks its approval (operational database) immediately before the state-proof CAS commit (proof database). The two checks and the commit are separate transactions, so a withdrawal in that instant is not caught. | OPEN | No cross-database atomicity exists. The OP-004 TaskLoop lease fences loop owners inside one database; it does not cover this race. **Unblock:** an owner-approved design where the proof-database commit is conditioned on an approval epoch token that a withdrawal increments, plus a PostgreSQL race test. The Product Loop stays disabled by default meanwhile. | OP-004 (lease/fencing); `docs/product/PUBLIC_API_BOUNDARY.md`, "Product Loop dispatch authority" |
| R19-2 | **Cloud egress classification covers only labels.** Cloud dispatch is gated on the project's recorded classification plus bundled enterprise evidence. Workspace file contents are not classified; the project label is the operator's statement about them. | OPEN | Content classification needs a policy decision and a classifier. Neither is authorized in this round. **Unblock:** an owner policy on what content classes block cloud egress, and an approved classifier. | Security backlog; `PUBLIC_API_BOUNDARY.md` |
| R19-3 | **Windows test residuals.** 126 full-suite failures and 25 `pack_focused` failures (28 test ids) are environment-dependent and identical on pristine `main`. Two timing-sensitive tests, unchanged since `main`, sometimes fail under load: `tests/local_intelligence/test_benchmark.py::test_total_deadline_is_total_not_per_read` (Windows) and `tests/local_intelligence/test_stage_c_llama_cpp_adapter.py::test_an_in_place_rewrite_that_restores_the_mtime_is_not_served_from_the_cache` (Linux). The redaction performance tests in `tests/consolidation/test_clean_room_performance.py` (a 1.0 s limit per call) also fail on both platforms (Windows and VMware runs at `eb112a3`): measured idle on 2026-11-11, `redact` on 2 MiB of spaces around a bearer token takes 0.99-1.5 s on the VMware VM and up to 0.8 s on Windows, almost all in the first pattern (the `name = value` keyword detector, about 1.0 s alone), whose leading lookbehind and case-insensitive keyword alternation give the regex engine no literal prefix to skip ahead with. Addressed in branch `feat/runtime-hardening-20261111` (`24fc8d6`), with the limit unchanged:
  - Every detector now starts on a literal the regex engine can skip to.
  - `tests/consolidation/test_redaction_equivalence.py` requires the same decision as the previous patterns, kept
    verbatim as an oracle.
  - The Windows run at `74d8e7a` still failed its own 0.5 s check (0.58 s): measured idle afterwards, 2 MiB of
    whitespace took 0.22-0.5 s on Windows, almost all in the stem gate. A regex over per-letter classes gives the
    engine nothing to skip to. The gate is now a substring search after folding the four IGNORECASE extras and
    lower-casing (`_has_credential_stem`). A test checks every code point that IGNORECASE matches against a stem
    letter folds to that letter. 400,000 generated inputs gave the same decision as the oracle. The same inputs
    now take 0.03-0.13 s on Windows.
  - Still open: text that holds a stem (for example `token`) followed by MiBs of other text reaches the assignment
    pattern itself, which takes about 0.6 s per MiB on Windows. No current test or contract covers that shape.
  - The benchmark fake runtime now sends its first essay chunk at once (`fb59c62`), so the deadline tests no
    longer depend on a 0.5 s margin.
  - That was not the Windows cause. The Windows run at `4212c12` failed
    `test_total_deadline_is_total_not_per_read` again, with 0 chunks after 1.77 s. httpx builds a CA-verifying
    TLS context for every `Client`, even for this plain-HTTP loopback endpoint. Loading the CA bundle took
    1.3-1.7 s on the Windows host, inside the measured request: it used up the 1.5 s deadline and inflated every
    recorded first-token time. `OllamaClient` now builds that context once per process, at construction, and
    every client shares it, so verification is unchanged.
    `test_the_deadline_does_not_count_building_the_tls_context` failed before the fix. Run alone, the deadline
    test failed 5 of 5 times before the fix and passed 3 of 3 after it. | OPEN | They are not fixed. Each run reports them by comparing failure sets, never as PASS. **Triage (2026-11-11, Windows run at `034fce6`, 165 failing cases):**
  - 135 are OCR isolation: `tests/packs/ocr` and the `tests/pipeline` suites. `_isolated.run_bounded` refuses
    on win32 (`OCR_ISOLATION_UNAVAILABLE`) because no Job Object containment exists, so every isolated
    adapter reports unavailable and plans are `NO_FEASIBLE_CANDIDATE`.
  - 28 are operator decision issuance (`tests/capability/test_fabric_cr13*`): `OPERATOR_PLATFORM_UNSUPPORTED`
    on win32.
  - 2 are the benchmark timing tests.
  The first two groups fail closed by design.
  **Unblock:** an owner decision to build Windows Job Object containment for the isolated runner (process,
  memory and CPU limits, kill-on-close, and bounded pipe reads without `selectors`) and a Windows operator
  issuance path. Until then they stay FAIL, never PASS. | OP-002: lane `windows-full-suite` (`known_status FAIL`, required for `production`); OP-006 |
| R19-4 | `pados init` in a home first initialized with the development-only `PADOS_CLI_DEV_*` overrides refuses with `RUNTIME_RECORD_MISSING`; `--adopt-runtime` is the consent. | RESOLVED IN BRANCH (`3ea37f4`), pending final validation | Documented in `docs/install/TROUBLESHOOTING.md` beside the development overrides. A doc-only change; the behaviour was already fail-closed. | Docs |
| R19-5 | `--adopt-runtime` combined with a version mismatch still refuses (`UPDATE_REQUIRED`); the behaviour is correct in code but not pinned by a test. | RESOLVED IN BRANCH (`3ea37f4`), pending final validation | `packages/cli/test/inst1-init-consent.test.js` now runs the refusal with `--adopt-runtime` and `--adopt-runtime --yes`. The code was already correct, so the test pins existing behaviour; it did not fail first. | CLI tests |
| R19-6 | Live local model: measured execution was validated on Ollama 0.40.13. Model output never becomes a ResultCandidate and never reaches the CAS; that path does not exist by design. | OPEN (as a limitation) | MODEL OUTPUT != TRUTH. Report it as `NOT_VALIDATED` for governed acceptance, never as PASS. **Unblock:** a governed acceptance path for model output, approved by the owner. It does not exist by design today. | OP-002: lanes `local-model-governed-acceptance` (`NOT_VALIDATED`, required for `production`) and `local-model-measured-execution` (`does_not_cover` lists ResultCandidate/CAS, REA, OpenMAIC, AI-Scientist-v3) in `scripts/release/runtime_lanes.v1.json` |
| R19-7 | Earlier accepted LOW findings: no POSIX owner-only bits for local secrets on Windows (profile ACLs instead); the reference probe has no FIFO guard on POSIX; a stop request issued during server startup can be dropped. | OPEN (LOW) | The strongest candidate for the probe item, `src/pados/worker/probes/markdown_references.py` `_read_bounded`, was a real defect. On the VMware VM the old probe blocked on a FIFO named `*.md` (killed by the test's 20 s guard). It is fixed in `785fc28` (`O_NONBLOCK`, `fstat` regular-file and size checks). Neither PR #19's GitHub comments nor its reviews name the file, so the original item is not closed on a guess. The startup stop race and the Windows ACL note are unchanged. **Unblock:** confirm from the original review that the probe meant was `markdown_references.py`, then close that part; The startup stop race is fixed in branch `feat/runtime-hardening-20261111` (`1426937`): at startup the server
clears only a stop request older than its own process, so a `pados down` issued while it starts is honoured. | Security backlog |
| R19-8 | GitHub reports Dependabot alerts on `main`. They predate PR #19 and were outside its scope. | OPEN | Not triaged; no dependency change is authorized. On 2026-11-02 GitHub listed 27 open alerts: 3 critical (`npm:tinypool`, `pip:certifi`), 12 high (`npm:vite`, `npm:source-map-js`, `pip:pypdf`), 10 medium and 2 low. **Unblock:** owner authorization for a dependency-upgrade branch with lockfile, regression and supply-chain gates. | Supply-chain backlog **2026-12-24:** superseded by the CLOSED row below. |

## Document Intelligence (branch `feat/pados-acceleration-20261114`, PR #24, stacked on #22)

Real, governed dense retrieval, fusion, reranking and the evidence hand-off are covered in
`docs/packs/document_intelligence/README.md` and `BENCHMARK_2026-11-14.md`. An independent code review and a
security review ran on 2026-11-14 (code: APPROVE; security: 1 HIGH, 5 MEDIUM). The HIGH and the MEDIUM items
that code can fix were fixed test-first (`test_di_review_findings.py`):

- deadline per batch, a separate load deadline, recovery once a runaway call returns, daemon threads;
- a total input bound;
- verification cached on a stat fingerprint, with re-verification and unloading on change;
- unpinned model files refused, and offline mode forced;
- evidence ids bounded;
- the SHADOW order is the reranker's own top-k;
- ACTIVE ties keep the prior order;
- every raisable code is declared;
- an extension may report only adapters it registered;
- the fetch script stages, verifies, then moves, with unique quarantine names.

The rest is below.

| ID | Residual | Status | Unblock | Owner of the decision |
| --- | --- | --- | --- | --- |
| DI-1 | ONNX Runtime (third-party native code) parses the pinned model and tokenizes document text **inside the PADOS process**. A memory-safety bug would affect the whole process. `max_ram_mb` is declared but not enforced, and a runaway batch cannot be killed. | OPEN (MEDIUM, accepted for EXPERIMENTAL local-supervised use) | Run the engines in a `LOCAL_SUBPROCESS` worker with bounded IPC: a real kill, a memory cap (Job Object / rlimit), and crash isolation. Required before production or before raising the ceiling above CONFIDENTIAL. | Owner **2026-12-24:** closed for the product. Search by meaning over documents and memories runs in the model worker: a memory limit of the kernel, a deadline that ends the process, limited restarts. What stays there is OWNER-NET: on Windows the model worker has a Job Object and no network or file boundary (Linux: no new sockets). Still open for the pack engines outside the product, whose default is in-process. |
| DI-2 | Hash-then-load window: the engine reopens the files by path after verification. | OPEN (MEDIUM) | Load from a private copy made by the process, or require owner-only ACLs on the model root. | Owner (deployment policy) **2026-12-24:** closed for search in the product, which loads what it verified (since the worker, inside it); still open for the opt-in pack engine. |
| DI-3 | The dense stage re-embeds every passage per query: 1.8 s per query on Windows and 0.7 s on Linux for 66 passages, growing linearly. There is no index; pgvector was not introduced. | OPEN | When a measured use needs it: an embedding cache keyed by (document digest, pin digest), then an index. | Engineering **2026-12-24:** the product stores vectors in pgvector; this row is about the pack engine only. |
| DI-4 | **Scanned-PDF OCR is NOT_VALIDATED.** There is no isolated rasterizer adapter (the Tesseract adapter accepts images only). Tesseract is not installed on the VM (no internet, no passwordless sudo), and Windows OCR isolation fails closed (R19-3). | OPEN | A rasterizer adapter in the isolated worker, then Tesseract installed on a Linux worker. Both need network or sudo approval on the VM. | Owner (VM network/sudo), Engineering **2026-12-24:** on Windows, Tesseract, the page renderer and every document reader run in an AppContainer without a network. Scanned pages are read in the product when the owner installed Tesseract; not validated on the VM. |
| DI-5 | Structured evidence is label-based (`Label: value` with a profile subject). Free-text facts are statement-only and never ground a claim. A document author decides what the document says, so evidence is what the document states, never truth. The only claim provider measured is the deterministic extractive drafter; a model claim provider is NOT_VALIDATED. | OPEN (by design for V1) | A model claim provider through the Worker Router, with statements treated as untrusted data; governed acceptance as in R19-6. | Owner |
| DI-6 | One document is one case: every item of a pack is attributed to the task's `case_id`. Multi-case binders must be split first; there is no automatic boundary detection. | OPEN | A boundary-aware evidence stage (per-section case binding) if needed. | Engineering |
| DI-7 | The benchmark is synthetic (6 documents, 66 passages, 20 queries; judgments by the corpus author). Equal-weight RRF underperformed dense retrieval, and the reranker lowered keyword Success@1. | OPEN | Rerank stays SHADOW and the engines stay optional. Re-measure on a real, owner-approved corpus before considering ACTIVE or a default hybrid. | Owner (data) |
| DI-8 | The contract-only descriptors `PASSAGE_RETRIEVAL_EMBEDDING` and `PASSAGE_RERANK` (GPU, BM25-shaped output) remain beside the real capabilities. | OPEN (LOW) | Retire or redefine them; a maintainer decision. | Maintainer |
| DI-9 | On Windows, deterministic stages cost 20-40× their Linux time (BM25 232 vs 11 ms, fusion 533 vs 13 ms per stage, receipt `duration_ms`), with no model involved. | OPEN (not profiled) | Profile the governed stage path on Windows (artifact store writes, replay verification). | Engineering |
| DI-10 | The model weights are third-party conversions: Qdrant's quantized ONNX of BGE (MIT) and Xenova's ONNX of the MS MARCO cross-encoder (upstream Apache-2.0; the conversion repository's card has no license field). The FastEmbed dependency set (20 packages, all permissive) is not in `requirements.lock`. | OPEN | The owner accepts the conversion provenance. Lock the optional extra if it is ever installed by default. | Owner **2026-12-24:** the product now uses `Snowflake/snowflake-arctic-embed-m-v2.0` (Apache-2.0), downloaded only when the owner asks. |
| DI-11 | The VMware VM's `docker0` bridge has no IPv4 address (DOWN, NO-CARRIER), so no PostgreSQL container is reachable from the VM: the E2E, `integration_pg` and `full_pytest` API tests fail. Separately, the host Wi-Fi subnet equals the VMnet8 subnet, so the VM has no internet. | OPEN (environment) | `sudo systemctl restart docker` on the VM; another upstream network or a VMnet8 subnet change on the host; then rerun `vm_online_chain.sh` (`docs/operations/VMWARE_OFFLINE_VALIDATION.md`). | Owner (host and VM admin) |
| DI-12 | The offline Tesseract image trusts the Debian `Packages` index obtained over HTTPS; the `InRelease` GPG signature was not verified. | OPEN (LOW) | Verify `InRelease` against the Debian archive key in the image build. | Engineering |

### Update 2026-11-14 (convergence, PR #25, stacked on #24)

The rows above stay open: these items are implemented in a branch, not accepted.

- **DI-1 and DI-2:** an opt-in candidate. The subprocess model worker (kill on deadline, RSS watchdog, offline
  environment, private verified copy) is documented in `docs/packs/document_intelligence/MODEL_WORKER_DESIGN.md`.
  The default is still in-process; a kernel memory cap and OS network isolation are pending owner decisions.
- **DI-4:** an isolated PDFium rasterizer feeds the existing Tesseract path. The first live scanned-PDF execution
  succeeded on clean synthetic renders inside a networkless, non-root container. It is not wired into a template,
  and real-scan quality is NOT_VALIDATED (`docs/packs/ocr/SCANNED_PDF_OCR.md`).
- **DI-9:** the cause is found and fixed in a branch (`ccc14e8`). `ObjectStoreArtifacts.get` requested a 256 MiB
  buffer on every read, and the deterministic stages are now about 14× faster on Windows. This touches Core
  (`capability/artifacts.py`) with unchanged semantics, so it needs owner review.

## Release baseline update (2026-11-14)

PRs #20 to #25 landed on `main` through PR #26 (`1fd5608`). Closed since, each with a regression test that failed before the fix: N-1 (PR #27), P2-11 in-process PDF parsing (PR #32), `.env`/control-token write-through (PR #29). The consolidated open register and owner decisions are in `docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md` §6–§7; the dependency and code-scanning register is `docs/security/SECURITY_REGISTER_2026-11-14.md`.

Rules: a residual leaves this table only with a commit that fixes it, a regression test that failed before the fix, and
validation evidence. Merging a PR closes nothing on its own.

## Final convergence sprint (2026-12-23)

Branch `feat/final-convergence-sprint-20261223`, from `main` at `8dd1253`. This section is newer than the rows above.

| ID | Now | Closed by | Evidence and what is left |
|---|---|---|---|
| R19-3, OWNER-WIN-JOB, DI-4 (isolation part), P2-11 (Windows part) | **CLOSED** | `d6ea387` | OCR and PDF workers run in a Job Object at Low integrity; operator decisions bind to the token SID. Windows full suite: 5569 collected, **0 failures**, 143 platform skips (was 163 failures). An elevated PADOS process parses no PDF. Left: the job does not isolate the network, and no live Tesseract run was made on Windows. |
| OP-004 lease renewal | **CLOSED** | `9ae4cff` | `pados.loop.continuity.lease_heartbeat`; `tests/integration/test_loop_continuity_postgres.py`. The other OP-004 limits stay. |
| LOOP-RETRY (new, found here) | **CLOSED** | `9ae4cff` | `retry_transient` never took effect against a real database: the step's own failure was judged negative progress (PAUSE), and a failed step was never selectable again, also after a resume. |
| LOOP-BUDGET (new, found here) | **CLOSED** | `9ae4cff` | `max_execution_seconds` was stored and never enforced. It now counts time inside iterations. |
| CORPUS-RETRY | **CLOSED** | `9ae4cff` | A transient failure stores nothing; the batch stays retryable for 3 attempts, then the document is recorded UNSUPPORTED. |
| CORPUS-DEDUP (new, found here) | **PARTIAL** | `9ae4cff` | One known document no longer hides the rest of its batch. **Open:** `corpus_document_versions` is unique on `content_hash` across projects, so a document held by project A cannot be registered in project B. That needs a corpus migration. **2026-12-24:** closed: a document belongs to several projects through project associations (corpus lineage 20261223_0021). |
| TRAINING-WIN-SID (new) | OPEN | - | Training decisions still fail closed on Windows: the operator registry schema has no SID field. |
| FACTORY (Phase E, new) | **CLOSED** | this branch | `src/pados/dev_factory`; `docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`. Residual: the agent programs themselves run with the user's account. |
| REMOTE-SCANNER (new, found here) | **CLOSED**, NOT_LIVE_VALIDATED | this branch | The configured scanner was ignored. `src/pados/remote/scanner.py`; needs a run with a real ClamAV. |
| RUNTIME-BREAKER (Phase C) | **CLOSED** | this branch | `providers/ollama.py`: circuit breaker per endpoint. No automatic substitute model, by design: another model needs its own admission. |
| LOCAL-AI-SETUP (Phase C/H, new) | **CLOSED** | this branch | No command could create the model catalog or an authorization, and the web summary was a dead option. `pados model`, and the live run `scripts/dogfood/local_summary_e2e.py` with qwen3:8b on Ollama 0.40.22 (12 of 12 steps). Left: measuring is still two scripts, pinned to qwen3:8b. **2026-12-24:** measuring is `pados model measure` now. |
| MODEL-PROMPT (new, found here) | **CLOSED** | this branch | A routed model step got only the step title, never the text of the approved request (`worker/service.py`). |
| DEPS-40-41 | **VERIFIED** | this branch | Tests that use pypdf 7.4.2 and fastembed 0.10.0 pass; the ranges are widened. Merging or closing the two PRs is the owner's step. |
| R19-8 (dependency alerts) | **CLOSED on this branch** | this branch | Every Dependabot alert open on 2026-12-23 has its fixed version in the locks; `docs/security/SECURITY_REGISTER_2026-11-14.md`, update 2026-12-23. The alerts close on GitHub after the merge. |
| BACKUP-PG-MIX (new, found by hosted CI) | **CLOSED** | this branch | `pg_restore` 17 or newer always sends `SET transaction_timeout`, which a server before 17 refuses, so a good backup set could not be restored. `install/backup.py` `_load`; the round-trip test runs on server 16 (hosted Linux and WSL) and 18 (Windows). |
| C17 health | **CLOSED** | this branch | `operations/optional_health.py`. C07 and C12 were INCOMPLETE then; see the next section. |

## Operational management (branch `inc2/ops`, 2026-12-23)

| ID | Now | Evidence and what is left |
|---|---|---|
| C07 health | **CLOSED** | `GET /remote/v1/health`, behind the login, because the listener can be reached from other computers. `tests/remote/test_remote_health.py`. The gate reports 17 of 17 complete; the gate itself was not changed. |
| C12 health | **CLOSED** | The learning stores are files, not a process, so the core API reports them: `operations/learning_health.py`, checks in `/health/ready`. `NOT_CONFIGURED` until the owner sets `PADOS_LEARNING_CONFIG`. |
| OP-008 collector | **PARTIAL** | Rules, exposition, scrape and every dashboard query were checked with Prometheus 3.17.0 (`scripts/release/observability_check.py`). **Open:** the dashboard was not opened in a real Grafana; no permanent collector. |
| METRIC-ROUNDING (new, found here) | **CLOSED** | Counters above a million were printed with six digits, so `rate()` could read zero. |
| BACKUP-ENCRYPTION | **CLOSED** | `docs/operations/BACKUP_FORMAT.md`. Restored Windows to WSL Ubuntu and back, in new clusters. **Left:** both on one physical computer; one temporary readable SQL script at restore for a server before 17; no independent cryptographic review. |
| LOG-BOUND | **CLOSED** | Every PADOS log has a size and a count limit. Files of earlier versions are only previewed. |
| IDENTITY-AUDIT | **CLOSED** | Migration `20261223_0023`, `identity/audit.py`. A superuser of the database can still change the table: the trigger protects against PADOS and mistakes, not against the owner of the server. |
| STORAGE-CLEANUP | **CLOSED** | `operations/storage_cleanup.py`: logs, cache, restore leftovers. Artifacts stay out on purpose: records refer to them by hash. |
| LAUNCHER-TEST-ENV | **CLOSED** | The Pester tests cleared no `PADOS_*` variables. 56 of 56 pass with such variables exported. |

## State on 2026-12-25

Compared with the code of the line that is not merged into `main` yet. Tests are named without their number of cases.

### Closed since the sections above

| ID | Closed by | Evidence and what is left |
|---|---|---|
| R19-3 | `d6ea387` | Closed in "Final convergence sprint"; the row under "Residuals carried from PR #19" still says OPEN and is history. |
| DI-1, for the product | `1d80eb9`, `9349a69` | The model of search by meaning runs in a process of its own with kernel limits and an end after 60 seconds. `tests/packs/knowledge/test_search_model_worker.py`. **Left:** MODEL-WORKER-WIN below; the engines of the unreached pack still default to in-process. |
| DI-4, P2-11, software part | `69c1ca4`, `4ff1f6a` | Every document reader, PDFium and Tesseract run in an AppContainer without a network on Windows; PDFium is part of the installed program. `tests/unit/test_contained_documents.py`. **Left:** real scans. |
| CONTAINER-SCREEN | `e8d2cc1`, `c98181c` | A contained program sees no screen, window or clipboard of the person. `tests/unit/test_contained_screen.py`. **Left:** WINDOW-STATION below. |
| CONTAINER-DISK | `e8d2cc1`, `6488bef`, `eba1652` | A contained run ends above 256 MB or 2000 files, hidden streams included; a full disk is said as such. `tests/unit/test_contained_documents.py`. |
| CONTAINER-COPY | `1e6c845` | A program copy with a file that does not belong there is made again. `tests/unit/test_contained_documents.py`. |
| SCAN-TIME | `3e7c0d2` | All pages of one scan have a limit of time, and a running import can be cancelled. `tests/project_knowledge/test_extraction.py`. |
| OCR-LANGUAGE | `8085327` | An import refuses when the data of a language is missing, in place of reading Chinese as Latin letters. |
| SEARCH-SKIP | `14c669d`, `eafb23d` | A text that was slow on a busy computer is not skipped for ever, and memories that the model refuses do not block older ones. `tests/packs/knowledge/test_search_model_worker.py`, `tests/integration/test_work_memories_postgres.py`. |
| ORPHAN-LINUX | `97647fe` | Checks, document readers and Tesseract end with a killed PADOS on Linux. `tests/unit/test_end_with_parent.py`. **Left:** MACOS-ORPHAN below. |
| F-04, transport to devices | `99f1514` | TLS with the certificate that the join code names; separate keys for sign-in and proof. `tests/compute_node/test_node_enrolment.py`, `tests/security/test_node_key_separation.py`. **Left:** SH-N10 below. |
| ACCEPT-LOCAL | `3e820b8` | Results are accepted in the Control Center with a security key. `tests/acceptance_keys`. **Left:** no real key was tried. |
| LINUX-READER | `9b5fbbc` | Every document reader, PDFium and Tesseract on Linux run without a network, without access to files of the user and without another program (Landlock and seccomp). `tests/security/test_linux_boundary.py`; 30 of its first 39 tests failed before. A review then found signals through `fcntl` on kernels before 6.12, watching of the disk, reading of attributes and closed fonts; 24 tests failed before that was mended. Run on Ubuntu 24.04 in WSL and in a container, there with a real Tesseract. **Left:** LINUX-READER-REST below. |
| MCP-ORPHAN | `3541af1` | A killed PADOS takes the MCP worker, the server and what it started with it. On Windows this was so already; on Linux three processes stayed before. `tests/mcp_gateway/test_mcp_gateway_containment.py`. |
| BACKUP-DOCKER | `9ffdbc8` | `scripts/backup.ps1` refuses `docker` mode. `tests/unit/test_runtime_scripts.py`. `pados backup --encrypt`, its check and a restore were tried by hand with a PostgreSQL 16 in a container and `pg_dump` 18 on Windows. |
| GPU-TRUTH | merge `0ba02fcb` | Exclusive mode says where the model runs, from the server itself, and refuses a model that needs the card and does not get it. A measurement books only the memory of the model. `tests/exclusive_inference/test_session_placement.py`, `tests/local_intelligence/test_memory_phase.py`. **Left:** GPU-MEMORY-RANGE below. A model file can print lines that look like those of the server. After the server's own line for the end of the load such a line makes the place unknown; a llama.cpp build without that line is still read to the end. |

### Open: safety

| ID | What is open | Weight | What would close it |
|---|---|---|---|
| SH-N10 | The description that a device sends of itself has no MAC of its own. A registration written by hand without a certificate accepts every certificate that the system trusts (`NOT_PINNED`). The model server behind a device may be plain http in its own network. | LOW | A MAC over the answer; refusing registrations without a pin |
| MODEL-WORKER-WIN (OWNER-NET) | On Windows the model of search by meaning runs without a container: taken over by a text, it could read what the user can read and open connections. | MEDIUM | An AppContainer with copies of engine and model, about 0.4 GB; the owner decides |
| LINUX-READER-REST | A reader on Linux can still ask whether a file with a known name exists, its size, times, owner and rights; Tesseract also where a link points to. A kernel without Landlock or seccomp reads no documents at all. Not tried: arm64, a real kernel older than 6.18 (older versions of Landlock were only set by the tests), other distributions than Ubuntu, Nix. A Tesseract of Homebrew is not expected to start. | LOW | A mount namespace, where the system allows one without root; runs on those systems |
| LINUX-ALLOW-LIST | An option, decided against for now. The readers on Linux refuse the system calls of a list and allow the others. The other way round would be tighter: allow only what they use. In the tests they used 31: `access arch_prctl brk clock_gettime close execve exit_group fcntl fstat futex getdents64 getrandom gettid ioctl lseek mmap mprotect mremap munmap newfstatat openat pread64 prlimit64 read rseq rt_sigaction sched_getaffinity set_robust_list set_tid_address stat write`. Against it: a C library that nobody tried would make imports fail, and today's list already covers every call up to Linux 7.4 (`tests/security/test_linux_calls.py`), while a newer call does not exist for a reader. | LOW | Spare calls for other paths of the same libraries (`madvise`, `rt_sigprocmask`, `tgkill`, `readv`, `writev`, `statx`); runs on Debian, Fedora and arm64 |
| CONTAINER-HKCU | Readers and factory checks on Windows can read `HKEY_CURRENT_USER`, also `HKEY_CURRENT_USER\Environment`, where some people keep access keys. They have no network. | LOW | Nothing found that works without administrator rights. Keep no secret in the environment variables of the account |
| WINDOW-STATION | The background window station is shared with other background programs of the sign-in. | LOW | Windows gives no second one without administrator rights |
| UNCONTAINED-TOOLS | MCP servers and an OCR engine that an operator binds in code run with limits, not in a container. | MEDIUM | They need files or a network of their own; the owner decides per program |
| DEVICE-LEVEL | `device_call` (`src/pados/worker/device_jobs.py`) reads the level of the project and its documents once, without waiting for a change that is being written. The permission is read again before a sending, so what stays is a level raised in that instant. | LOW | A lock shared with the change of the level |
| R19-1, R19-2 | As described above: a withdrawal in the instant before the commit of the Product Loop, and the content of files sent to a cloud agent. | MEDIUM | An owner decision each |
| STOP-ORDER | While the runtime in use is of a version before 2026-12-25, a stop that is refused because of work on the data has already ended PADOS; the work itself goes on. Also, a refused stop ends the wait of a start page that no browser has read yet (`state/desktop.stop`). | LOW | The first is over after the update. The second needs a wait for the page after the stop, or the setup would meet its program |
| RUNTIME-COPIES | After a repair the damaged copy of the program stays in `PADOS_HOME/runtime` with `.replaced-` in its name. It is as large as the program. `pados doctor` and the guide name it; PADOS does not delete it by itself, only `pados uninstall --apply` does, together with the program. | LOW | A decision of the owner that PADOS may delete it after the next good start |
| SETUP-BUILD-PATH | `vector.dll` in the setup contains the path of the folder in which it was compiled, and with it the account name of whoever built the setup. Builds of the same commit are also not equal byte for byte: that path, the order of sets in some `.pyc` files, and the sums of the start programs of pip in `RECORD` files. | LOW | A neutral build folder, before anybody else builds a release |
| SETUP-TEXTS | Two messages of the setup can name the wrong reason. It speaks of a full disk also when the way back was refused, for a junction, for a file that is damaged after the exchange and for a held file that is not of the setup. Missing rights are called "another program uses it". Also, the comment at `RefuseHalf` in `pados.nsi` is not exact when `setup.pending` cannot be opened. | LOW | A text for each reason |
| RUNTIME-SAME-VERSION | When the folder that `current.json` names is missing, the CLI can put in a package of the same version from another build, without a backup or a migration. Only builds of developers share a version. | LOW | Compare the digest there, too |
| EVIDENCE-PATHS | The message of a failed step in the evidence of the acceptance can contain a path of the user with doubled backslashes, which the replacement by `<work>` misses. | LOW | Replace that form, too. Until then, look for account names before the evidence of a failed run is published |
| PORTABLE-FOREIGN-DATA | A person who confirms a `PADOS-Data` folder of somebody else, or restores a backup set of somebody else, can lose the account: a prepared database can run code. PADOS asks at each new place, with No as the default; this answer is the only boundary. After a yes it keeps only a short list of the folder and writes the configuration of the database itself, but it does not check the database: a look in single-user mode before the first start was built and removed (2026-12-26), because a planted operator ran code during the look itself. A restored backup set is not looked into either. A file in the folder that has a second name outside it (a hard link, as pnpm makes on the same disk) has one list of rights for both names: when PADOS closes the folder, rights that other accounts had on that file are gone at the other name, too; its owner and content stay. Who once had a copy of the folder knows its mark and can bring it back to the same path without a question. | MEDIUM | Nothing that keeps the database as it is; an import of plain records into a new database would |
| PORTABLE-SMALL | Taking over a `PADOS-Data` folder: a database or backup in which every file is marked read-only is taken over, and PostgreSQL may then not start (no real database was tried); a file of the administrators with rights of its own can be refused as that of another account; the read-only mark of a file that PADOS writes is also gone at a second name of the file outside the folder; names with letters such as a dotless i count as the usual ones and stay, but no program opens them. | LOW | A take-over of a read-only copy with a real database; the flag `re.ASCII` for the fixed names in `carried_data.py` |
| LOG-FOLDER-SHARED | When `PADOS_LOG_DIR` names a folder that also holds other files, the storage report and page count them as logs of PADOS. The cleanup removes only files of PADOS. | LOW | Count only the segments that the cleanup knows |
| SETUP-UNSIGNED | The Windows setup program is not signed, so Windows warns and nobody can check who made it except by the SHA-256. | MEDIUM | A certificate of the owner |

### Open: behaviour

| ID | What is open | What would close it |
|---|---|---|
| PDF-MIXED-SCAN | An option, not built. In a PDF where some pages have a text layer and others are scans, the scanned pages are named as pages without text, but OCR does not read them. OCR runs only when no page has a text layer. | OCR for just the pages without text (the reader already takes a list of pages), with the mark for recognized text on those pages only. A rule for a computer without OCR: the import must go on as today and say that these pages were not read. The limits of 200 pages and 30 minutes must count these pages only and must not lose the pages that have text. Pages that are really empty then cost time too. A way to read documents again that were imported before, without moving their quotations. Tests with a real Tesseract on Windows and Linux |
| GPU-MEMORY-RANGE | The memory of a model on Windows is derived: the card with the model minus the card without it. The runtime reports a smaller number, because it leaves out the driver and parts of an image model; both are kept. Measurements of benchmark 1.0.0 and 1.1.0 hold the use of the whole card and are only marked, not withdrawn. Not tried: Linux, AMD and Intel cards, several cards. | LOW | Measure marked models again; try the other cards |
| MACOS-ORPHAN | On macOS workers do not end with a killed PADOS (`end_with_parent` does nothing there). | A Mac to build and test it on |
| MAKER-CANCEL | The maker of the Product Loop has no cancel callback: a running one ends by itself or by its limit of time. | Decide about the Product Loop first (C-11) |
| JOIN-CODE | An unused join code ends after one hour. A used one ends only by `pados node rotate`. | An owner decision, if that is not enough |
| ADMIN-IMPORT | PADOS started as administrator imports no documents. This is on purpose. | Nothing; start it as a normal user |
| TRAINING-WIN-SID | Training decisions fail closed on Windows. The training modules are reached by nothing. | Decide about the training modules first (C-54) |
| OP-004 | The limits of deadlines in its row above still stand. | As there |
| OP-008 | No permanent collector, and the dashboard was never opened in a real Grafana. | The owner runs them |
| PDF-OUTPUT | No PDF as output (C-38). | Work, see `ROADMAP.md` |
| DI-2, DI-3, DI-5 to DI-8, DI-10, DI-12 | They concern the optional pack pipeline, which the product does not use, and its tools. | Decide about those modules first ([UNREACHED_MODULES.md](../architecture/UNREACHED_MODULES.md)) |

### Not validated live

Real scans in any language, and Chinese OCR beyond one synthetic page; two physical computers; a phone; security keys and Windows Hello;
Entra ID and Google; an enterprise gateway; ClamAV; a real GitHub repository; REA, OpenMAIC, AI Scientist, exo and an image server;
macOS. How to do each:
[EXTERNAL_ACCEPTANCE_RUNBOOK.md](../operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md), [DEVICE_ACCEPTANCE_RUNBOOK.md](../operations/DEVICE_ACCEPTANCE_RUNBOOK.md).

### Known limits after the code reviews of 2026-12-26 and 2026-12-27

Two rounds of review over the whole increment, and a last look at their repairs, found faults that are repaired. These points are true and
stay. Each needs something unusual at the same time; the first four can cost or show data and say what helps.

| Where | Limit | What helps |
|---|---|---|
| Moving a backup | A file that another program puts under the same name in the instant between the last look and the deletion is lost. | Let no other program write to a backup while it is moved |
| Moving a backup | A network share is refused: Windows cannot confirm there that the copy survives a power failure. | Copy it yourself, then `pados backup --verify PLACE` |
| FAT and exFAT disks | They know no rights, so everybody who has the disk can read a backup that is not encrypted. | `pados backup --encrypt` |
| Leftovers of earlier versions | Restore folders, uploads and copies without the mark of PADOS stay, because nothing proves whose they are. A restore folder in the folder for temporary files can hold a readable copy of a database. | `pados doctor` names what it finds; look and delete by hand |
| Database setup of 6f418f1 that was killed | Its server is not stopped any more. | Restart the computer; `pados doctor` names the folder |
| First setup of 6f418f1 that was killed | In one instant it can leave a cut `uninstall.exe`, and the new setup refuses that folder as foreign. Known from the code, not reproduced. | Choose another folder, or delete that one file; the message names it |
| Folder chosen for the setup | A file `setup.lock` in it is deleted and a file `install.txt.new` can be overwritten, also when they are not from PADOS. Known from the code, not tested. | Choose an empty or a new folder |
| Program copy with a linked `python` folder | It is accepted, as before, also when more start-up files lie behind the link. | Do not move that folder yourself |
| Uploads | A crash right after an import ends can leave the copy of its file. | |
| Cloud connections made before the check of public addresses | They work without that check. | Add them again; the card says so |
| Gateway | A request that has left cannot be taken back by a cancel. One compressed block of an answer is unpacked before its size is checked. | |
| Lowered number of calls | It stops a waiting question, but not a waiting picture. | Cancel the picture |
| Spending of a damaged month | Counted again it can hold one answer twice: too high, never too low. | |
| MCP servers | A program that is replaced between the check and its start can still start, without arguments. | Keep MCP programs in a folder that only you can change |
| Development factory | The first search looks for keys in every file (4.5 seconds for 26 MB). A path with a quote or a backslash is not recognized in a saved change. A `.git` file with a second name is not read, so the main checkout is not left out then. | |
| Second computer | A job that was accepted and then cancelled is remembered through the last 500 jobs. | |
| Folder that PADOS holds open | On Windows an empty one can still be turned into a junction by a program of the same account. What is opened through it is refused. | |
| Copies of engines for the workers | Links inside an engine folder are left out. A folder that is itself moved with a link works. | |
| Withdrawing an approval by the API | Key `a` with reason `b`, and key `a: b` without a reason, count as the same request. Repairing it needs a change of the sealed core. | |
