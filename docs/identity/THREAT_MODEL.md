# PADOS Unified Identity & Session: threat model

Scope:

- **Phase 1:** device pairing and server-side sessions for the Local Control Center.
- **Phase 2:** OIDC sign-in with PADOS actor and project-role mapping.

Method: STRIDE over the assets and trust boundaries below. Every control names the test that proves it. Test files
are under `tests/identity/`, and E2E steps come from `scripts/dogfood/identity_e2e.py`. The full inventory is in
[`SECURITY_TESTS.md`](SECURITY_TESTS.md).

## Assets

| Asset | Where | Sensitivity |
| --- | --- | --- |
| Control token | `runtime/local/control.token`; its hash is in `.env` | Full local control-plane authority |
| Pairing code | CLI output, typed once into the browser | Becomes a session within 5 minutes |
| Device session id | HttpOnly cookie `pados_session` (or `__Host-pados_session`); SHA-256 in the store | Control-plane authority until expiry or revocation |
| Actor session id (OIDC) | HttpOnly cookie `pados_actor`; SHA-256 in the store | Only the role-gated actor surface |
| CSRF value | Page memory; HMAC of the session id under the server key, never stored | Needed for every state change |
| Server key | `<store>/server.key` | Derives CSRF values and the control-token binding |
| Session store | `<store>/sessions.json` (hashes only); directory with a protected DACL (Windows) or 0700 (POSIX) | Device, session and OIDC state validity |
| OIDC client secret | An environment variable named by the config (the config holds only a reference) | Exchanges authorization codes |
| OIDC state, nonce, PKCE verifier | State hashed in the store; nonce and verifier HMAC-derived from the state | Login integrity |
| Actor bindings and project roles | `PADOS_IDENTITY_ACTORS_CONFIG` | Who may view, contribute or approve |
| Security keys (public keys) | `<store>/acceptance-keys.json`, owner-only and sealed | Which keys can accept a result |
| Step-up proofs | Existing PostgreSQL store (unchanged) | Result acceptance |

## Trust boundaries

1. **Browser page and the loopback API.** The page is same origin through the Vite proxy or the API's own origin.
   Everything the browser sends is untrusted input.
2. **Other local processes and users and the loopback API.** Any local process can reach loopback, so **loopback is
   not identity**.
3. **CLI and API.** The CLI proves possession of the control token, which needs OS file access.
4. **API and OIDC provider.** Traffic is HTTPS only. Discovery documents, JWKS and the token endpoint are untrusted
   until validated.
5. **Session layer and Core authority.** A session alone never enters the step-up, CAS or ScopeVersion chain. A paired
   browser may start a decision; only an assertion of a confirmed key completes it.
6. **Browser and terminal.** A browser can create a key. Only a person at a terminal of this computer makes it count.

## STRIDE

| # | Threat | Control | Proof |
| --- | --- | --- | --- |
| S1 | Another local process or user calls `/control` as the operator | Needs the control token or a paired session; loopback alone grants nothing. Pairing needs a code minted with the token. | `test_control_routes.py::test_session_writes_are_refused_without_every_rule`; E2E `refusals_with_closed_codes` |
| S2 | Pairing code brute force | About 50-bit code, 5-minute life, at most 30 failures per 60 s (about 150 guesses per code) | `test_pairing.py::test_the_global_failure_limit_pauses_pairing_briefly`, `::test_wrong_and_unknown_codes_are_indistinguishable` |
| S3 | Session fixation | The server only issues ids itself. A preset cookie is never adopted. `/pair` revokes a presented session and issues a new id. | `test_sessions.py::test_fixation_a_preset_cookie_is_never_adopted`, `::test_pairing_with_a_valid_cookie_revokes_it_and_issues_a_new_id` |
| S4 | Stolen session cookie | HttpOnly; absolute and idle expiry; per-device revoke; logout; a session cannot mint pairing codes | `test_pairing.py::test_a_session_cookie_cannot_mint_pairing_codes`; `test_sessions.py::test_absolute_expiry`, `::test_idle_timeout_slides_on_use`, `::test_revoking_a_device_revokes_its_sessions`; E2E `idle_expiry`, `device_revoke_kills_other_devices_session` |
| S5 | OIDC identity confusion (reused email, mixed tenants) | Identity is `(issuer, subject)`; exact `iss` and `aud`; Entra tenant pinned, or `tid` restricted to an allowlist | `test_oidc_flow.py::test_same_email_with_another_subject_is_not_bound`, `::test_entra_multi_tenant_accepts_only_pinned_tids`, `::test_invalid_claims_are_refused` |
| S6 | Forged ID token | RS256 against the provider JWKS; `alg` pinned; `jwk`, `jku`, `x5u`, `x5c` and `crit` refused; the exact EMSA-PKCS1-v1_5 encoding is compared | `test_oidc_jws.py::test_only_the_exact_emsa_encoding_verifies`, `::test_headers_are_pinned`; `test_oidc_flow.py::test_signature_attacks_are_refused` |
| T1 | CSRF against writes | SameSite=Strict cookie; `Origin` allowlist; `X-PADOS-CSRF`; `Sec-Fetch-Site` check | `test_control_routes.py::test_session_writes_are_refused_without_every_rule`, `::test_csrf_of_another_session_is_refused`; E2E `refusals_with_closed_codes` |
| T2 | Tampered or readable session store | Owner-only from creation: on Windows an explicit protected DACL (token user SID + SYSTEM, inherited by every file) passed to `CreateDirectoryW`; on POSIX 0700/0600. Every load re-reads the owner and DACL (or mode) and fails closed with `IDENTITY_STORE_INSECURE`. Hashes only, atomic replace; a corrupt file fails closed; a linked file is refused. | `test_store_protection.py` (all); `test_store.py::test_corruption_fails_closed`, `::test_a_linked_store_document_is_refused`, `::test_a_damaged_server_key_fails_closed` |
| T3 | OAuth code or state replay or injection | Single-use state bound to a pre-auth cookie and to the provider; PKCE S256; nonce | `test_oidc_flow.py::test_code_and_state_replay_is_refused`, `::test_state_from_another_browser_is_refused_and_not_consumed`, `::test_pkce_verifier_mismatch_is_refused` |
| T5 | Another web app on a different localhost port drives the session (cookies are not port-isolated; the page is same-site) | Writes need an allowlisted `Origin`, the CSRF header and `Sec-Fetch-Site` same-origin/none; a read with a foreign `Origin` is refused; no CORS header, so other reads are opaque | `test_transport_and_cross_port.py::test_a_state_changing_request_from_another_localhost_port_is_refused`, `::test_cross_port_reads_are_refused_with_an_origin_and_opaque_without_one` |
| T4 | Forwarded headers flip HTTP to HTTPS (cookie variant) | `proxy_headers=False`; `X-Forwarded-*` ignored | `test_pairing.py::test_forwarded_proto_never_selects_the_cookie_variant`; `test_init_and_serve.py::test_serve_disables_proxy_headers_only_with_identity_on` |
| R1 | Unattributable actions | Session-authenticated requests log `device_id` or `actor_id`, never secrets | `test_secret_hygiene.py::test_secrets_never_reach_logs_or_other_responses` |
| I1 | Token or secret leakage | The raw control token never appears in a response, log, URL or browser storage. Codes, session ids and CSRF values are never logged. The OIDC client secret is held only by reference. | `test_secret_hygiene.py` (both tests); `test_oidc_secret_hygiene.py`; E2E `no_control_token_or_session_secret_leak`; web tests (no storage, no console) |
| I2 | Cleartext cookie beyond loopback | `__Host-` cookie with `Secure` on HTTPS; plain cookie only on loopback HTTP. A non-loopback `PADOS_API_HOST` refuses sessions unless `PADOS_IDENTITY_COOKIE_SECURE=always` (`IDENTITY_SECURE_COOKIE_REQUIRED`), and the loopback-binding rule still refuses: `pados serve` and every session path fail closed | `test_pairing.py::test_pair_over_https_sets_the_host_prefixed_secure_cookie`, `::test_pair_on_loopback_http_sets_the_plain_httponly_strict_cookie`, `::test_cookie_policy_never_is_refused_over_https`; `test_transport_and_cross_port.py::test_sessions_off_loopback_fail_closed_in_every_cookie_variant`, `::test_serve_refuses_to_start_sessions_off_loopback` |
| D1 | Flooding pairing or OIDC start | Pairing pause clears in 60 s; failures never burn codes. OIDC start limited to 10 per minute, at most 32 pending, never evicted. Discovery failures cool down. | `test_pairing.py::test_failed_attempts_never_burn_the_operators_code`; `test_oidc_hardening.py` (all) |
| E1 | A device session gains more than control-token authority | Same single dependency as the token; nothing on `/remote/v1` or graph-run | `test_control_routes.py::test_a_session_grants_nothing_on_the_remote_actor_surface`, `::test_graph_runs_still_require_the_control_token_header`, `::test_flag_off_ignores_the_cookie_and_answers_exactly_as_before` |
| E6 | A stolen or misused browser session writes memory, assembles context across scopes or renders projections to disk | Least privilege (design §3.8): a session may call only the allowlisted `(method, route template)` pairs, matched on the route template; everything else is `SESSION_SCOPE_DENIED`. Every `control_auth` route is classified by a test. The control token keeps full authority. | `test_session_scopes.py` (all; 61 cases) |
| E2 | A session or SSO login performs result acceptance | `decide_approval` still refuses (`RESULT_ACCEPTANCE_REQUIRES_STEP_UP`); step-up needs a WebAuthn proof bound to the candidate and ScopeVersion | `test_control_routes.py::test_a_session_cannot_decide_a_result_candidate_approval`; `test_oidc_actor_authority.py::test_an_oidc_session_cannot_decide_a_result_acceptance_approval`; E2E `step_up_cannot_be_bypassed_by_session` (real PostgreSQL; the approval stays PENDING) |
| E3 | SSO success implies admin, project access or approval | Unbound means nothing. Only `contributor` grants anything (work-request creation). No role grants control-token authority. | `test_oidc_flow.py::test_unbound_identity_gets_no_session`; `test_oidc_actor_authority.py::test_viewer_cannot_create`, `::test_approver_role_grants_no_creation`, `::test_an_oidc_session_is_refused_by_every_control_route`, `::test_an_oidc_session_has_no_device_or_pairing_authority` |
| E4 | Cross-project or cross-account action | Per-project role check; the actor id comes from the session, never the body; idempotency keys namespaced per actor | `test_oidc_actor_authority.py::test_contributor_on_a_cannot_create_in_b`, `::test_cross_account_a_session_cannot_act_as_another_actor` |
| E5 | Token rotation leaves old sessions alive | Sessions bind an HMAC of the control-token hash | `test_sessions.py::test_rotating_the_control_token_ends_every_session`; `test_oidc_flow.py::test_rotating_the_control_token_ends_actor_sessions`; E2E `control_token_rotation_ends_sessions` |

## Security keys (2026-12-24)

How they work: [ACCEPTANCE_KEYS.md](ACCEPTANCE_KEYS.md). Tests are in `tests/acceptance_keys/` (`test_keys.py`,
`test_key_approval.py`, `test_local_acceptance.py`, `test_remote_console.py`), `tests/integration/test_local_result_acceptance_postgres.py`,
`web/e2e/security-keys.spec.ts` and `scripts/dogfood/accept_e2e.py`.

| # | Attack | What stops it |
| --- | --- | --- |
| K1 | A page of another site or another localhost port asks for a decision | `Origin` must be exactly `http://localhost:<port>`, plus CSRF value and `Sec-Fetch-Site`. The signed client data must name the same origin |
| K2 | Stolen session cookie (cookies are shared between ports) | It cannot accept: that needs the key. It cannot confirm, rename or revoke a key that counts: each needs an assertion. It can register a key that waits beside the person's own one, but no list tells it a code, and it can discard keys that wait |
| K3 | An agent with a browser session registers its own software key | The key stays `PENDING` and the page shows it as unknown. The first key needs the terminal, which shows actor, name, device and every other waiting key with its time. A later key needs an assertion of an active key |
| K4 | Replayed or swapped assertion | A challenge belongs to one session and one decision, is used once and expires after 120 s. A sign counter that goes back is refused |
| K5 | Assertion for another candidate, project or action | The challenge is a hash over the exact binding; the binding is calculated again when the proof is spent |
| K6 | The result changes between display and signature | The page sends the digest that it showed: `RESULT_CHANGED`. A changed ScopeVersion is refused later by the same recalculation |
| K7 | Two tabs, or two registrations at once | Each decision has its own challenge, and one result is decided once. No registration replaces a waiting key; at most 5 wait for each paired browser or remote person, and both page and terminal say that several do |
| K8 | A revoked key | It is not offered, not accepted, and a proof that it gave just before is refused (`APPROVAL_PROOF_KEY_REVOKED`): the registry is read again between the check and the decision. It cannot be registered again |
| K9 | A local program with the control token | The routes refuse the token. The old approval route answers `RESULT_ACCEPTANCE_REQUIRES_STEP_UP`. The token can pair a browser, which leads to K3 |
| K10 | Edited, replaced or deleted key file | Seal and access list are checked at every use: no key counts, `KEY_REGISTRY_TAMPERED` or `IDENTITY_STORE_INSECURE`. A marker file tells a deleted key file from a new installation. If both are deleted together, it is not noticed: no key counts, but the revocations are forgotten |
| K11 | A program listens on `[::1]`, or on every address, with our port and serves a false page as our origin | `pados up` and `pados serve` listen on that address themselves; a process that does not listen there never offers keys. If it cannot, all key routes refuse until the next start (`LOCALHOST_NAME_NOT_OURS`), and the launcher prints the number address. `pados remote serve` does not start (`REMOTE_LOCALHOST_NAME_TAKEN`) |
| K12 | Another page puts the Control Center in a frame below its own buttons | `frame-ancestors 'none'` and `X-Frame-Options: DENY` on all pages of both servers |
| K13 | A person opens the private address of the Remote console over plain http and types the access code | The listener answers only what a TLS proxy forwards (`X-Forwarded-Proto: https`); it gives no page. This protects only a person's browser: any client can set that header. It cannot take back a code that was already sent |

What remains:

- **The session cookie alone is a full browser session.** Browsers send it to every port of `localhost`, and with it a program
  gets the CSRF value from `GET /identity/v1/session`; a *page* of another port cannot read that answer. The `__Host-` prefix
  does not separate ports, and neither does `Path`. A secret that stays in the page would end this, but it would be lost at
  every reload, and the project keeps nothing in browser storage. So whoever reads the cookie can use the session until it is
  revoked. It still cannot make a key count and cannot accept a result. A signing key of the browser that no script can
  export would be the real answer; it is not built.
- **A page that a foreign program served before PADOS started** may still be open under our origin. Close such pages.
- **A program that runs as the owner** can read `server.key` and seal its own file, put back an older sealed file, or drive
  a terminal window as if a person typed. It can also ask Windows for a signature under a false origin; Windows Hello then
  still asks the person, who should refuse a prompt that they did not start. PADOS has no boundary against its own account.
- **Availability:** somebody with a session or the owner's remote access code can use up the 32 decision sessions of 8 hours.
  Nothing is accepted that way.
- **What the person sees** comes from the page. A changed page could show another text with the same digest.

## Accepted or deferred risks

| Risk | Disposition |
| --- | --- |
| Local malware running as the operator can read the control token or the browser cookie database | Out of scope for the single-user local profile. Mitigation would be the phase 3 Windows SID channel or an OS keychain; NOT_IMPLEMENTED. |
| A local process can keep pairing or OIDC start paused (availability only) | Accepted. The control-token path is unaffected. |
| Over loopback HTTP, cookies are not `Secure` and not port-isolated (another localhost app receives them and could plant a pre-auth cookie for login CSRF) | Writes and foreign-Origin reads are refused (T5). Residual: another localhost page can trigger side-effect-free session reads and learn only their timing. Use HTTPS beyond a single-user host. Documented in `OIDC_SETUP.md` §7 and design §3.9. |
| The JSON store is safe for one server process only | `pados serve` runs one worker. A DB-backed store is the multi-process option. |
| Members of `Administrators` (and `SYSTEM`) can read the store | Accepted: they control the machine (backup and take-ownership privileges bypass any DACL). They are accepted on load but never granted at creation (design §3.9). |
| The store's parent directory is not checked: a principal with write access to it could rename the store directory away | Accepted for the single-user profile (the default parent `runtime/local` sits under the per-user home). The store refuses any replacement directory that is not owner-only. |
| Real Microsoft Entra ID and Google | **NOT_LIVE_VALIDATED.** Tests use a fake issuer only. |
| Real Windows Hello and physical security keys | **NOT_LIVE_VALIDATED.** Tests use a software authenticator. |
| Windows Hello as an identity factor (sign-in) and binding to a trusted Windows SID | **NOT_IMPLEMENTED.** Design §5 (phase 3). |
