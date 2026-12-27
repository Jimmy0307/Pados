# Security register: dependency and code-scanning alerts (2026-11-14)

This register covers the GitHub code-scanning (CodeQL) and Dependabot alerts that were open on `main` at merge
commit `1fd5608`. Both alert lists were fetched live on 2026-11-14. Each alert was triaged against the code and its
data flow. Fixes are proposed only as small, separate draft PRs; nothing has been merged and no alert has been
dismissed.

## Classifications

- **EXPLOITABLE**: there is a concrete attack path, which may be conditional.
- **FALSE_POSITIVE**: the flagged code is not reachable with attacker input, either because the value is validated
  or contained before use, or because the dependency's vulnerable path is never exercised or never shipped.
- **ACCEPTED_RESIDUAL**: the issue is real but local-only or dev-only. It is accepted under the conditions stated.

Severity is the tool's severity. Out of scope here: pypdf and the PDF parser (finding P2-11, owned by another work
item), and N-1 (`src/pados/control/service.py`, `src/pados/operations/service.py`).

## Register

| id | source | package / rule | location | severity | classification | reachability rationale | action | owner | acceptance criteria to close |
|---|---|---|---|---|---|---|---|---|---|
| CQ-8 | CodeQL #8 | py/clear-text-storage-sensitive-data | `src/pados/cli/main.py:824` | high | ACCEPTED_RESIDUAL (by design), plus a real adjacent gap that is fixed | `pados init` writes the operator's own `PADOS_DB_PASSWORD` env value (or the placeholder `CHANGE_ME`) into the local `.env`. That file is the documented LOCAL_SINGLE_USER settings source, read by pydantic-settings. The real gap: the file was written with the default mode and narrowed by `chmod` afterwards, and `--force` wrote through an existing file or hard link. | [#29](https://github.com/Jimmy0307/Pados/pull/29) creates `.env` owner-only through mkstemp plus an atomic replace, with regression tests. Storing the password in `.env` stays accepted while the only supported profile is single-user and loopback. | repo owner | #29 merged, with its POSIX tests green in Linux CI. The owner dismisses alert #8 as "won't fix" with this rationale. Re-open if a multi-user or production profile, or a secret-store integration, is introduced. |
| CQ-7 | CodeQL #7 | py/clear-text-logging-sensitive-data | `src/pados/machines/bootstrap.py:158` | high | FALSE_POSITIVE | The logged `code` comes from `_install_with_password`, which returns only string literals or a `MachineError.code`. `MachineError` replaces any code that does not match `^[A-Z][A-Z0-9_]{0,95}$` with `MACHINE_ERROR`. `machine_id` is derived from the host public key. The password is never formatted into anything. CodeQL taints the return value because the function receives the password. `tests/machines/test_bootstrap.py::test_password_never_appears_in_files_logs_or_exceptions` passes. | No code change. | repo owner | The owner dismisses the alert as a false positive with this rationale. |
| CQ-4 | CodeQL #4 | py/path-injection | `src/pados/product_loop/service.py:696` | high | FALSE_POSITIVE | `Path(request.workspace_root).resolve()` builds the contract scope only after two checks. The route's `_authorize_workspace_root` and the service's `assert_workspace_root_approved` both call `resolve_approved_workspace_root`, which requires canonical equality with the server-configured root; `build_product_loop_service` always sets that root. `resolve()` only reads metadata. Both Makers check `root == approved_root` again before any write. The route also requires `local_guard` and the control token. Covered by `tests/security/test_p6_21m_product_auth.py` (G, G2, G3 and G4 tests, which pass). | No code change. | repo owner | The owner dismisses the alert as a false positive. Re-triage if a code path builds `ProductLoopService` without `approved_workspace_root`. |
| CQ-3 | CodeQL #3 | py/path-injection | `src/pados/product_loop/service.py:222` | high | FALSE_POSITIVE | Same flow as CQ-4. Here the value is only resolved and compared with the registered project root (no read, no write), after the approved-root gate has passed. | No code change. | repo owner | Same as CQ-4. |
| CQ-2 | CodeQL #2 | py/path-injection | `src/pados/product_loop/authorization.py:136` | high | FALSE_POSITIVE | This line is the sanitizer. It rejects empty input, input containing NUL, and relative or drive-relative input. It canonicalizes the value and requires equality with the approved root; the result is used only for that comparison, and any failure returns the generic code `INVALID_WORKSPACE_SCOPE`. | No code change. | repo owner | The owner dismisses the alert as a false positive. |
| CQ-1 | CodeQL #1 | js/polynomial-redos | `packages/cli/lib/home.js:34` | high | FALSE_POSITIVE | `/\\+$/` only ever runs on output of `path.win32.normalize`, which collapses runs of separators. Measured: `PADOS_HOME` inputs with 30,000 backslashes or slashes normalize to at most one consecutive backslash and resolve in under 2 ms. The same regex on a raw, unnormalized 30,000-character run takes about 350 ms, but that input cannot reach it. The input is also the operator's own environment variable. `node --test "packages/cli/test/*.test.js"`: 67 passed, 0 failed. | No code change. | repo owner | The owner dismisses the alert as a false positive. |
| DB-21 | Dependabot #21 | certifi 2026.6.17 (pip), GHSA-6q48-6c7w-9gw2 | `scripts/stage_b/requirements-validation.txt`; the same pin is in `requirements.lock` and both runtime wheel locks | critical | EXPLOITABLE (conditional) | Runtime dependency, shipped in both runtime packages. httpx's default TLS context loads `certifi.where()`, and it is used by the compute-node registry (https allowed), provider discovery, the Ollama probe and the benchmark clients. Exploiting this requires an on-path attacker holding a revoked eMudhra intermediate key chaining to `emSign ECC Root CA - G3`. URL ingest uses the OS trust store instead. | [#30](https://github.com/Jimmy0307/Pados/pull/30) moves certifi to 2026.10.23; the affected root is absent from its bundle. | repo owner | #30 merged with green CI and dependency review. Alert #21 auto-closes. The next runtime package build uses the new wheel hash. |
| DB-1 | Dependabot #1 | Mako 1.3.12 (pip), GHSA-5639-2j2p-m4mx | as DB-21 | medium | FALSE_POSITIVE (not reachable), fixed anyway | Mako is a runtime dependency of alembic only. PADOS never builds a `TemplateLookup`. alembic renders `migrations/script.py.mako` through `Template(filename=...)`, and only when a developer runs `alembic revision`. The advisory concerns Windows drive-letter URIs in `TemplateLookup`. | [#30](https://github.com/Jimmy0307/Pados/pull/30) moves Mako to 1.4.3, a minor bump with the same dependencies; alembic revision rendering was smoke-tested. | repo owner | #30 merged. Alert #1 auto-closes. |
| DB-8, DB-7, DB-9 | Dependabot #8, #7, #9 | vite 7.3.6 (npm); launch-editor GHSA-587h-7wmj-h5pm, GHSA-698v-4r3x-3vcv, GHSA-r825-w8mm-5pxw | `web/package-lock.json` | high, medium, medium | EXPLOITABLE (developer workstation only) | Dev-only; vite is not shipped. The `web/dist` output is byte-identical between vite 7.3.6 and 7.3.7. The vulnerable editor-launch path exists only while `npm run dev` serves on 127.0.0.1:5173 on a Windows workstation. | [#28](https://github.com/Jimmy0307/Pados/pull/28) moves vite to 7.3.7 (patch, same major). | repo owner | #28 merged. Alerts #7, #8 and #9 auto-close. |
| DB-13, DB-14 | Dependabot #13, #14 | vite 7.3.6 (npm); GHSA-rq7h-c2jc-7f22, GHSA-9jrq-w75r-8gcw | `web/package-lock.json` | medium, low | EXPLOITABLE (developer workstation only) | The same dev-server-only exposure as above. GHSA-rq7h applies to non-Windows hosts. | [#28](https://github.com/Jimmy0307/Pados/pull/28). | repo owner | #28 merged. Alerts #13 and #14 auto-close. |
| DB-6 | Dependabot #6 | source-map-js 1.2.1 (npm, through postcss), GHSA-68fv-2mgg-jv7q | `web/package-lock.json` | high | FALSE_POSITIVE (not reachable), fixed anyway | Build-time only. `vite build` processes first-party sources and never untrusted source maps, and the package is not shipped. | [#28](https://github.com/Jimmy0307/Pados/pull/28) moves it to 1.2.2. | repo owner | #28 merged. Alert #6 auto-closes. |
| DB-4, DB-5 | Dependabot #4, #5 | tinypool 1.1.1 (npm, through vitest), GHSA-85c8-ppgw-ccpr and GHSA-5gmw-xhrv-c9v3 | `web/package-lock.json` | critical | ACCEPTED_RESIDUAL | Dev and test only, never shipped: `npm audit --omit=dev` reports 0. Exploitation needs attacker-controlled pool options (a prototype-pollution gadget). `vitest run` takes options only from repository-authored config. The fix exists only in tinypool 2.1.2, which vitest 3 cannot use; vitest 4 drops tinypool. | Accepted until the vitest 3 to 4 major upgrade, which is an owner decision. Not in the patch PR. | repo owner | Either vitest 4.1.12 or later lands in its own PR with typecheck, test, lint and build green (the alerts then close), or the owner dismisses them as "tolerable risk" with this rationale. |
| DB-2, DB-3, DB-12 | Dependabot #2, #3, #12 | @vitest/mocker and vitest 3.2.7 (npm), GHSA-82fw-gwwq-j7x9 and GHSA-qxg6-89mg-rqv8 | `web/package-lock.json` | medium | ACCEPTED_RESIDUAL | Dev and test only, never shipped. The vulnerable handler is the unauthenticated mock registration on the vite dev-server WebSocket (`interceptorPlugin`), which only browser mode starts. `web/vitest.config.ts` uses `environment: "node"` and no browser mode. Fixed only in 4.1.11 and 4.1.12, a major upgrade. | Same as DB-4 and DB-5. | repo owner | Same as DB-4 and DB-5. |
| DB-10, DB-15 to DB-20, DB-22 to DB-28 | Dependabot (14 alerts) | pypdf 6.20.1 | `scripts/stage_b/requirements-validation.txt`, `requirements.lock` | low to high | out of scope here | Owned by finding P2-11 (PDF parser hardening). | Tracked in P2-11; Dependabot PR #23 is a major-range bump and is not merged. | P2-11 owner | P2-11 closes. |
| NPM-CLI | npm audit | `packages/cli` | `packages/cli/package.json` | none | n/a | No third-party npm dependencies; the only optional dependencies are PADOS's own runtime packages. `npm audit` on a lock-only resolution reports 0. | None. | repo owner | Re-run whenever a dependency is added. |
| GAP-1 | process | Dependabot coverage of `requirements.lock` | `requirements.lock` | n/a | ACCEPTED_RESIDUAL | Dependabot did not raise these alerts on `requirements.lock`, the runtime pin source, because that filename is not a recognised pip manifest. The vulnerable runtime pins were visible only through the `scripts/stage_b/requirements-validation.txt` mirror. | None in this change set. | repo owner | The owner decides whether to keep the mirror in sync as the detection surface, or to add a recognised manifest. |

## Open Dependabot PRs (not merged, referenced only)

State of 2026-11-14. For the present state read the updates of 2026-12-23 and 2026-12-24 at the end.

| PR | Change | Relation to this register |
|---|---|---|
| #15 | vite 7.3.6 to 8.3.4 | Major. It would also fix DB-7, DB-8, DB-9, DB-13 and DB-14; #28 fixes them within 7.x. |
| #23 | pypdf range `<7` to `<8` | Out of scope here (P2-11). |
| #3 to #7, #9 to #14 | GitHub Actions, react, jsdom, typescript 7, @vitejs/plugin-react 6, mypy and structlog ranges | Not security fixes for the alerts above. No vitest 4 Dependabot PR is open. |

## Status after merges (2026-11-14, later)

- Merged: #27 (N-1), #28 (vite, source-map-js), #29 (`.env` and control token), #30 (certifi, Mako), #32 (pypdf 6.21.4 and the isolated PDF worker, closing P2-11). The 14 pypdf alerts are fixed on `main` (the manifest pins 6.21.4) but stay open until Dependabot's next dependency-graph scan of `scripts/stage_b`.
- Still open by decision: DB-2/3/4/5/12 (vitest 4 major), CodeQL dismissals, GAP-1.

## Additions 2026-11-16: identity, providers, enterprise gateway, launcher (draft PRs #35 to #38 and the docs PR)

These are design-level controls and residuals of the draft stack. They are not CodeQL or Dependabot alerts, and nothing
here is merged. Sources: `docs/identity/THREAT_MODEL.md`, `docs/identity/SECURITY_TESTS.md`,
`docs/local-compute/ENTERPRISE_GATEWAY_ADAPTER.md`, the PR bodies, and
`docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md`.

| id | area | control in place | evidence | residual | classification | acceptance criteria to close |
|---|---|---|---|---|---|---|
| ID-1 | Device pairing and sessions (#35) | Pairing codes are minted only with the control token (about 50 bits, 5 minutes, single use). The cookie is HttpOnly and SameSite=Strict (`__Host-` Secure on HTTPS). Every write needs an Origin allowlist entry, HMAC CSRF and Fetch-Metadata. Fixation defence, absolute and idle expiry, logout and revoke; token rotation ends every session. The raw token never reaches the browser. | Identity E2E: Windows 11 26 PASS, VMware Linux 23 PASS; `tests/identity` | Local malware running as the operator can read the token file or the browser's cookie store. Over loopback HTTP, cookies are neither Secure nor port-isolated: writes and foreign-Origin reads are refused, but a no-cors read leaks timing. | ACCEPTED_RESIDUAL (single-user local profile) | A multi-user or networked profile ships HTTPS and the phase-3 OS channel; until then, re-review on any non-loopback use |
| ID-2 | Session least privilege (#35 A2) | Allowlist of 122 read and 98 write route templates (2026-12-24 at `a863a02`; `identity/scopes.py`), matched inside `control_auth`; everything else gives `SESSION_SCOPE_DENIED`. The token keeps full authority. Provider `PUT` is token-only. | `test_session_scopes.py` (61 cases); scope tests at `1af18ba` | SYNTHETIC only: no live E2E has run with the allowlist yet. The owner has not confirmed that the allowlist matches the intended Control Center. | OPEN (validation owed) | FINAL VALIDATION live runs pass at the integrated head, and the owner signs off the allowlist table (identity design §3.8) |
| ID-3 | Identity store protection (#35 A3) | Windows: a protected DACL (token SID + SYSTEM) from creation; every load fails closed with `IDENTITY_STORE_INSECURE`. POSIX: 0700/0600. | `test_store_protection.py` with real ACLs on Windows 11 | Administrators and SYSTEM can read the store. The parent directory is not checked. | ACCEPTED_RESIDUAL | Re-review if the store moves out of the per-user profile |
| ID-4 | OIDC sign-in and SSO UI (#35 phase 2, A4) | Authorization Code + PKCE S256, state and nonce; RS256 with pinned `alg`; identity is (issuer, subject); unbound means nothing; only `contributor` grants work-request creation. | Fake-issuer integration tests; `tests/identity/oidc` 155 passed; Vitest 27 | **NOT_LIVE_VALIDATED** against Microsoft Entra ID and Google. No HTTP proxy support. `approver` grants nothing yet. | NOT_LIVE_VALIDATED | A live sign-in with a real tenant, recorded per `docs/identity/OIDC_SETUP.md`, before any use beyond a test tenant |
| ID-5 | Windows Hello and Windows SID binding | None. (2026-12-24: Windows Hello can be used as a security key that accepts results; see the update at the end.) | n/a | **NOT_IMPLEMENTED** (identity design §5). A SID must come from an OS-attested named-pipe client token, never from a username, a header or browser JS. | NOT_IMPLEMENTED | Phase 3 design and implementation |
| ID-6 | Session store concurrency | A JSON store with atomic replace; `pados serve` runs one worker | `tests/identity` | Safe for one server process only | ACCEPTED_RESIDUAL | A database-backed store before any multi-process deployment |
| PROV-1 | Provider setup (#38) | `PADOS_PROVIDERS_SETUP` is written owner-only and atomically. It holds env-var names only; a credential-looking value is refused (`PROVIDER_SETTINGS_CONTAIN_KEY_VALUE`). It can only narrow (`PROVIDER_DISABLED`, `PROVIDER_PROJECT_NOT_IN_SCOPE`). Endpoint and contract edits are token-only. | Provider and scope tests at `1af18ba` (130 passed); simulated E2E | Diagnostics write content-free attempt receipts next to the setup file. A paired session can enable a provider within what the owner configured. | ACCEPTED_RESIDUAL | Re-review if sessions gain any write beyond enable and disable |
| PROV-2 | Reachable versus authorized (#38) | Governed use needs a measured profile with the same digest, a live binding (runtime version and device) and an explicit compute-node registration. Output is never accepted by itself (`semantic_authority` NONE). | M4.1 REAL_TASK_DOGFOOD=PASS (`qwen3:8b`, Ollama 0.40.16); Providers page tests | A temporary explicit registration was used for the live run and then removed. A runtime upgrade invalidates the measurement (`RUNTIME_VERSION_NOT_MEASURED`), which fails closed. | ACCEPTED_RESIDUAL | n/a (by design) |
| GW-1 | Gateway transport and credentials (#38) | https only (http on loopback only); a private CA bundle by path; TLS verification never disabled; the key by `secretref://env/NAME`, resolved per call and never stored, logged or returned; the contract is refused if it contains a credential-looking value. | `test_gateway_contract.py`, `test_gateway_adapter.py` (simulated gateway over HTTP and HTTPS) | **ENTERPRISE_LIVE_NOT_VALIDATED.** System proxy variables are ignored. No streaming. The private contract file must stay outside every repository, readable only by the owner. | NOT_LIVE_VALIDATED | Owner runs `docs/local-compute/ENTERPRISE_GATEWAY_LIVE_ACCEPTANCE.md` steps 0–6 and 8 and records `ENTERPRISE_LIVE_REACHABLE_VALIDATED` |
| GW-2 | Gateway data policy (#38) | The effective classification ceiling is the stricter of the contract and the setup; the default is PUBLIC and RESTRICTED is always refused. Execution is off by default. A missing classification or one above the ceiling is refused before any traffic. | Simulated E2E step `classification_refusal_confidential_project` | The protection depends on each job declaring its classification correctly. The live acceptance must send only the fixed probe sentence. | ACCEPTED_RESIDUAL | Any governed use of a gateway model needs a separate owner decision and a measurement design (none exists) |
| GW-3 | Gateway retries and unknown outcomes (#38) | Chat is re-sent only when the contract declares an honoured idempotency key; otherwise an unknown outcome is `GATEWAY_WRITE_OUTCOME_UNKNOWN` and never re-sent. Circuit breaker; a content-free receipt per attempt. | Simulated E2E steps `timeout_unknown_outcome_not_resent`, `dropped_connection_no_duplicate_side_effect`, `honoured_idempotency_retry_without_duplicate` | Relies on the gateway owner's written declaration for `honoured: true`. Circuit state is per process and lost on restart. | ACCEPTED_RESIDUAL | n/a (by design) |
| DOC-1 | Project documents route (#36) | `.md` only, at most 256 KiB, inside the project root; atomic, audited, SHA-256 precondition | `tests/control`; product flow E2E | If the database commit fails after the file is written, the file exists without its audit event | CLOSED | Done: a write-ahead journal makes the write recoverable (`control/project_documents.py`, `product_routes.reconcile_journal`; `tests/control/test_product_document_journal.py`) |
| LAUNCH-1 | Windows launcher (docs PR) | Reads only five allowlisted, non-secret `.env` keys and never prints a value from `.env` beyond them; never writes `.env` or a database; never runs `pados init`. `-Stop` kills only PIDs recorded in its own PID file whose start time still matches. Children bind loopback only (`pados serve` enforces it; Vite gets `--host 127.0.0.1 --strictPort`). Ready requires each port to be held by the launcher's own child and a PADOS readiness report; a failure or Ctrl+C mid-start stops what was started; only closed codes from logs and health answers are printed; npm is called by its full path; a root path with `%` or `!` is refused. | Pester 34/34 (secret value not printed, no PID file in dry run, PID reuse not stopped, fake-child start path with cleanup); live run at `1af18ba` | The PID file under `runtime\local\` is writable by the same user, who could already stop those processes. `Start-PADOS.cmd` uses `-ExecutionPolicy Bypass` for its own process only. The children inherit the caller's environment, exactly as a manual start does. | ACCEPTED_RESIDUAL | n/a |

## Update 2026-12-23 (final convergence sprint, branch, not merged)

Read from GitHub on 2026-12-23: 21 open Dependabot alerts and 10 open CodeQL alerts, all on `main`.

| id | What | Classification | Action on the branch | Closes when |
|---|---|---|---|---|
| DB-30 | vite 7.3.6, GHSA-p4f5-76q4-ffq7: a network-exposed dev server permits remote code execution (critical) | EXPLOITABLE only when the dev server listens beyond loopback. The Windows and Linux launchers start vite, on loopback. | vite 7.3.8 | the branch is merged |
| DB-2, DB-3, DB-4, DB-5, DB-12 | vitest, @vitest/mocker, tinypool | dev and test only | vitest 4.1.12, a major upgrade that also removes tinypool. All 262 web tests pass unchanged. This answers owner decision 1 below; the owner can still refuse it at review. | the branch is merged |
| NPM-1 | ws and semver (npm audit), parse5 through jsdom 26 | dev and test only | ws removed with jsdom 26, jsdom 29.1.1. `npm audit`: 0 vulnerabilities | the branch is merged |
| DB-10, DB-15 to DB-20, DB-22 to DB-28, DB-32 | pypdf below 7.2.0 (high) | PDFs come from the user; parsing runs in the isolated worker | pypdf 7.4.2 in `requirements.lock`, both runtime wheel locks and `requirements-validation.txt` | the branch is merged |
| CQ-10 to CQ-15 | py/stack-trace-exposure, `src/pados/providers/routes.py` | FALSE_POSITIVE: `run` returns only `SetupError.code`. Every raise uses a constant or `_closed_code`, which extracts a `PROVIDER_…` code and drops the rest. No trace or exception text is returned. | none | the owner dismisses them |

## Owner decisions needed

1. Whether to upgrade vitest from 3.2.x to 4.1.12 or later, a major upgrade, to close DB-2, DB-3, DB-4, DB-5 and
   DB-12; or to dismiss them as "tolerable risk" (dev-only, not shipped, no browser mode).
2. Whether to dismiss CodeQL #1, #2, #3, #4 and #7 as false positives, and #8 as "won't fix", with the rationale
   above. Dismissal is a manual owner action and is not done through the API.
3. GAP-1: how runtime pins in `requirements.lock` should be surfaced to Dependabot.

## Update 2026-12-24 (Python dependency scan)

`pip-audit` 2.10.1 ran over `requirements.lock`, both runtime wheel locks and the build lock. It is now a CI job
(`python-audit` in `security.yml`, installed with hashes), which also answers GAP-1 for known vulnerabilities.

| id | What | Classification | Action on the branch | Closes when |
|---|---|---|---|---|
| PY-1 | cryptography 49.0.0, CVE-2026-69247 (PKCS#7 decryption) | Not reachable: PADOS does not use PKCS#7 | 50.0.2 in every lock, with new hashes | the branch is merged |
| PY-2 | setuptools 84.0.0, GHSA-xmj3-9gf7-h52w | Build time only | 84.2.1 in the build lock | the branch is merged |

After the change the scan reports no known vulnerability in the four files.

## Update 2026-12-24 (ID-5: Windows Hello)

ID-5 describes 2026-11-14. Since then one half of it changed:

- **Windows Hello as a security key: implemented.** The browser can register it, like a passkey or a USB key, and a verified result is
  accepted with it ([ACCEPTANCE_KEYS.md](../identity/ACCEPTANCE_KEYS.md); `src/pados/acceptance_keys/service.py`). The first key counts
  only after a person confirms it at a terminal. Real Windows Hello hardware is **NOT_LIVE_VALIDATED**: the tests use a software
  authenticator.
- **Windows Hello as a way to sign in: still NOT_IMPLEMENTED.** A key opens no session.
- **Binding a session to a Windows SID: still NOT_IMPLEMENTED.** `src/pados/identity/windows_account.py` reads the SID of the process's own
  account for terminal decisions. It is not a sign-in and attests no browser.

ID-5 stays open for these last two.

## Update 2026-12-27 (review of the whole increment by another provider)

Codex read the source of the whole increment in three rounds, on 2026-12-26 and 2026-12-27. It could only read: nothing was run or changed by
it, so each finding was checked against the code here before it was repaired. The severities below are those of Codex.

| Round | Read | Findings | What was found, in short |
|---|---|---|---|
| 1 | the increment | 31, two of them CRITICAL | The command line could delete a folder that is not of PADOS when `PADOS_HOME` pointed at it. A recovery dropped databases by their name alone. Keys in a repository reached an outside agent. A question that waited was sent although its cloud connection had been switched off. |
| 2 | the repairs of round 1, and the rest again | 38 | Repairs that did not cover every way in; deletion of files by name; a cancelled job that asked a gateway again; amounts that were released although a text had left. |
| 3 | the repairs of round 2 | 18; 10 marked as blocking, two of these are the same fault | A way back after an activated restore that could not succeed; a warning about readable backups that came after the copy; links as the starting folder of a copy or a clean-up. |

**What was done.** Every finding that a person with ordinary use can meet, and every one that can delete, show or lose data of a person, is repaired with
a test, or it stands with its limit in the
[residual register](../audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md) ("Known limits after the code reviews"). The rules that came out of it:

- PADOS deletes only what carries a mark or a record that it made itself. A name proves nothing.
- Limits, level, model, price and authorization are read again right before a text leaves the computer.
- A walk through a folder does not enter a link, on Windows also not a junction, and a linked starting folder is refused where something is
  deleted or packed.
- The sealed core changed in one comparison only: withdrawing an approval counts as a repetition only with the same key and the same reason.

**What this does not say.** No round ended without findings. The repairs of round 3 were read here line by line and tested, but not by another
provider again. A separate reviewer read the state `abce067b` (without the part on models and chat) and answered MERGE. No person from outside
has tested PADOS as an attacker would.
