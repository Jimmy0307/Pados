# Retention Matrix (Data Lifecycle V1)

Generated from `pados.lifecycle.retention.CATALOG`; `tests/lifecycle/test_lifecycle_docs.py` fails if this
table and the catalog disagree. Windows come from `RetentionPolicy` (R0 default 24h, max 7d; R1 default 14d,
7-30d unless `explicit_override=True`). R2 and R3 have no age window.

| DataKind | Storage category | Retention class | Purge rule | Payload retention | Authoritative |
| --- | --- | --- | --- | --- | --- |
| `CACHE_ENTRY` | `CACHE` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `CAPABILITY_INTERMEDIATE_ARTIFACT` | `ARTIFACTS` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `TEMPORARY_FILE` | `CACHE` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `DEBUG_TRACE` | `OPERATIONAL_LOGS` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `PROBE_DEBUG` | `OPERATIONAL_LOGS` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `TEMPORARY_UPLOAD` | `REMOTE_UPLOADS` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `RAW_INTERMEDIATE_OUTPUT` | `SANDBOX_DATA` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `SANDBOX_WORKING_DATA` | `SANDBOX_DATA` | `R0_EPHEMERAL` | `DELETE_RECORD` | - | no |
| `FAILED_INTERMEDIATE_ARTIFACT` | `ARTIFACTS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `HERDR_TELEMETRY` | `HERDR_TELEMETRY` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `CONNECTIVITY_HISTORY` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `MACHINE_CONNECTION_HISTORY` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `CAPABILITY_STAGE_EVIDENCE` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `NOTIFICATION_DELIVERY` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `OPERATIONAL_LOG` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `TELEMETRY` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `QUARANTINED_UPLOAD` | `REMOTE_UPLOADS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `ACTIVE_ARTIFACT` | `ARTIFACTS` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `PROJECT_EVIDENCE` | `ARTIFACTS` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `DERIVED_DOCUMENT` | `ARTIFACTS` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `GOVERNED_PROJECT_CONTENT` | `PROJECT_SOURCES` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `PROJECT_SOURCE` | `PROJECT_SOURCES` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `RELEASE_TEST_EVIDENCE` | `RELEASE_TEST_EVIDENCE` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `REJECTED_ARTIFACT_PAYLOAD` | `ARTIFACTS` | `R3_AUTHORITY` | `PURGE_PAYLOAD_KEEP_METADATA` | `R1_OPERATIONAL` | yes |
| `ACCEPTANCE_STATUS` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `ARTIFACT_HASH` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `AUDIT_CHAIN` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `CAS_TRANSITION` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `DECISION_IDENTITY` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `EXECUTION_RECEIPT_SUMMARY` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `PAYLOAD_TOMBSTONE` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `REMOTE_INTENT_LEDGER` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `DEPLOYMENT_APPROVAL_LEDGER` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `PRIVILEGED_GRANT_LEDGER` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `MACHINE_INVENTORY` | `AUTHORITY_METADATA` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `STORAGE_PLACEMENT_INDEX` | `AUTHORITY_METADATA` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `OUTCOME_RECORD` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `EVALUATION_RECORD` | `ARTIFACTS` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `ADVICE_LOG` | `OPERATIONAL_LOGS` | `R1_OPERATIONAL` | `DELETE_RECORD` | - | no |
| `TRAINING_JOB_EVENT_LOG` | `ARTIFACTS` | `R2_PROJECT` | `HUMAN_DECISION_ONLY` | - | no |
| `MODEL_REGISTRY_LEDGER` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `TRAINING_DECISION_LEDGER` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `CAPABILITY_DECISION_LEDGER` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `RESULT_RECEIPT_SUMMARY` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `SCOPE_VERSION_TRANSITION` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |
| `SOURCE_IDENTITY` | `AUTHORITY_METADATA` | `R3_AUTHORITY` | `NEVER` | - | yes |

## Purge rule meaning

| Rule | Effect in `pados.lifecycle.purge` |
| --- | --- |
| `DELETE_RECORD` | Whole item may be deleted once its R0/R1 window elapsed, only through an approved plan. |
| `PURGE_PAYLOAD_KEEP_METADATA` | Bytes may be purged after `payload_retention` elapsed since the rejection decision, with rejection proof; a hash-chained tombstone keeps the metadata. |
| `HUMAN_DECISION_ONLY` | Never in a purge plan. Removal is a human project decision outside Lifecycle V1. |
| `NEVER` | Authority metadata. Never in a purge plan, never deleted. |

## What a command can delete today

A rule says what the lifecycle code would accept. This is what an operator can start:

| Files | Command | Condition |
| --- | --- | --- |
| Runtime logs, rebuildable cache, leftovers of an interrupted restore, uploads received by Remote Operations | `pados storage cleanup` (preview), then the same command with `--confirm HASH --at TIME`; also in the Control Center with the control token | Window elapsed. Uploads: 24 hours, or 14 days in quarantine; a whole record at a time |
| A knowledge document of one project | Remove it in Knowledge | Content that no project uses is purged and leaves a tombstone row |

| Connection history (`CONNECTIVITY_HISTORY`), last checks of compute nodes (`MACHINE_CONNECTION_HISTORY`), Herdr telemetry (`HERDR_TELEMETRY`) | `pados storage records` (preview), then `pados storage delete-records KIND` and the typed name of the kind | R1 window elapsed. Records inside the window stay |
| Stored content of rejected results (`REJECTED_ARTIFACT_PAYLOAD`) | The same two commands | R1 window elapsed since the result failed or did not have the agreed form, and nothing accepted uses the same content. The record of the result, its hash and a tombstone stay |

`pados storage records` also names the other `DELETE_RECORD` kinds and says why there is nothing to delete: another
command does it, or no part of PADOS writes them in an installation. `CAPABILITY_STAGE_EVIDENCE` is evidence: no command
deletes it, although its rule would allow it. For rejected results the command
makes one plan (`plan_purge`), shows its count, and carries out exactly this plan after the typed name (`apply_purge`). An
interrupted deletion leaves a `PENDING` tombstone; it is counted, and the next run finishes it first (`recover_pending`). A result that
a person refused, or that waits for a decision, is not deleted. The tombstones are in `data/local/rejected-content.jsonl` in the folder
of PADOS (from the source: `runtime/local`). `pados uninstall --all-data` prints a plan and deletes nothing.

**A new result with the same content.** A run that gives the same bytes as an old, rejected answer uses the file that is
already there, a moment before its result is in the database. The command therefore works in two steps, and only one such
command runs at a time:

1. It refuses while a run is not finished (`RECORDS_WORK_IS_RUNNING`): a run has a row in the read index before it stores
   an answer, and a report when it is over. A run whose row has not changed for 24 hours broke off and does not count.
2. It sets every file of the plan aside in the same folder (a `PENDING` tombstone names it). A run that begins now finds no
   file and writes its own, which is never overwritten or deleted.
3. It waits 5 seconds. Then it waits for the open transactions of all writers (at most 5 seconds, a lock on
   `state_proof_objects`) and looks for unfinished runs again.
4. It asks the database again for each file. A file that a result uses goes back; the others are deleted.

When step 3 can not be sure (a run, a transaction that stays open, no answer from the database, Ctrl+C), every file goes back and
the command says so. A command that ended without this (power, a killed process) leaves the files aside; the next
`pados storage delete-records REJECTED_ARTIFACT_PAYLOAD` finishes or takes back the same way. The tombstone of a finished deletion
has the reason `RECOVERED_PENDING_PURGE`, also without an interruption.

What remains:

- After a killed command, a new result that used the old file can not be read until the command runs again. Nothing is lost.
- A writer that is no run (the record of an accepted result in `pados.loop.acceptance`, a program that calls `StateProofService` itself)
  has no row in the read index. It is protected by the wait and the lock, so not if it stands still for more than 5 seconds
  between storing the bytes and opening its transaction. The same holds for a run that stands still there for more than 24 hours.
- A run that starts between the first look and the setting aside can find the file and then not be able to read it. Its result
  is recorded as failed; no file is lost.

## Database tables by category

Size accounting only (`account_database`); no DB rows are purged by Lifecycle V1. (A person may remove a knowledge document from a project; content no project uses is then purged with a tombstone row, see `docs/product/KNOWLEDGE_BASE.md`.) Source: `pados.lifecycle.tables.TABLE_CATALOG`.

| Storage category | DataKind | Tables |
| --- | --- | --- |
| `ARTIFACTS` | `ACTIVE_ARTIFACT` | `artifacts`, `worker_job_artifacts` |
| `ARTIFACTS` | `PROJECT_EVIDENCE` | `capability_delta_candidates`, `checkpoints`, `development_artifacts`, `development_backfill_records`, `development_change_items`, `development_change_sets`, `memory_artifacts` |
| `AUTHORITY_METADATA` | `ACCEPTANCE_STATUS` | `capability_registry`, `capability_versions`, `development_validation_receipts`, `result_acceptance_candidates` |
| `AUTHORITY_METADATA` | `ARTIFACT_HASH` | `state_proof_objects` |
| `AUTHORITY_METADATA` | `AUDIT_CHAIN` | `audit_events`, `identity_audit_events`, `memory_authority_events`, `state_proof_semantic_audit`, `state_proof_semantic_audit_heads` |
| `AUTHORITY_METADATA` | `CAS_TRANSITION` | `state_proof_commits` |
| `AUTHORITY_METADATA` | `DECISION_IDENTITY` | `approval_step_up_challenges`, `architecture_decisions`, `capability_changes`, `control_approvals`, `development_decisions`, `memory_decisions`, `project_human_gates`, `residual_plan_amendments`, `result_acceptance_decisions` |
| `AUTHORITY_METADATA` | `PAYLOAD_TOMBSTONE` | `corpus_purge_tombstones`, `corpus_project_removed_levels` |
| `AUTHORITY_METADATA` | `RESULT_RECEIPT_SUMMARY` | `state_proof_results` |
| `AUTHORITY_METADATA` | `SCOPE_VERSION_TRANSITION` | `state_proof_scope_heads`, `state_proof_scope_versions` |
| `CACHE` | `CACHE_ENTRY` | `context_packet_items`, `context_packets`, `memory_text_embeddings`, `p6_21h_product_read_index`, `state_proof_projections` |
| `OPERATIONAL_LOGS` | `OPERATIONAL_LOG` | `agent_handoffs`, `agent_runs`, `context_runs`, `control_messages`, `control_sync_events`, `control_work_requests`, `corpus_ingestion_batches`, `corpus_ingestion_events`, `corpus_knowledge_jobs`, `development_events`, `development_sessions`, `model_usage`, `project_controller_leases`, `project_goal_cycles`, `project_goal_events`, `project_goal_loops`, `project_progress_deltas`, `project_progress_snapshots`, `remote_step_up_sessions`, `run_events`, `skill_runs`, `task_loop_events`, `task_loop_iterations`, `task_loop_leases`, `task_loops`, `task_progress_deltas`, `task_progress_snapshots`, `work_schedule_runs`, `worker_job_events`, `worker_jobs` |
| `PROJECT_SOURCES` | `GOVERNED_PROJECT_CONTENT` | `chat_conversations`, `chat_messages`, `chat_pictures`, `cognitive_work_items`, `context_project_registry`, `goal_runtime_bindings`, `graph_edges`, `graph_groups`, `graph_intents`, `graph_nodes`, `graph_workspaces`, `memory_records`, `memory_relationships`, `model_prices`, `project_gaps`, `project_goal_schedules`, `project_goals`, `project_item_links`, `project_milestones`, `project_plans`, `project_replan_proposals`, `project_task_dependencies`, `project_task_draft_dependencies`, `project_task_drafts`, `project_tasks`, `projects`, `skills`, `task_dependencies`, `task_goals`, `task_plan_steps`, `task_plans`, `tasks`, `work_schedules` |
| `PROJECT_SOURCES` | `PROJECT_SOURCE` | `context_sources`, `corpus_chunk_embeddings`, `corpus_chunks`, `corpus_document_relationships`, `corpus_document_versions`, `corpus_documents`, `corpus_evidence_spans`, `corpus_originals`, `corpus_pages`, `corpus_project_document_versions`, `corpus_project_documents`, `corpus_project_files`, `corpus_project_knowledge_settings`, `corpus_project_originals`, `corpus_project_relationships`, `corpus_sources`, `file_chunks`, `file_registry`, `wiki_pages`, `wiki_sources` |
| `RELEASE_TEST_EVIDENCE` | `RELEASE_TEST_EVIDENCE` | `review_findings`, `test_runs` |
