# PADOS threat model V1 (0.1.0a2)

**Scope.** LOCAL_SINGLE_USER and TRUSTED_LAN profiles. PADOS does **not** claim perfect security. Residual risks are stated explicitly, and HARDENED_ENTERPRISE is out of scope for this release.

**Trust boundaries**

- **B1:** Human ↔ PADOS control plane (loopback API, control token).
- **B2:** PADOS ↔ providers, models and tools (Codex/Claude CLI, local models, MCP).
- **B3:** PADOS ↔ compute nodes (private network).
- **B4:** PADOS ↔ enterprise sources and retrieval.
- **B5:** Workspace filesystem (SafeWorkspaceFS).
- **B6:** Databases: the operational lane, and the proof lane for CAS and audit.

**Read again.** The whole document was compared with the code on 2026-12-24. Lines that were no longer true were corrected in place;
the line numbers in sections 1 to 9 are those of the commit that each section names, and may have moved.

**Status column.** ACCEPTED means the residual risk is accepted for alpha; DEFERRED means the mitigation is planned.

| # | Threat | Asset | Attacker | Boundary | Mitigation (evidence) | Residual risk | Status |
|---|---|---|---|---|---|---|---|
| 1 | Malicious provider (model/agent claims success, writes extra files) | Project state, workspace | Provider or model | B2, B5 | Provider output is data. ExecutionReceipt is bound to the contract hash and artifacts. Only declared paths are exported (CodexCliMaker scope diagnostic). Validation plus CAS are required (`MODEL OUTPUT != TRUTH`) | A provider may produce plausible but wrong content that passes weak acceptance criteria | ACCEPTED (criteria quality is the user's responsibility) |
| 2 | Compromised compute node | Artifacts, evidence confidentiality | Node owner or malware | B3 | Registration, authorization and capability allowlist. Classification ceilings. Record MAC. Independent SHA-256 verification. Core re-verification of workspace bytes (slice steps 8, 15) | A compromised authorized node sees the evidence sent to it and can return wrong (but hashed) output | ACCEPTED (route sensitive data only to trusted nodes) |
| 3 | Prompt injection in repository or evidence text | Authority chain | Content author | B2, B4 | Context is marked `instructions_are_data_not_permission`. Grants come only from PADOS. Agent role labels are ignored. Repository text cannot authorize (tests) | Injected text can still influence model output quality | ACCEPTED |
| 4 | Artifact tampering (node store, transit, workspace) | Artifact integrity | Local attacker | B3, B5 | Content-addressed read-only node store with integrity check. PADOS hash verification. Core receipt re-verification (`ARTIFACT_HASH_MISMATCH`, `ARTIFACT_TAMPERED`, validation failure) | An attacker with DB and file write access on the PADOS host is out of scope | ACCEPTED |
| 5 | Source poisoning | Evidence quality | Source author | B4 | Content-hash source identity and classification for documents of a project. Evidence is never promoted to truth. Lineage and revocation exist only in `pados.enterprise.lineage`. `enterprise.pipeline`, `enterprise.authorization`, `enterprise.retrieval`, `pados.lifecycle.propagation` and `pados.packs.ocr.lineage` use it; the product runs none of these (it reads one version number from `enterprise.retrieval`) | Poisoned but authorized sources can mislead models; no content trust scoring | DEFERRED (source trust scoring) |
| 6 | Stale ScopeVersion | Semantic consistency | Concurrent writer | B6 | Expected-ScopeVersion CAS on every commit (STALE_CANDIDATE tests) | None known | ACCEPTED |
| 7 | Replayed receipt | Semantic state | Local attacker | B6, B3 | Receipts are bound to run id, attempt, contract hash and artifacts. Node records are bound to request id, run id, input hash and manifest hash via MAC. Idempotency keys | Node records have no expiry or nonce beyond request binding | DEFERRED (receipt freshness window) |
| 8 | Unauthorized MCP/tool | Execution scope | Misconfigured or hostile server | B2 | Only a terminal registers a server, which starts nothing. A person approves the digest of each tool; a changed description, schema or program closes it. Every call needs its own approval (`mcp_gateway/registry.py`, `fabric.py`) | A server that runs can read the owner's files and use the network (`mcp_gateway/containment.py`) | ACCEPTED |
| 9 | Classification leakage | RESTRICTED data | Insider or model | B2, B3, B4 | The level of a project and its documents is checked before each request to a model, a node or a cloud agent. RESTRICTED routes only to explicitly RESTRICTED local registrations. Two-stage authorization, the exposure budget and the `WITHHELD_EVIDENCE_LEAK` guard belong to `pados.enterprise.pipeline`, which nothing in the product calls (SH-E01 to SH-E04) | What a permitted model writes is not compared with the text it was given | ACCEPTED (documented limit) |
| 10 | SecretRef exposure | Credentials | Log reader | All | SecretRefs only. `SecretValue` never renders. Redaction. Observability allowlist. Secret scans (gates X02; release scanner) | The resolved secret exists in process memory during the call | ACCEPTED |
| 11 | Malicious retrieval result | Context integrity | Backend | B4 | The search of the product reads only entries of the asked project, in PADOS's own database (`project_knowledge/search.py`). Exchangeable backends exist only in `pados.enterprise`, which nothing in the product calls | PADOS's own process and database are trusted | ACCEPTED |
| 12 | Node impersonation | Node identity | LAN attacker | B3 | Registration pins `node_id`. HMAC identity proof over a PADOS nonce, with a key that never travels. Credential via SecretRef. https off loopback, pinned for devices added with a join code (row 13) | HMAC shares one secret per node. There is no revocation list: `pados node revoke` ends the authorization here, `pados node rotate` replaces the credential on the node | ACCEPTED for TRUSTED_LAN; DEFERRED to asymmetric identity for hardened profiles |
| 13 | Compromised local network (MITM, sniffing) | Evidence confidentiality | LAN attacker | B3 | Private networks only, and public binds refused. Off loopback PADOS and the node use only https (`compute_node/config.py:209`, `compute_node/transport.py:124`). A device added with its join code is pinned to the one certificate that the code names. A registration written by hand without `tls_certificate` accepts any certificate that the certificate authorities of this computer's system vouch for; `pados node list` names it `NOT_PINNED`. Records are protected by a MAC and hashes. This is the way between PADOS and the node, not the way from the node to its model server | An unpinned registration trusts every authority of the system. Loopback uses plain http. The model server of a node can be another computer of the local network (`compute_node/config.py:39`, only in a configuration written by hand: `pados node init` takes a server of the node's own computer). Its address may be plain http, and then questions, documents and answers cross that network readable for others. The node does not check a certificate of PADOS (no mTLS) | TLS: done (2026-12-24). mTLS: DEFERRED (hardened profile) |
| 14 | Path traversal | Workspace or host files | Provider or request | B5 | FileChange paths must be relative with no `..`. Declared-path allowlist. Approved-root checks | None known | ACCEPTED |
| 15 | Symlink / reparse-point attacks | Host files | Local attacker | B5 | SafeWorkspaceFS: POSIX `O_NOFOLLOW`/dir-fd; Windows handle-based checks rejecting reparse points, short names, ADS and hard links (W01) | Windows symlink-creation privilege was not available for testing; covered with junctions | ACCEPTED |
| 16 | Cross-project data leakage | Project isolation | Other project | B4, B6 | Project-scoped scopes, grants, registrations (`project_ids`), memory isolation tests, per-project Mission Control grouping | Single-user deployments share one OS account | ACCEPTED |
| 17 | Default control token hash | Control API | Anyone with the public source | B1 | Loopback-only API. `pados init` generates a unique token. Doctor warns `DEFAULT_CONTROL_TOKEN_HASH_IN_USE` | A deployment that skips `pados init` accepts the publicly known default token from local processes | CLOSED (2026-12-24): the default hash is refused for every control request (`DEFAULT_CONTROL_TOKEN_REFUSED`, `control/security.py:25,35`) |

---

# Security Hardening V1 — per-surface threat model (T-P2-SH)

**Base.** Commit `973957e` plus the hardening fixes on `agent/security-hardening-v1`. Evidence is
`file:line` against that tree. Control IDs (`SH-*`) and their status (VERIFIED / FIXED /
REQUIRED_FOR_<agent> / ACCEPTED_RISK) are in [SECURITY_CONTROLS_MATRIX.md](SECURITY_CONTROLS_MATRIX.md).
Findings (`F-*`) are listed at the end of this document. Every VERIFIED/FIXED control has an
adversarial test in `tests/security/test_hardening_*.py`.

**Frozen principles that this model checks, never reopens.** MODEL OUTPUT != TRUTH. EXECUTION
COMPLETE != SEMANTIC ACCEPTANCE. REMOTE CLIENT SENDS INTENT, NOT CONTEXT. CHAT HISTORY IS NOT PADOS
MEMORY. PROVIDER IS NOT AUTHORITY. CI SUCCESS != DEPLOYMENT AUTHORIZATION. BUILD SUCCESS != TRUST.
Installed/registered != authorized. One router (`pados.worker.router.select_worker`), one CAS path,
one semantic commit path, one audit authority.

**Additional trust boundaries.**

- **B7:** Remote client ↔ Home Base over the private overlay (`/remote/v1`).
- **B8:** External bulk transport (SFTP) ↔ PADOS inbox directory.
- **B9:** PADOS ↔ sandbox (VM/container/simulated) through the artifact exchange.
- **B10:** Public GitHub (PRs, Actions runners) ↔ maintainer infrastructure and release artifacts.
- **B11:** PADOS ↔ backup media and restore targets.

## 1. Remote Operations (`src/pados/remote`)

- **Assets.** Approval authority (a remote APPROVE drives a CAS commit), run projections, staged
  uploads, the intent ledger, actor credentials (hashed).
- **Entry points.** Every route registered by `register_remote_routes` (`routes.py:45`); a
  standalone overlay process `create_remote_app` (`app.py:140`) or a mount on the main API.
- **Trust boundary.** B7. The client is untrusted: it supplies intent only.

| STRIDE | Threat | Existing control (evidence) | Gap / required control |
|---|---|---|---|
| S | Unauthenticated or forged actor | Per-request actor+proof, SHA-256 hash compared with `hmac.compare_digest`, dummy hash for unknown actors (`auth.py:90-98`); every route goes through `session_for` (`routes.py:59-65`) | Unsalted SHA-256 of the proof (F-13) |
| S | Pass-the-hash with the stored digest | The digest is re-hashed before compare (`auth.py:95`) | — (SH-R02) |
| T | Client ships context, history or identity | `FORBIDDEN_CONTEXT_KEYS`, `CLIENT_IDENTITY_FORBIDDEN`, unknown-field rejection (`intent.py:38`, `intent.py:187`) | — |
| T | Approval bound to a different candidate/run/version | `bind_remote_decision` + `apply_remote_decision` re-verify actor, candidate, manifest, ScopeVersion; CAS `expected_version` (`approval.py:87`, `approval.py:113-156`); presentation pinned by `proposal_hash` (`live.py:156-174`) | — |
| R | Remote actions not attributable | Hash-chained intent ledger with actor+session (`service.py:120-138`, `ledger.py:55`) | Chain has no anchored head, so tail truncation is undetectable (F-16). Multi-process appends can fork the chain (F-15) |
| I | Cross-project read (runs, uploads, approvals) | `authorize_project` (`auth.py:104`), `_owned_run` (`service.py:150`), upload ACL (`routes.py:167`), attention scoped to the actor's projects (`service.py:247`) | **FIXED**: `/nodes` and `/mission-control` list only authorized nodes registered for one of the actor's projects, with their allowed models and capabilities (F-14) |
| I | Status reads copied goal text into the ledger | **FIXED**: `_ledger_view` keeps run ids and a digest (`service.py:95`); ledger records pass `assert_minimized` (`service.py:137`) | — |
| D | Chunked upload with no Content-Length was buffered without limit | **FIXED**: `bounded_body` streams with a hard cap (`routes.py:32`) | Quota for each actor and in total; identical bytes stored once (F-11, fixed) |
| D | Duplicate execution: replay after reconnect, concurrent retry | Ledger replay guard keyed on `request_fingerprint` + actor (`service.py:199-209`); DB idempotency key `remote:<intent_id>` (`live.py:79`). **FIXED**: an atomic claim persisted in the ledger under the OS lock before dispatch (`ledger.py:159`, `service.py:183-199`). The claim is bound to actor and request fingerprint; an unresolved claim is never re-dispatched | Claim recovery after a crash is a human step (`IntentLedger.release`) |
| E | Viewer approves or controls jobs | `may_approve` (`auth.py:109`), `REMOTE_JOB_CONTROL_NOT_ALLOWED` (`service.py:190`) | — |
| E | Shell, SQL, filesystem or model passthrough | No such route exists; `remote_shell: NOT_PROVIDED` (`routes.py:186`) | — (SH-R12 enforces it on every new route) |
| E | Plaintext credential sitting in the actor registry | **FIXED**: `_assert_no_plaintext_credentials` (`auth.py:33`) | — |
| E | A task from the phone runs without the normal approval | It names no kind of work, so it is a DRAFT: no approval row and no start route takes it. A person completes it in the Control Center (`work_management/remote_drafts.py`), which makes a **new** request with a fresh envelope at the current ScopeVersion and its own `WORK_ROUTE` approval. No Remote route reaches that write | The person can miss that the words came from a phone; the page, the queue and the request say so |
| T | A sent task is changed, completed twice, or completed for another project | The sent row is evidence and stays as it is. Completion locks it and refuses `DRAFT_BELONGS_TO_ANOTHER_PROJECT`, `DRAFT_DISMISSED`, `DRAFT_ALREADY_CONTINUED`; the draft id is part of the idempotency key. A request whose place a later one took is neither asked again nor started (`REQUEST_SUPERSEDED`) | A new request may follow one that was refused, expired, cancelled or failed for good |
| S | Hostile text or attachments of a sent task gain authority or pass for PADOS | The words are data for the person and pass the capture checks (`CREDENTIAL_SHAPED_VALUE`). Control, invisible format and filler characters are removed, a NUL or half a character is refused (`HUMAN_MESSAGE_INVALID`), a title is one line (`remote/phone_text.py`). At home the words stand in a quote "written on the phone by <actor>", and the approval of the request made from them carries the same note with every line marked, without empty lines, without a credential, and within the limit of 4,000 characters. Attachments are not passed on; only their number is shown | The person can still approve bad work. Letters that look alike are not detected |
| I | A Remote answer shows a text of a project above INTERNAL | One function decides for every row that leaves (`remote/disclosure.py`, `shown`). A row is open only when the level of the project now **and** every level frozen into it (request, result, upload) are at most INTERNAL. A closed row keeps ids, codes, times, digests and numbers; a field that nobody listed is withheld, and so is a row with an unknown level. The words that were sent are withheld from the phone that sent them too. The level is read after the rows. `test_remote_level_gate_postgres.py` walks every GET of the surface with a marker word in the stored texts | Ids, digests and states stay visible above INTERNAL. Text that the phone showed before the level was raised is already out. Names of compute nodes are not project text |
| I | The task view shows paths, commands or contents | Jobs, files, receipts and the worker are projected as ids, names, digests, times and codes; no path, command, file content, prompt or output (`remote/live_tasks.py`). A list that is cut says so (`more_not_listed`) | — |
| E | A project receives tasks from a phone that nobody meant to open | The actor's `projects` list in the Remote configuration is the **only** opt-in for tasks from the phone. A `project_workspaces` entry is not needed any more. A project that is not listed is refused (`REMOTE_PROJECT_NOT_ALLOWED`) | Whoever lists a project opens it for tasks, status and, with the flags, approvals and job control. List only what the phone needs |
| D | One actor floods the person with drafts, or hides those of another | At most 20 open drafts for each actor and project, counted under a lock (`TOO_MANY_OPEN_DRAFTS`); a repeated intent of the same project is not counted twice, and long intent ids are hashed, not cut. Drafts from before the limit are not counted, so they lock nobody out; their number can not grow. In the queue the first draft of every actor and project comes before the second of any | An actor can still fill its own 20 places in each of its projects |
| E | An actor keeps its rights after they were reduced or revoked | Actor, projects and flags are read from the registry at every request, also with an open session or a fresh proof. An expired session handle decides nothing. Accounts of `/identity/v1` have no access to `/remote/v1` | The configuration is read at the start of the server: a change there works only after a restart |
| E | Pause or cancel by an actor who may not, of another project's run, or past a stop | `may_control_jobs` and the project are checked before dispatch, the ledger replays instead of applying twice, and the status is read again under the row lock (`remote/loop_control.py`). PAUSE takes only a RUNNING loop; there is no RESUME. CANCEL ends a step that is running, also its process. A refused control is written to the identity audit (`REMOTE_JOB_CONTROL`), repetitions counted for each actor, and the event of the loop names the actor. The wait is not on the event loop. A second request for the same run is answered `JOB_BUSY` at once and at most three cancels and three pauses wait (`step_driver/slots.py`), so at least six of the 15 database connections stay for the reads. The home computer has places of its own for cancel, pause and resume, eight each (`LOOP_CONTROL_IN_PROGRESS`), which a phone can not take. No step-up: both only narrow and commit nothing | An actor with `may_control_jobs` can stop work of its projects (denial of service by a stolen proof), and with three held runs it can delay a remote cancel of another actor for about 20 seconds |
| R | An action whose answer was lost looks successful | The console says the outcome is unknown, reads the lists again and names the state the Home Base reports. It never repeats a write by itself; an unchanged task sent again keeps its intent id, so the ledger returns the first outcome | A reload of the page forgets that id: a task sent again after it is a second draft, which waits for a person |

### Models on this computer

| STRIDE | Threat | Mitigation | Evidence |
|---|---|---|---|
| E | A page or a program with the control token lets a model read a project | No route authorizes; `pados model authorize` needs a person at a terminal. Measuring and registering never write the compute-node registry | `test_a_measurement_runs_registers_and_never_authorizes`, `test_no_route_authorizes` |
| E | A program answers the guided setup in place of the person | `pados ai setup` refuses without a real terminal, has no option that agrees, takes only the typed `yes` (in Chinese also 「同意」), and records the permission through the same function and audit entry as `pados model authorize` | `test_without_a_person_at_a_terminal_nothing_is_asked`, `test_only_the_whole_word_allows_and_the_next_run_goes_on_from_there` |
| E | Switching a gateway on, or widening its projects, brings earlier permissions back that nobody thinks of | The guided setup names every model and project that becomes usable, computes it again under the locks of both documents, and writes nothing when it differs | `test_turning_a_connection_on_names_every_old_permission_that_comes_back`, `test_what_comes_back_is_counted_again_right_before_writing` |
| I | A person is told to paste a stranger's address, and a key of this computer goes there | The guided setup names the key and the address and asks before the first contact | `test_a_key_goes_to_a_new_address_only_after_a_yes` |
| S | The name of a model writes a false line on the screen | One module writes to the screen and escapes every value; a model whose name is not one visible word is not offered | `test_a_model_name_can_not_write_on_the_screen`, `test_only_the_dialogue_writes_to_the_screen` |
| E | Registering brings an earlier authorization back without anybody noticing | The request must carry the earlier permission as it is now (number of projects or all), else nothing is recorded | `test_an_existing_authorization_file_is_not_touched_by_measuring_and_registering` |
| I | A program named like Ollama sends PADOS to a network folder, which would sign in to another computer | Network and device addresses are dropped by their text, before any look; a manifest counts only with the digest Ollama reports | `test_only_a_folder_of_this_computer_is_taken_from_a_running_ollama` |
| D | An exclusive session and a measurement take the GPU at the same moment | Both decide under the one lock of the reservation book; a crashed owner's or expired ticket does not count | `test_a_measurement_and_a_session_cannot_pass_each_other` |
| T | A request names a file, a folder or an address to fetch, measure or register | A model is one that PADOS found itself, a measurement is named by its id, the embedding model by the digest of the files that were shown. Other fields are refused | `test_only_a_model_that_pados_found_can_be_measured`, `test_nothing_starts_without_the_shown_files_and_the_licences_or_with_a_path` |
| D | Downloads and measurements fill the disk or hold the GPU | Control token only; one download and one measurement at a time; free space is checked first; a measurement is refused while other model work or an exclusive session runs, and can be cancelled | `tests/model_downloads/`, `test_it_is_refused_while_other_work_uses_the_gpu` |
| I | Search by meaning finds a memory of another project or of a higher level | The model only orders; the rules of the Memory core choose which rows may be found, in the same query | `tests/integration/test_work_memories_postgres.py` |

## 2. Home Base and deployment

- **Assets.** The whole PADOS host. **Entry point.** The overlay bind.
- **Controls.** `check_remote_deployment` refuses the shipped control-token hash and DB credential,
  a non-loopback DB, wildcard/public/hostname binds, using an explicit overlay allowlist instead of
  `is_private` (`deployment.py:33`, `deployment.py:70-92`); a failed guard returns 503 on every route
  (`routes.py:61`).
- **F-05 (HIGH, FIXED in CR-05).** Original gap: the guard validated `RemoteConfig.bind_host`, but
  nothing made the ASGI server bind there: `uvicorn --host 0.0.0.0` passed the guard. Now one launcher
  (`remote/serve.py`) binds the configured address and attests the socket, and a request from beyond loopback needs that
  attestation (see the CR-05 table at the end).

## 3. Local Compute Node (`src/pados/compute_node`)

- **Assets.** Prompts and evidence sent to nodes, artifacts returned, the node credential.
- **Entry points.** The node service (`service.py:167-231`); PADOS-side probes and execution
  (`registry.py:146-200`, `provider.py:110-252`).

| STRIDE | Threat | Existing control (evidence) | Gap / required control |
|---|---|---|---|
| S | Identity by hostname/IP | Registration pins `node_id`; `verified()` requires the `node_id` and an HMAC over a PADOS nonce (`registry.py:181-190`, `identity.py:50`); the node id derives from a random key (`identity.py:46`) | **FIXED** (F-04, 2026-12-24): the credential itself is never sent. The sign-in token, the proof and the records each have a key of their own (`identity.py:67`), so a token that was read proves nothing. Off loopback PADOS and the node use only https (`compute_node/config.py:209`, `compute_node/transport.py:124`). A device added with its join code is pinned to the one certificate that the code names. A registration written by hand without `tls_certificate` accepts any certificate that the certificate authorities of this computer's system vouch for; `pados node list` names it `NOT_PINNED`. Whoever holds a sign-in token can still use the node with it until the credential is rotated. Open: the descriptor is not MAC-bound (SH-N10). Open: the https rule does not cover the way from the node to a model server on another computer, which may be plain http (row 13) |
| T | Tampered job record or artifact | `record_mac` over the full record, request binding, SHA-256 and size checks (`provider.py:199`, `provider.py:228-252`) | — |
| I | SSRF / arbitrary probe target | Registration and backend endpoints must be http(s), carry no userinfo and be private. **FIXED**: an explicit allowlist replaces `is_private`, which admitted 6to4/Teredo/NAT64 and reserved ranges (`config.py:104-128`) | Link-local `169.254.169.254` (cloud metadata) is still accepted, as documented (F-17, ACCEPTED_RISK) |
| I | Credential echoed into probe evidence, logs or Mission Control | **FIXED**: `_error_code` drops details that are over-long or contain the credential (`registry.py:172`); the observability reason is bounded (`registry.py:287`) | — |
| D | Malformed node text crashing probes or routing | **FIXED** as above (an over-long reason raised `OBSERVABILITY_ATTRIBUTE_TOO_LONG`) | — |
| E | Unregistered, unauthorized or out-of-scope node or capability executes | `_registration_gate` (`provider.py:254`); routing re-probes live (`provider.py:120`) and selects via `select_worker` (`provider.py:154`); the node rejects capabilities and classifications it does not serve (`jobs.py:122`) | — |
| T | Stale telemetry presented as live | When the last check is older than `probe_max_age_seconds`, `stale` is true and the state is `UNKNOWN`, without load or available models (`visibility.py:59`; SH-N11). Future, naive or unparseable timestamps count as stale. Routing checks again itself | The time of the last successful check stays visible |

## 4. Sandbox Fabric (`src/pados/sandbox`)

**Contracts and a simulation only.** `SimulatedSandboxAdapter` runs the step in the PADOS process and isolates nothing;
its record says `enforced: false`, and no product code uses the package. The boundary that is enforced and tested is
`src/pados/dev_factory/sandbox` (section 10).

- **Assets.** The host filesystem and LAN, and staged inputs. **Entry points.** `SandboxAdapter.run`,
  `assert_mount_allowed`.
- **Controls.** Hard deny of SANDBOX/LAB→HOST/LAN regardless of rules (`policy.py:72-74`); Internet
  and management are denied unless explicitly enabled, and no built-in profile enables them
  (`policy.py:68-71`); L2 requires an explicit opt-in, and lab profiles require VM isolation and
  synthetic targets (`policy.py:117-130`); mounts only strictly inside the staging root, after
  realpath, with protected-path overlap refused (`exchange.py:34-51`); artifact type and size
  egress policy (`policy.py:152-159`).
- **FIXED F-02 (HIGH).** Output artifact names from the sandboxed step were joined to the outbox
  unchecked: `../../x` and absolute paths wrote host files. Input names allowed `C:x` (drive-relative
  on Windows), ADS `a:b`, device names and empty or `.` names. `_plain_name` (`adapter.py:38`) now
  validates both directions.
- **Shell.** The worker runs only registered commands with `shell=False`. A `target` value beginning
  with `-` was passed as an option, for example `ruff check --fix`; it is now passed as `./<path>` (F-10, fixed).

## 5. File staging and bulk transfer (`remote/staging.py`)

- Upload names: plain names only; storage under a fixed name (`staging.py:55`, `staging.py:176`).
  Executable suffixes and over-ceiling classifications are quarantined (`staging.py:48`).
- **FIXED F-03 (MEDIUM).** `BulkInbox.register` checked `lstat`/`resolve` and then read by path. An
  inbox writer could swap in a symlink and stage any file the PADOS process can read.
  `_snapshot_checked_file` (`staging.py:332`) opens with `O_NOFOLLOW`, requires the opened inode to
  be the checked one and copies it into a file of PADOS. No product code makes a `BulkInbox` today.

## 6. Machine Connection (`src/pados/machines`)

In use: `pados machine list/show/add/test/allow/disallow/remove`. They sign in and disconnect; no command runs on the machine and no
file is copied. The password bootstrap and the privileged operations below are tested contracts that no command offers
(SH-M01; `docs/architecture/UNREACHED_MODULES.md`).

- Credentials only as `secretref://` (SSH key file reference, ssh-agent socket, OS credential store).
  A bootstrap password may be typed once, but it is never persisted, logged or ledgered. Every
  machine-profile writer calls `assert_minimized`; `password_supplied: bool` is the most that may be
  recorded.
- Identity is a pinned host key fingerprint (or an mTLS key), never a hostname or IP. A changed host
  key fails closed (`HOST_KEY_MISMATCH`) and requires a human re-pin.
- The permission to use a credential is a file of its own. Only a person at a terminal writes it (`pados machine allow`,
  `machines/access.py`), for one machine as shown: address, port, host key, account and credential reference. A rule written by
  hand may leave out address, port and host key, and is then not bound to them.
- Privileged shell operations are not remote intents. Any shell capability is a registered command
  with an argument schema (the `worker/command.py` model, with the F-10 fix), gated by a project grant
  and human approval. No PTY or scrollback ever enters Memory: `memory/security.py:36` rejects
  terminal control sequences (FIXED F-07).

## 7. Herdr (`src/pados/herdr`) — telemetry substrate only

The contract is implemented (SH-H01). It was never tried with a real Herdr: `HERDR_LIVE_UAT = PENDING`.

- Herdr output is R0/R1 operational telemetry. It never feeds `add_memory_record` or semantic state,
  and never becomes a ResultReceipt. Pane content and scrollback are prohibited fields
  (`lifecycle/minimization.py`). A telemetry record must carry `observed_at` and is shown stale under
  the same rules as SH-N05/SH-N06/SH-N11.

## 8. GitHub, CI, release artifacts, dependencies (B10)

- **Current workflows** (`ci`, `packaging`, `rc-ci`, `release-candidate`, `security`): no permission by default and named ones for
  each job, GitHub-hosted runners, no `secrets.*`, no `pull_request_target`. Verified statically by
  `test_hardening_ci_static.py`.
- **Required (REQUIRED_FOR_CICD).** Pin actions by commit SHA (F-08, done). Install with
  `--require-hashes` from a hash-locked lock file (F-09, done). Never run PR code on self-hosted runners or
  with secrets. Release signing and publishing go in a separate, manually approved job on protected
  tags only. CI output is evidence, not authority: no CI job may import authority modules or call
  `commit_result` / `decide_approval` (static test SH-C03/SH-C04).
- **Release scanner.** `pados.release.package._scan_secret` failed at base `973957e` on two lifecycle files (F-06). It was
  fixed in those files; the scanner was not weakened.

## 9. Secrets, retention, backup, reconnect, notification retry

- **Key store of the operating system.** Ways to a key, answers and what remains: [OS_KEY_STORE.md](OS_KEY_STORE.md).
- **Secrets.** SecretRef only. `SecretValue` never renders (`enterprise/secrets.py:46`). Resolution
  happens only for authorized refs (`secrets.py:75-90`). Observability uses an attribute allowlist
  (`observability.py:48`). Memory once used a weaker detector than execution context, so GitHub, Slack and
  AWS key shapes were accepted. **FIXED** for memory candidates and events
  (`memory/security.py:36`), and since 2026-12-24 for `record_decision`, `register_markdown_source`, project
  documents, project names and work items (F-18).
- **Retention.** `pados storage cleanup` previews and deletes expired remote uploads, old logs, cache and restore
  leftovers. The remote ledger is evidence and has no purge. `bounded_context` is checked and redacted (F-20).
- **Backup** (`install/backup*.py`). A set covers every database and store with a SHA-256 manifest and can be
  encrypted. An unencrypted set is not authenticated (F-21, closed).
- **Data that somebody else prepared** (`install/data_place.py`, `install/carried_data.py`). `PADOS-Data` beside the portable program and a
  backup set are as trusted as a program. The person is the only boundary: whoever confirms foreign data can lose the account. Before the yes nothing in the folder is changed, run or loaded; the yes is kept only in Windows, bound to the place.
  After it, only what stands on short lists is used (`carried_data.py`, `carried_settings.py`): stores of projects and documents, backups, models, plain values, and a
  program copy only if it equals the package. No program, path, address, command or database configuration of the folder is used.
  **PADOS does not check the database**, which can run code: a check would start it and be answered by it. Links in projects are put aside and never followed. Who once had a copy of the folder knows its
  mark and can bring it back to the same path without a question. Open: PORTABLE-FOREIGN-DATA in the register.
- **Reconnect.** Intent replay returns the original outcome (SH-R06). Jobs are PADOS-owned, and a
  client disconnect never cancels a job (`jobs.py:120`).
- **Notifications.** The Remote console shows them (`GET /remote/v1/notifications`, computed from current state for
  the actor's own projects). PADOS sends nothing to a push or mail service: the push payload and the outbox are
  contracts without a sender (SH-K01). A future-dated or naive connectivity snapshot counts as stale (F-22, closed).

## 10. Development factory (`src/pados/dev_factory`)

Three untrusted parties: whoever wrote a GitHub issue that a plan starts from, the cloud agents (their answers may be wrong or steered by text in the repository), and the code
they write, which the checks execute. Protected: the real repository and its other branches, the user's files and
credentials, the run's records, and the claim that what was checked and reviewed is what was committed.

| Threat | Control | Test |
|---|---|---|
| Agent reads or changes the computer | No tools, empty directory, environment allowlist; the tool list is inspected and any tool use stops the run | `test_an_agent_that_used_or_has_a_tool_is_not_believed`, `test_a_codex_that_offers_a_shell_is_refused` |
| Hooks, Git configuration, filters or attributes run code or hide content | Git plumbing only, everything configurable switched off; content is scanned and shown as raw bytes | `test_critical_*`, `test_high_5_*` |
| Path traversal, reserved names, links, modules, names that differ in case | `safe_path`; links and modules are never written or followed | `test_high_4_*`, `test_names_that_differ_only_in_case_are_refused` |
| Time of check, time of use | Candidate = immutable tree id; one new export per check and review, hashed again from disk; the same id is committed | `test_an_export_that_is_not_the_candidate_is_refused`, `test_a_check_cannot_change_what_is_committed` |
| A check reads files, links out of its directory, connects or reads the environment | AppContainer without capabilities; Linux namespaces, new root and system-call filter; tested before each run | `test_sandbox.py` |
| A check leaves something for the next | New export, new temporary directory, new container profile | `test_second_2_*`, `test_high_3_*` |
| Processes outlive a check or exhaust the computer | Job Object; cgroup and PID namespace | `test_no_process_outlives_its_check`, `test_memory_and_processes_are_bounded_for_the_whole_tree` |
| A check rewrites the sources it tests | Every file of the candidate is compared after the check | `test_a_check_that_changes_the_sources_it_tests_does_not_pass` |
| A check uses pipes, COM, devices or other processes, or writes to the registry | AppContainer | `test_windows_boundary.py` |
| A check looks at the screen, the windows or the clipboard | The background window station of the sign-in, which has no screen, and the limits of the Job Object (Windows, 2026-12-25; before, a check could copy the screen). See the document workers below for what this station shares | `test_a_check_sees_no_screen_no_window_and_no_clipboard_and_finds_no_way_back` |
| A check reads the user's part of the registry, environment variables of the account included | **Not stopped on Windows** (see the document workers below). A check has no network; what it prints is evidence of the run and goes to the agents when the check fails | OPEN (medium) |
| An agent program's child leaves its process group | Job Object; on Linux all descendants are adopted and ended | `test_a_program_that_leaves_its_process_group_still_ends_with_the_call` |
| Another repository or program than the approved one | Only the top directory of a repository; program paths are part of the approval | `test_a_directory_inside_another_repository_is_refused`, `test_the_approval_names_the_programs_and_a_run_uses_no_other` |
| An agent approves its own work | The other provider reviews; HIGH risk and every plan need a person at a console | `test_dev_factory.py` |
| A browser session approves, decides or publishes | No such route exists: the page shows the command. A session writes drafts and a wish; the process checks the approved digest itself | `test_no_route_approves_decides_or_publishes`, `test_a_plan_changed_after_the_approval_is_refused` |
| A session names another folder or program | The page sends a project id; path, commit, level and interpreter are the server's. Check commands are shown whole before the approval | `test_words_become_a_draft_that_a_person_edits_and_asks_for`, `test_draft_store.py` |
| Text looks different to the approving person than to the worker | One rule for every invisible or reordering character (`extensions.text.visible`); shown as escapes, given to the worker unchanged; refused in drafts from the page | `test_what_a_person_approves_is_what_the_worker_gets`, `test_invisible_text_is_shown_and_reaches_the_worker_unchanged` |
| Two processes work on one run, or a run outlives the server | The run's lock; one supervisor; a lifeline that closes with the server; an interrupted attempt counts | `tests/factory_desk/`, `test_supervised_process.py` |
| A started process inherits the server's secrets | Variables with secret names are not passed on. The one it needs, the database connection for the project's level, comes over its standard input: not in an environment, a command line or a file | `tests/factory_desk/`, `test_the_process_of_the_server_reads_the_servers_database` |
| A plan is written while a project is public and used after its level was raised | The project is read from the database right before every dispatch to a worker or reviewer and before a push, from page and terminal; the strictest level decides | `test_project_level.py`, `test_a_project_that_changes_while_the_person_reads_is_not_pushed` |
| The project is archived or deleted, or the database is away, at that moment | Closed codes; nothing is sent, the attempt does not count. The run remembers its projects (of the folder, inside it, of its skills), so a deleted one is not taken for none and no other one replaces it. A folder is compared by its identity too, so another name for it does not hide its project | `test_archived_deleted_or_unreadable_sends_nothing_and_can_go_on_later`, `test_no_other_project_stands_in_for_a_deleted_or_archived_one`, `test_another_name_of_the_same_folder_finds_the_project`, `test_factory_project_level_postgres.py` |
| A stop is lost because the process was not ready yet | A stop that is there when the process begins counts | `test_a_stop_before_the_process_was_ready_counts_for_work_that_the_page_asked_for` |
| The page shows a key from a change | A change with text shaped like a key is withheld as a whole | `test_a_change_that_holds_a_key_is_withheld` |
| A pull request sends more than the person saw | One commit to one new branch from an empty repository; the base must already be on GitHub; every commit is searched for keys; a public repository takes only a `PUBLIC` plan of a `PUBLIC` project | `test_pull_request.py` |
| GitHub changes between the confirmation and the push (public, renamed, replaced, archived) | Read again right before the push and right before the draft: same id, name and default branch | `test_a_repository_that_changes_while_the_person_reads_gets_nothing` |
| The pushed branch steers GitHub, or runs there with the repository's secrets | Files that GitHub or a build service obeys are refused in every commit. The confirmation and the page say that existing workflows can run the code | `test_a_change_of_what_github_runs_is_not_sent`, `test_what_steers_github_is_named` |
| A page registers a lower project near a stricter one to lower the level | Every project around, at or inside the folder counts, by name and by where links lead | `test_a_project_made_by_a_browser_session_cannot_lower_the_level`, `test_a_folder_inside_that_became_a_link_still_counts` |
| A discard comes while a decision is carried out, or while its file is being replaced | The discard ends the check or review and the request stays open; no call begins; a file in use is read again | `test_a_discard_ends_a_decision_too`, `test_a_wish_that_is_just_being_written_is_read_a_moment_later` |
| The server is killed while a run works | The closed input ends the process and everything below it | `test_nothing_survives_a_server_that_is_killed` |
| The process that watches a check is killed or frozen, so that nobody keeps the time limit | Windows: closing the Job Object ends the check. Linux: the kernel ends it with its parent, and systemd ends the scope some 30 seconds after the limit in any case. Without systemd no check runs at all | `tests/unit/test_end_with_parent.py` |
| The text of a GitHub issue gives orders, hides something or passes for the person's words | `pados factory issue`: cut to a size, invisible characters removed, only as quoted lines of the goal. Paths, checks, level and commit never come from it; a key in the title, the body or one of the first 20 comments (read only with `--comments`) refuses the draft, also in a part that the size cuts off; later comments are neither quoted nor searched. The placeholder in the task must be replaced before approval can be asked for, which is a reminder and no proof that a person wrote the task. The plan needs the normal approval; that it came from an issue is shown there, at each decision and before a pull request, and kept in the run, also when the quotation marks were edited away. **Remaining:** that quoted lines are data is a request to the agents, not a barrier | `test_github_issue.py` |
| A program that answers for GitHub never stops writing | One answer of `gh` has at most 4 MB and two minutes; the program is ended then | `test_a_program_that_never_stops_writing_is_ended`, `test_an_answer_of_github_has_a_limit` |
| A pull request merges, overwrites or speaks for somebody | Draft only, no force, never the default branch, typed confirmation; text of a plan is a code block | `test_pull_request.py` |

A session can use the local model, write plan drafts and start or stop **approved** runs. A stolen session can thus spend
the agent calls that a person already approved, or discard a run; it cannot widen a plan. `gh` runs with the user's own
GitHub sign-in and is trusted like the two agent programs. Tasks a model suggests for a goal are checked against a schema,
shown as a draft and stored only when a person saves the row; memories given to a model step are confirmed ones of the
same project within the model's classification ceiling, and the run lists them.

Remaining risk of a pull request: workflows that exist in the repository run the pushed code; what they may do is decided
there. Remaining risk of the level: a call that already runs is not ended when the level is raised, and a repository that no
project is registered for (also a clone or worktree of a registered one in another folder) goes by the plan's own level,
which the approving person sees.

A Job Object bounds and ends processes. It is not a file or network boundary; the AppContainer is, and it is tested
separately. Remaining risk: the two agent programs run with the user's account and are trusted to honour their switches;
prompts and requested files go to their cloud services; kernel and hypervisor vulnerabilities. A program that already runs as the owner is outside this model: it can type into a
pseudo-terminal, and it can edit the run's records and the database. The factory is therefore not a place for arbitrary
untrusted agents. Reviews and evidence:
`DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`.

## Language servers (`src/pados/packs/language_servers`, 2026-12-24)

A language server (Pyright, basedpyright, TypeScript) is an **untrusted program**, although the owner installed and allowed it: it reads files of a
project that may be hostile, and a mistake in it can be used by them. Protected: the project, the other files of the person, the network, PADOS itself
and the claim that a result is complete. It uses the sandbox of section 10, without any change to it.

| Threat | Control | Test |
|---|---|---|
| A project, a model or a request names the program | Closed table with fixed arguments; only a person at a terminal allows a server, checked before anything is copied or runs; a program inside the checkout around the current folder is refused | `test_allowing.py` |
| The program changes after it was allowed | PADOS runs its own copy, named by the SHA-256 of all its files and checked before every run; the approval names version and SHA-256 | `test_the_approval_shows_the_exact_server_and_a_later_change_stops_the_step`, `test_a_changed_copy_of_the_server_does_not_run` |
| The server reads other files, connects, or leaves a process | Sandbox, tested before every run; it sees only a copy of the source files, without `.git`, settings, packages, links and files with text shaped like a key | `test_a_hostile_server_reaches_nothing_and_leaves_nothing` |
| Settings or plugins of the project run code or steer the answer | They are never copied; PADOS uses fixed settings | `test_only_plain_source_files_of_the_language_are_taken` |
| On Linux the server writes in its copy: pipes, links to devices or to files of the person, huge or added files | Every step is opened without following links, the opened file is judged, and at most the expected size is read; the copy must hold exactly the files of PADOS, its settings included. Otherwise the answer is refused | `test_copy_check.py`, `test_a_copy_the_server_exchanged_is_refused_without_being_read` |
| It leaves files that cannot be deleted, to stop later runs | A new folder for each run; removal gives the rights back, on Windows also after a folder was closed with an access list. The same function serves the checks of a project. A folder that still stays is in nobody's way; only more than 8 of them stop the work, with the full path. A folder with an entry against its owner needs an administrator | `tests/dev_factory/test_workplace.py`, `test_what_a_server_leaves_does_not_stop_the_next_run` |
| It still runs while its folder is removed, after PADOS was killed or a person cancelled, and exchanges a folder for a link to files of the person | Removal never uses a path twice: each folder is opened below its parent without following a link, and is judged, given rights, read and emptied through that open folder (descriptors on Linux, handles on Windows). It ends after 30 seconds for all folders together, each gets a share, and every try leaves less, however deep the folders lie. Whether the program still runs then is a matter of the sandbox, section 10 | `test_a_program_that_exchanges_folders_for_links_reaches_nothing_outside` |
| Its answers attack PADOS or the reader | Limits for frames, depth, number and size; a closed list of answers to its requests; places only in copied files; invisible characters are shown as codes; folders of this computer are hidden, also in a URI | `test_conversation.py`, `test_untrusted_answers.py`, `test_shown_places.py` |
| A result looks complete and is not | The name must be one identifier that stands at the place; every file is asked twice; files that were left out, not opened, not confirmed or not answered, and linked folders make it "partly done"; uses outside of the project are counted | `test_in_the_sandbox.py` |

**Not protected.** The server decides what it says: a hostile one can hide a use, invent a problem or name a wrong line inside the project, and PADOS can
only show whose answer it is. The proof with a small example at `allow` shows that a server works, not that it is honest. The published npm package is not
compared with a signature. PADOS does not notice that a server got worse with an update; only that it changed. The sandbox shares the kernel with this
computer: weaknesses of Windows, Linux or the processor are outside this model, as in section 10. Source files that hold a secret in a form that the
scanner does not know reach the server, which has no way to send them, but its messages can repeat them in the result. Files that change in
the project while a run works are not noticed; the result names the SHA-256 of what was looked at.

## Knowledge, chat, model servers and backups (2026-12-23)

| Threat | Control | Test |
|---|---|---|
| A project learns that another project has the same document, or reads it | Every read starts from the association of the asking project; content is stored once, but its existence is not told | `tests/integration/test_project_knowledge_postgres.py` |
| A document lowers or loses its level and reaches a model | The highest level counts, also after removal; asked again before each request and each retry; the history is cut at the first answer that may not be sent | `tests/integration/test_chat_postgres.py`, `tests/chat/test_chat_text.py` |
| Text in a document gives orders | The chat has no tool and no writer of work, approvals, memory or documents; answers are labelled unverified | `test_an_instruction_in_a_document_triggers_nothing` |
| A summary carries an order or restricted text into a new conversation | It is data in a frame that its text cannot close, never a source or an instruction; a person reads it first; it keeps the strictest level and all sources of what it covers, and is held back like an answer | `tests/chat/test_continuation.py`, `tests/integration/test_chat_continuation_postgres.py` |
| Another program answers in place of a model server | Exact address `127.0.0.1`; the listener must be the process PADOS started, or its child | `tests/runtime_plane/test_lifecycle.py` |
| A crafted document exhausts or escapes the reader | A contained process with memory and time limits; no entities, no extraction to disk | `tests/project_knowledge/test_extraction.py` |
| A backup is read, changed or exchanged | Argon2id and AES-256-GCM in chunks bound to their order; checked bytes only go to PostgreSQL. An unencrypted backup is **not** authenticated | `tests/integration/test_backup_restore_postgres.py`, `docs/operations/BACKUP_FORMAT.md` |
| A crafted backup writes outside its folder or points at the live installation | Names and places are checked for both kinds of path; all stored paths move into the restored files | `tests/install/test_backup_places.py` |
| Removing old versions deletes one that an answer or result just began to name | The list is computed again when the content and version locks are held; a difference removes nothing. Files are searched before databases. **Remaining:** the references are in other databases and in files, and the second search reads them one after another. A reference that is committed (or, for a file, written) to a place already read, at any time until the removal commits, is not seen. This window covers the whole second search, which can take minutes with much data. It then names a version that is gone; no other project loses content | `tests/integration/test_library_safety_postgres.py` |
| The list of versions that stay tells a project what another one holds | A file digest counts only in rows that belong to the asking project, by column or through their parents, and in files of its jobs and results; ids of evidence and documents belong to one project. A digest in a record without a project is not counted | the same, `tests/project_knowledge/test_mentions.py` |
| Clean-up deletes something the owner did not see | Bound to the hash of the preview; links are not followed; artifacts are never in it | `tests/operations` |

Accepted: programs of the same account of the operating system are not a boundary; on loopback only `/health`,
`/health/live`, `/health/ready`, `/ready`, `/metrics` and the sign-in routes answer without a credential.

## Local routes, removals and Windows workers (2026-12-24)

**Local routes.** Until 2026-12-24 the console's own `/api` pages, the corpus routes and the graph API answered every
local caller without a credential. All of them now need the control token or a paired session with that route in its
scope; the graph API needs the control token itself. There is no switch that turns this off. A request whose `Host` is
not a loopback name is refused with 403 `HOST_NOT_ALLOWED`, so a name of another site that points to this computer
(DNS rebinding) reaches nothing. Tests: `tests/security/test_local_route_credentials.py`.

**Removals.** A document that is removed from a project disappears from search, evidence and relationships, and its
stored text is deleted when no project uses it. Three copies stay: answers in earlier chats with the short passages
shown beside them (up to 400 characters each, deleted with the conversation), backups that already exist, and the
person's own file. The page says so before the removal. An actor whose identity binding is gone is refused at the next
request; the bindings are read when the server starts. An interrupted removal of an expired upload is found and
finished by the next cleanup.

**Document workers on Windows run in an AppContainer (2026-12-24).** The readers of every imported format, the page renderer
(PDFium 161 through `pypdfium2`, native code that reads the hostile file itself) and Tesseract start in a container without capabilities, inside the Job Object they had before. The container code is the one
of the development factory, moved to `pados.execution.app_container`.

| A document that takes over its reader tries to | What stops it | Tested in |
| --- | --- | --- |
| hold an import for hours with a scan of many pages | all pages of one scanned PDF together have 30 minutes (`PADOS_KNOWLEDGE_OCR_MAX_SECONDS`), looked at before each page, so the last one can take its own few minutes more; a person can cancel a running import (2026-12-25) | `tests/project_knowledge/test_extraction.py` |
| connect, send, look up a name, loopback included | no network capability | `tests/unit/test_contained_documents.py`, with a control that succeeds without the container |
| read or list the user's files, PADOS's records, another document | the access lists: a container opens only what names it | same |
| write to the user's files or to its own program | the same; the program copies are read-only for containers | same |
| start a program | one process in the Job Object | same |
| see the screen, the windows or the clipboard | the background window station of the sign-in, which has no screen, and the limits of the Job Object; the station of the person refuses it (2026-12-25). The background station is shared: see below | `tests/unit/test_contained_screen.py`, with a control |
| fill the disk | the run ends above 256 MB or 2000 files, checked four times a second: the bytes that the job wrote, and the size of everything in the folder of the container with every stream of its files and folders, also while they are open and mapped. Every stream counts as a file, so thousands of empty ones do not slow the measurement down. What can not be measured counts as too big. Behind that it ends when less than 1 GB of the disk is free and more than 256 MB went during the run. Another program can cause that as well, so the person then reads that the disk is full (`KNOWLEDGE_DISK_FULL`, can be tried again) and not that the file is too large. The registry branch of a container was not measured (2026-12-25) | `tests/unit/test_contained_screen.py` |
| leave something for the next document | each run has a container of its own, deleted with its folder; what a killed PADOS left goes at its next start | same |

- **The window station is shared.** Without administrator rights Windows gives a sign-in one station besides that of the person, and does not
  let PADOS name one of its own (tried: access denied). Other background programs, such as the sandboxes of browsers, use the same one, and
  its access list is the one of whoever came first. PADOS reads that list and starts nothing when containers lack the rights
  (`SANDBOX_DESKTOP_UNAVAILABLE`, `KNOWLEDGE_DESKTOP_UNAVAILABLE`). A contained program sees the names of the other desktops there, and can
  open those whose own access list lets containers in, with every right that the list gives (0xf00ff was seen). Tried on such
  a desktop with a window of a test program: the contained program can move there, make a window of its own, change the access list of the
  desktop when the list gives that right, and find out whether a window with a title that it knows exists. The Job Object refuses it to
  read that window, to change it or to send it a message. The desktop of the person stays closed.
- A container cannot read a Python or Tesseract in a user profile. PADOS copies the program files once to `cache/contained` in
  its home, or in the checkout when it runs from its source (about 70 MB for Python, plus Tesseract and the chosen languages). Every container of this user's computer can read
  them; they hold no user data. An update makes a new copy, and a copy that no running PADOS
  uses is then removed.
- The copy holds the SHA-256 of its files. PADOS checks them once in each start, and again when a program of the copy does not
  start; a damaged copy, or one with a file that does not belong there, is made again.
- Where Windows makes no container, or the copy cannot be made, **no document is read**. The import says so. There is no way to
  go on without the container. An elevated PADOS starts no reader, as before.
- **The worker can read the user's part of the registry** (`HKEY_CURRENT_USER`), except keys that a program closed: the
  environment variables of the account (`HKEY_CURRENT_USER\Environment`, where some people keep access keys), and settings and names of installed
  programs. Windows opens these keys to every container. Its stricter kind of container needs the right to read exactly these keys
  before Python starts in it, so it closes nothing here (tried 2026-12-25). The worker has no network, so what it reads can leave only inside the
  text that it answers, which is then stored as text of that document. Keep no secret in the environment variables of the account. Status: OPEN (low).
  It can write nothing there.
- What the worker can still do: use its memory, time and processor share, write into the folder of its own container during the
  run, and answer wrong text. Its answer is checked data, never an instruction.
- Not in a container: an OCR engine binding that an operator configures in code (it may need its own files or a GPU), MCP
  servers, and the model worker below. They keep the Job Object.

**On Linux the same programs close themselves in (2026-12-25, `pados.execution.linux_boundary`).** Before, they had the limits of the
kernel, no new process, no new privileges and the end with a killed PADOS, but could read what the user can read, change and empty the
user's files, and connect. Now each of them sets two more things on itself before it reads the document. Neither needs root or
another program, and neither can be taken back:

| A document that takes over its reader tries to | What stops it |
| --- | --- |
| read or list a file of the user, `/etc/passwd`, `/tmp`, a link that leads out | Landlock: only the program folders can be read (the Python of PADOS, the libraries and fonts of the system; for Tesseract its own folders and the language data). A folder that is or holds the home folder is never opened |
| write, make, rename, remove, empty a file; change its rights, times, attributes or flags; lock it | Landlock and the system-call filter; there is no work folder, the document comes on standard input |
| connect or listen (TCP, UDP, Unix, abstract), look up a name | the system-call filter refuses every socket; Landlock adds TCP and abstract sockets where the kernel knows them |
| learn the names of new files, the attributes of a file | the filter: no watching of folders or of the disk, no reading of attributes |
| start a program or a process, become another program, one in memory included | the filter and `RLIMIT_NPROC`. Tesseract is started by the launcher after the boundary is set and could only become itself or the loader of the system again, inside the same boundary |
| read the memory, environment or descriptors of PADOS through `/proc`, change its limits | `/proc` is closed; the filter refuses the calls |
| send PADOS or another program a signal, also through the kernel (the owner of a pipe) | the filter, which allows six commands of `fcntl` and five of `ioctl`. Landlock refuses signals only from Linux 6.12 on |
| live on after a killed PADOS | the filter refuses to switch that off |
| use a descriptor that came along | everything but the three standard ones is closed |

Tests: `tests/security/test_linux_boundary.py`. Every reader is started as PADOS starts it, with a parser that attacks, and a control shows that the
same tries succeed without the boundary. The tries also run with what Landlock knew in Linux 5.13, 6.2 and 6.10, where the filter alone
holds the rest; that is set by the test, no such kernel was used. Run on Ubuntu 24.04 (WSL, kernel 6.18, Landlock 7) and in a container of Docker with its
usual rules, there also with the Tesseract 5.3.4 of Ubuntu.

- **When the kernel lacks Landlock or seccomp, no document is read**, as on Windows without a container. The import says
  `KNOWLEDGE_LINUX_BOUNDARY_MISSING`; `/health/ready` (`document_readers`) and `pados doctor` name the part. Landlock came with Linux 5.13 and can be
  switched off; the filter exists for x86-64 and arm64. There is no way to go on without it.
- What stays possible: to ask whether a file with a known name exists, and its size, times, owner and rights (Landlock does not cover that); for
  Tesseract also where a link points to, because the loader of the system finds libraries that way; to read the
  program folders and what every program may know of the computer (its name, kernel, memory and load); to use memory, time and processor share; to
  answer wrong text.
- The filter is a list of what is refused. A call that is newer than Linux 7.4 does not exist for a reader until somebody has looked at it.
- Not closed in: an OCR engine binding of an operator and MCP servers. macOS has neither part, and no package.

**The model of search by meaning runs in a worker (2026-12-24, DI-1).** Before, it ran inside the server. It gets the pinned model
files and texts, and an environment without the user's settings. On Windows it is not in a container: it could read what the user can read, the registry and the screen included. The kernel limits its memory, a text without an answer within
60 seconds ends it (a start has up to 10 minutes), and it ends with PADOS. It answers one request at a time by number; any other line ends it, and PADOS waits for
no pipe that it holds. It starts again with the next text, but after three failures within ten minutes search
goes on by words for a while. Passages have a count of their own, and a text that ends the worker twice is skipped from then on, so a
hostile document does not take the search by meaning from the others. On Linux a system-call filter denies new sockets and new processes. On Windows connections are refused only inside
Python, and it can read what the user can read: native code of ONNX Runtime that a text takes over could still connect.
Status: OPEN (medium) for Windows. An AppContainer is possible with the same code but needs readable copies of the engine and of
the model (some 0.4 GB), and long-lived processes in it are not tested.

## Accepting results on this computer (2026-12-24)

The Control Center can now accept a result with a security key of the owner. The decision path did not change; new are the
key registry, the confirmation at a terminal (first key) or with an active key (every other one), and the page at `http://localhost:<port>`. Attacks, answers and what remains:
[identity threat model, K1 to K13](../identity/THREAT_MODEL.md#security-keys-2026-12-24).

`pados remote init` listens on this computer only. Another address must be named, must be private, and needs an https
origin with a host name; a public address or plain http is refused. The file holds the hash of the access code. The console
listener offers only the Remote console, not the pages of the Control Center.

## Findings

| ID | Sev | Surface | Description | Evidence | Fix / recommendation |
|---|---|---|---|---|---|
| F-01 | MEDIUM | Remote upload | Chunked body (no Content-Length) buffered fully before any size check | `routes.py` pre-fix `await request.body()` | FIXED: `bounded_body` (`routes.py:32`); test `test_chunked_upload_cannot_bypass_the_body_cap` |
| F-02 | HIGH | Sandbox | Output names `../..`/absolute wrote outside the outbox, onto the host. Input names allowed drive/ADS/device/empty forms | pre-fix `adapter.py:101-112` | FIXED: `_plain_name` (`adapter.py:38`); `test_sandbox_output_*`, `test_sandbox_input_names_*` |
| F-03 | MEDIUM | Bulk inbox | TOCTOU: a symlink swapped in after `lstat`/`resolve` was followed by `read_bytes` | pre-fix `staging.py:213-219` | FIXED: now `_snapshot_checked_file` (`staging.py:332`); `test_bulk_inbox_symlink_swapped_in_after_the_check_is_not_followed` |
| F-04 | MEDIUM | Compute node | The node credential is sent as a cleartext Bearer value and is also the HMAC identity key, so one sniffed request defeats identity proof. The descriptor is not covered by the proof | `registry.py:150`, `identity.py:50` | FIXED (2026-12-24): HKDF-SHA256 derives one key per purpose; the node sees only `v2.<derived>` for sign-in, never the shared secret or the proof key (`compute_node/identity.py:67`); no fallback to v1. `tests/security/test_node_key_separation.py`. Off loopback PADOS and the node use only https (`compute_node/config.py:209`, `compute_node/transport.py:124`). A device added with its join code is pinned to the one certificate that the code names. A registration written by hand without `tls_certificate` accepts any certificate that the certificate authorities of this computer's system vouch for; `pados node list` names it `NOT_PINNED`. Still open: the response body is not covered by the proof (SH-N10) |
| F-05 | HIGH | Home Base | Deployment guard checks the configured bind host, not the actual listening socket | `app.py:140`, `deployment.py:70` | FIXED (cc13fa0 + CR-05): guarded launcher `remote/serve.py:31-100` binds and attests the socket (`deployment.py:114`). Non-loopback requests require the attestation and the attested address and port (`deployment.py:145`, `routes.py:57`) |
| F-06 | MEDIUM | Release | Release secret scan fails at base on lifecycle files (enum value literals) | `release/package.py:75`; `tests/security/test_p6_6_adversarial.py -k release_zip` | FIXED for the packages built from this repository: secret scan and public export check pass; `ALLOWED_LOCAL_DEFAULTS` was not widened |
| F-07 | MEDIUM | Memory | Raw terminal output (ANSI/OSC/C0/C1) and GitHub/Slack/AWS token shapes accepted by memory candidate/event writes | pre-fix `memory/security.py:13-32` | FIXED: `assert_memory_content` (`memory/security.py:36`); `test_raw_terminal_output_cannot_enter_memory`, `test_secret_material_cannot_enter_memory` |
| F-08 | MEDIUM | CI | Actions pinned by mutable tag (`@v4`, `@v5`) | `.github/workflows/ci.yml:17-27` | CLOSED: every external action is pinned by commit SHA; `release/workflow_policy.py` refuses anything else |
| F-09 | MEDIUM | Dependencies | `pip install -c requirements.lock` is not hash-checked | `ci.yml:20` | FIXED (2026-12-24): every workflow installs from `requirements-ci.lock` with `--require-hashes`; `scripts/release/hashed_lock.py --check` keeps it equal to the plain lock; `python-audit` in `security.yml` scans the locks |
| F-10 | LOW | Worker shell | `target` starting with `-` becomes an option (`--fix`, `-p<plugin>`). The production caller passes no target today | `worker/command.py:80-84` | FIXED (cc13fa0): a leading-dash path is passed as `./<path>` (`worker/command.py:86`) |
| F-11 | LOW | Staging | No per-actor quota; identical bytes stored once per upload; no purge | `staging.py:154-176` | FIXED (2026-12-24): 500 files and 1 GiB for each actor, 4 GiB in total (`StagingQuota`, `remote/staging.py:54`); identical bytes are stored once; expired uploads go with `pados storage cleanup` |
| F-12 | LOW | Remote auth | No rate limit or lockout on failed proofs | `routes.py:59-65` | FIXED (2026-12-24): 10 failures for an address and actor, 40 for an address, in 5 minutes, then 429 with `Retry-After` (`remote/sign_in_budget.py`). In memory: a restart resets it |
| F-13 | LOW | Remote auth | Proof hashed with unsalted SHA-256; a weak operator-chosen proof is offline-guessable from the config | `auth.py:95`, `control/security.py:13` | ACCEPTED_RISK when proofs are generated with at least 128 bits of entropy; recommend a generator command and documentation |
| F-14 | LOW | Remote | `/nodes` and `/mission-control` are not project-scoped | `routes.py` `node_status`; `app.py:62` | FIXED (2026-12-24): `compute_node_visibility(projects=...)` keeps authorized nodes whose `project_ids` admit a project of the actor and names only allowed models and capabilities. A node open to every project (`*`) is shown to every actor that has a project. The classification ceiling of a node is not part of this view |
| F-15 | LOW | Remote ledger | `threading.Lock` only: multi-process appends can fork the hash chain. The in-flight guard is per process | `ledger.py:22-40` | FIXED (cc13fa0: OS file lock; CR-05: persisted claims `ledger.py:159`, `service.py:183`) |
| F-16 | INFO | Remote ledger | Truncating the ledger tail is undetectable and makes an intent_id re-dispatchable (requires host file write, out of scope per #4) | `ledger.py:55` | Recommend a periodic anchored head (audit chain) |
| F-17 | LOW | Compute node | Link-local (incl. `169.254.169.254` metadata) is accepted as LAN by design | `config.py:104` | ACCEPTED_RISK (operator-authored registry, fixed path `/capabilities`); recommend denying the metadata IPs |
| F-18 | LOW | Memory | `record_decision` and `register_markdown_source` use the weaker `assert_no_secret` | `memory/service.py:151`, `memory/service.py:727` | FIXED (2026-12-24): both use `assert_memory_content` (`memory/service.py:157,747`); `tests/security/test_persisted_content_checks.py` |
| F-19 | LOW | Lifecycle/remote | (a) Ledger `context=` field trips the prohibited-name rule. Verified: it is the fingerprint summary only, allow-listed by name. (b) READ outcomes ledgered compact rows incl. goal text | `service.py:137`, `service.py:95` | (a) VERIFIED by `test_ledgered_context_is_the_fingerprint_summary_only`; (b) FIXED by `test_status_reads_do_not_copy_projection_rows_into_the_intent_ledger` |
| F-20 | LOW | Product loop | `_run_context_payload` persists `bounded_context` without `assert_minimized` | `product_loop/service.py:652` | FIXED (2026-12-24): a context that is not minimized is refused before a run exists, and the stored copy is redacted (`product_loop/context_guard.py`) |
| F-21 | MEDIUM | Backup | Plaintext dump, no hash, one DB only, no object store, default-credential fallback | `scripts/backup.ps1:20-46` | CLOSED for the product: `pados backup` covers every database and store, has a SHA-256 manifest and can encrypt (`install/backup*.py`); `scripts/backup.ps1` calls it. Its Docker branch, which wrote one plain dump, is retired since 2026-12-25 and refuses |
| F-22 | LOW | Connectivity | Future snapshot reported fresh; a naive timestamp raises TypeError | `connectivity/config.py:91` | CLOSED: a future-dated or naive snapshot counts as stale (`connectivity/config.py:178`) |
| F-23 | LOW | Compute node | Private-host check used `ipaddress.is_private`, which admits 6to4/Teredo/NAT64 and reserved ranges and varies by CPython patch | pre-fix `config.py:97-110` | FIXED: explicit allowlist (`config.py:104`); `test_private_host_check_is_an_explicit_allowlist` |
| F-24 | LOW | Compute node | Node error detail persisted verbatim (credential echo); an over-long reason crashed probes and routing | pre-fix `registry.py:162` | FIXED: `_error_code` (`registry.py:172`) |
| F-25 | LOW | Compute node | Future/naive probe timestamps were treated as fresh or crashed visibility | pre-fix `visibility.py:50-56` | FIXED (`visibility.py:52`) |
| F-26 | LOW | Remote | Concurrent same-`intent_id` requests could both dispatch when the port awaits (latent: current ports do not yield) | pre-fix `service.py:136-142` | FIXED: `INTENT_IN_FLIGHT` |
| F-27 | LOW | Remote auth | Actor registry silently ignored plaintext credential fields | pre-fix `auth.py:52-66` | FIXED: `REMOTE_PLAINTEXT_CREDENTIAL_FORBIDDEN` |
| F-28 | MEDIUM | Enterprise | Revoked text was not part of `unauthorized_texts`, so the output leak guard passed copies of revoked evidence | pre-fix `pipeline.py:228-232` | FIXED (`pipeline.py:228`); `test_revoked_text_is_part_of_the_output_leak_guard` |
| F-29 | LOW | Enterprise | `HttpReranker` accepts any endpoint (no private/userinfo check); not constructed from config today | `rerank.py:105-120` | FIXED (2026-12-24): the constructor refuses an endpoint that is not private or carries credentials (`enterprise/rerank.py:124`). It still has no caller |
| F-30 | INFO | Repo | `ruff check src tests` fails at base on `tests/consolidation/test_phase2_context_resolver.py:150` (E731) | ruff output | FIXED: `ruff check src tests` finds nothing (2026-12-24) |

### Fixer round 1: independent review CR-05 (all ten findings accepted)

| CR-05 | Sev | Fix (file:line) | Regression test (`tests/security/test_hardening_cr05.py`) |
|---|---|---|---|
| F-05 | HIGH | `scope["server"]` is the connection's local address, not the listener bind. Guarded launcher `remote/serve.py:31` (`bind_listener`) and `:75` (`serve`); attestation `deployment.py:114`; request check `deployment.py:145`, `routes.py:57`. A plain uvicorn launch is loopback-only | `test_cr05_plain_uvicorn_launch_never_serves_the_overlay`, `test_cr05_launcher_refuses_*`, `test_cr05_attested_launcher_serves_only_its_verified_socket`, `test_cr05_attestation_requires_*`, `test_cr05_real_launcher_socket_end_to_end_on_loopback` |
| INTENT-DUPLICATE | HIGH | Persisted `CLAIMED` record under the ledger lock before dispatch (`ledger.py:159`), checked by `service.py:183`. Released only when refused before any authority port is called (`service.py:195`). A claim with no outcome past its lease returns `INTENT_CLAIM_UNRESOLVED` | `test_cr05_two_instances_sharing_a_ledger_dispatch_an_intent_once`, `test_cr05_claim_is_atomic_across_processes`, `test_cr05_claim_left_by_a_crash_*`, `test_cr05_port_failure_after_dispatch_keeps_the_claim`, `test_cr05_refusal_before_dispatch_releases_the_claim` |
| INBOX-OPEN | MEDIUM | `O_NONBLOCK\|O_NOFOLLOW` open, fstat and inode check, then a bounded copy into a PADOS-owned snapshot. A size/mtime change refuses the file (`staging.py:237`) | `test_cr05_fifo_swapped_in_*`, `test_cr05_inbox_file_modified_while_copied_is_refused`, `test_cr05_inbox_registers_the_snapshot_*` |
| SANDBOX-WINDOWS | MEDIUM | Trailing dot/space refused; device stem checked after normalization (`adapter.py:38`); case-insensitive collisions across inputs and outputs (`adapter.py:51`) | `test_cr05_windows_normalized_*`, `test_cr05_case_insensitive_collisions_*` |
| UPLOAD-BUFFER | MEDIUM | Size checked before the chunk is copied (`routes.py:33`) | `test_cr05_single_oversized_chunk_*` |
| NODE-REASON-LEAK | MEDIUM | Descriptor reasons mapped to local codes plus descriptor-validated identifiers; the persisted descriptor carries the mapped reasons; only the code is logged (`registry.py:154`) | `test_cr05_descriptor_reasons_are_mapped_to_local_codes` |
| NODE-ERROR-SCHEMA | MEDIUM | An error body must be an object with a short string `detail` (`registry.py:136`); a success body must be an object (`registry.py:206`) | `test_cr05_malformed_node_responses_become_local_error_codes` |
| BACKEND-URL | LOW | `private_http_url` parses with `httpx.URL` (scheme, userinfo, query/fragment, port, allowlisted host) and returns the parsed form the client uses (`config.py:132`). Also used for registrations | `test_cr05_backend_endpoints_*` |
| LEDGER-LOCK-PATH | MEDIUM | No-follow opens with a regular-file check (`ledger.py:61`); lock is 0600, owned by the uid, `nlink==1` (`ledger.py:120-140`); world-writable non-sticky directory refused (`ledger.py:98`). Protected directory documented in `docs/remote/REMOTE_OPERATIONS_V1.md` | `test_cr05_ledger_and_lock_links_are_refused`, `test_cr05_lock_is_private_and_unreplaceable` |
| ACTOR-PLAINTEXT | LOW | Recursive plaintext check over the whole config, with project-id-keyed maps treated as data (`auth.py:45`); closed actor-row schema (`auth.py:57`) | `test_cr05_nested_plaintext_*`, `test_cr05_actor_rows_have_a_closed_schema`, `test_cr05_project_ids_used_as_keys_*` |

Residual. Probe freshness tolerates up to 60 s of forward clock skew (`visibility.py:78`); only
timestamps further in the future count as stale. On Windows the inbox has no `O_NOFOLLOW` or
`O_NONBLOCK`, so it relies on the lstat, inode and size/mtime checks. The ledger lock owner check is
POSIX-only.
