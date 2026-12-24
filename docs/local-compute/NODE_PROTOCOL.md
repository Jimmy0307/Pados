# PADOS node protocol (`pados.compute-node.protocol.v1`)

**Transport.** HTTP/JSON on a private, trusted network: loopback, home/office LAN, or a direct host-to-host link. The physical medium (Ethernet, Wi-Fi, USB4, Thunderbolt) is irrelevant. The protocol knows only endpoint, identity, authorization, health, latency and capability.

**Not for the public Internet.** Nodes refuse wildcard and public binds, and PADOS refuses non-private node endpoints and endpoints with embedded credentials.

## Authentication and identity

- **Credential.** Every request carries `Authorization: Bearer <sign-in token>`. The credential itself never travels: the token, the proof key and the record key are derived from it with HKDF-SHA256, each under its own label (handshake `v2`, no fallback). Both sides hold the credential only as a SecretRef (`secretref://…`), resolved inside the call. Unauthenticated requests get `401 NODE_UNAUTHENTICATED`.
- **Identity.** `node_id = "lcn-" + sha256("pados-lcn-identity\n" + identity_key)[:20]`. The 32-byte identity key is generated once and persisted with mode 0600 in the node's state dir, so the id is stable across restarts and independent of hostname or IP.
- **Proof.** `/health` and `/capabilities` accept `?nonce=`. The node returns `identity_proof = HMAC-SHA256(proof key, "pados-node-identity\n{node_id}\n{nonce}")`. PADOS requires `node_id == registration.node_id` **and** a valid proof; a reachable host with the right name is not enough.
- **Rotation.** The node reads its credential again for every request that carries the right token. After `pados node rotate` a running node refuses every request until it is restarted with the new credential and certificate.
- **Join window.** `pados node init`, `code` and `rotate` give an unused credential one hour (`join.json` in the state dir). After that the right token gets `401 JOIN_CODE_EXPIRED`. The first accepted request removes the limit for good, so a used join code is ended by `pados node rotate` only.
- **Job records.** Each record carries `record_mac = HMAC-SHA256(record key, "pados-node-record\n" + canonical(record without record_mac))`. A record with a wrong JSON type is refused with `NODE_RECEIPT_INVALID`, also when its MAC is right.
- **TLS.** `pados node init` makes a self-signed certificate. The join code carries it, and PADOS accepts exactly that certificate (`NODE_CERTIFICATE_MISMATCH` otherwise). Plain HTTP is accepted on loopback only.

## Endpoints

| Method and path | Response |
|---|---|
| `GET /health?nonce=` | `node_id`, `protocol`, `runtime_version`, `state`, `reasons`, `load`, `last_seen`, `manifest_hash`, `identity_proof` |
| `GET /capabilities?nonce=` | `descriptor` (NodeDescriptor), `manifest_hash`, `identity_proof` |
| `GET /models` | Declared model manifests with availability from live backend discovery |
| `POST /execute` | `202` job record. Rejections: `403 CAPABILITY_NOT_ENABLED`, `403 CLASSIFICATION_ABOVE_NODE_CEILING` / `403 CLASSIFICATION_ABOVE_MODEL_CEILING`, `404 MODEL_NOT_ADVERTISED`, `409 MODEL_<availability>`, `400 MODEL_CAPABILITY_MISMATCH`, `400 TIMEOUT_ABOVE_NODE_LIMIT`, `413 INPUT_BUDGET_EXCEEDED` / `413 OUTPUT_BUDGET_EXCEEDED` / `413 BATCH_TOO_LARGE`, `409 REQUEST_ID_CONFLICT` (a different request reusing an admitted `request_id`; an identical request replays the admitted job without a new reservation), `429 QUEUE_FULL` |
| `GET /jobs/{id}` | Job record |
| `POST /jobs/{id}/cancel` | Job record, state `CANCELLED` unless already terminal. A stored answer of the job is deleted |
| `POST /requests/cancel` | Body `{"request_id": …}`. The same for a caller that never learned the job id; `404 JOB_NOT_FOUND` if the node never had it |
| `POST /jobs/{id}/received` | `{"job_id", "answer": "DELETED"}`. The caller has recorded the answer; the node deletes it |
| `GET /artifacts/{sha256:…}` | Bytes plus `X-PADOS-Artifact-SHA256`. `404` if missing; `409 ARTIFACT_INTEGRITY_FAILED` if the stored bytes no longer match |

**Execute request.** Fields:

- `request_id` (idempotent), `work_package_id`, `run_id`
- `capability`, `model_id` (canonical), `classification`
- `inputs[]`: each item is `{messages}` or `{text}`, plus `labels` for classification
- `output_path`, `max_output_tokens`, `timeout_seconds`

**Job record (content-free).** Fields:

- identity: `job_id`, `node_id`, `request_id`, `work_package_id`, `run_id`
- request: `capability`, `model_id`, `classification`, `input_sha256`, `input_items`, `output_path`
- state and timing: `state`, `created_at`/`started_at`/`finished_at`, `queue_delay_ms`, `inference_ms`, `error_code`
- results: `artifacts[{artifact_id, sha256, size_bytes, media_type, path}]`, `runtime{backend, backend_model, usage…}`
- binding: `manifest_hash`, `node_runtime_version`, `record_mac`

**Limits of an answer (enforced by PADOS).** `Accept-Encoding: identity`; any other `Content-Encoding` is refused (`NODE_ANSWER_ENCODING_REFUSED`). At most 1 MiB, an artifact 16 MiB (`NODE_ANSWER_TOO_LARGE`). One deadline for the whole exchange, not per read (`NODE_TIMEOUT`).

**Limits of a connection (enforced by the node).** 64 in all and 16 per address, counted before TLS; 10 s for the handshake, 15 s for a complete request, 5 s idle between two requests.

## Job lifecycle

`QUEUED → RUNNING → SUCCEEDED | FAILED | CANCELLED | TIMED_OUT`

- A timeout or cancel that arrives while a backend call is in flight discards the late result.
- `INTERRUPTED` (terminal, `NODE_RESTARTED`): the node was restarted during the job. A journal in the state dir holds the content-free record of each admitted request, so a restarted node answers for an old `request_id` with its outcome or with this state. It never starts it again.
- Stored answers live until `received`, a cancel, or `answer_seconds` (default 3600). Request inputs are kept in memory only until the job ended. The journal keeps 500 records for at most 7 days and is pruned while the node runs. After that an old `request_id` is new to the node.
- This is local execution state only; there is no project or task model on the node.

## PADOS verification (all fail closed)

| Failure | Code |
|---|---|
| Record MAC invalid, or request binding (ids, model, capability, classification, path, input hash) mismatch | `NODE_RECEIPT_INVALID` |
| Manifest changed between routing and execution | `NODE_MANIFEST_STALE` |
| No artifact / more than one artifact | `ARTIFACT_MISSING` / `ARTIFACT_UNEXPECTED` |
| Artifact path not the declared, allow-listed path | `ARTIFACT_PATH_UNAUTHORIZED` |
| Fetched bytes do not match the recorded SHA-256 or size | `ARTIFACT_HASH_MISMATCH` |
| Node store integrity failure | `ARTIFACT_TAMPERED` |
| Job did not succeed | `JOB_<STATE>:<error_code>` |
| Deadline exceeded (PADOS then cancels the job) | `JOB_TIMED_OUT` |
| Node unreachable | `NODE_OFFLINE` / `NODE_TIMEOUT` |

## Node state (derived by PADOS from probe evidence)

| State | Evidence |
|---|---|
| OFFLINE | Connect error or timeout |
| UNAUTHORIZED | 401, identity mismatch, invalid proof, unresolvable SecretRef, or registration not authorized |
| DEGRADED | Invalid manifest, backend unavailable, model missing or digest mismatch, or a capability without an available model |
| BUSY | Running and queue both at capacity (slot occupancy: a job holds its slot from admission until its worker call returns, including a cancelled or timed-out job whose backend call is still running) |
| ONLINE | Otherwise |

Probe evidence is persisted in `<registry.state_dir>/probes/<node_id>.json`. Health is never set by hand.
