# SPDX-License-Identifier: AGPL-3.0-only
"""Every mutating route of the core API, with its idempotency or reconciliation contract (OP-004).

``IDEMPOTENCY_KEY``: the request carries an idempotency key. The same key with the same content returns the same
record, and the same key with different content is a ``*_IDEMPOTENCY_CONTENT_CONFLICT``.
``STATE_GUARDED``: a transition guarded by the current state. A repeat returns the current state or a conflict and never
applies the change twice.
``NO_DURABLE_WRITE``: computes or reads only; safe to repeat.
``RECONCILE_BEFORE_RETRY``: each call may create or change a record. A client must read the current state before
retrying and must never retry automatically (OP-007: the browser retries only safe reads). Uncertain routes are
classified here, conservatively.

``tests/operability/test_op004_mutation_inventory.py`` fails when a mutating route is added without an entry. This is
a contract record only: it changes no route's behaviour or authority.
"""
from __future__ import annotations

from enum import StrEnum


class MutationKind(StrEnum):
    IDEMPOTENCY_KEY = "IDEMPOTENCY_KEY"
    STATE_GUARDED = "STATE_GUARDED"
    NO_DURABLE_WRITE = "NO_DURABLE_WRITE"
    RECONCILE_BEFORE_RETRY = "RECONCILE_BEFORE_RETRY"


_KEY = MutationKind.IDEMPOTENCY_KEY
_STATE = MutationKind.STATE_GUARDED
_RECONCILE = MutationKind.RECONCILE_BEFORE_RETRY
_NO_WRITE = MutationKind.NO_DURABLE_WRITE

# The idempotency key is a required field of a plain JSON payload, not of a body model.
PAYLOAD_KEY_ROUTES = frozenset({("POST", "/control/loops/{loop_id}/step")})

MUTATIONS: dict[tuple[str, str], MutationKind] = {
    ("POST", "/memory/facts"): _RECONCILE,  # refuses anything but CANDIDATE memory; a repeat adds another candidate
    ("POST", "/memory/facts/{memory_id}/promote"): _RECONCILE,
    ("POST", "/context/assemble"): _RECONCILE,  # may store a context packet
    ("POST", "/control/projects/{project_id}/messages"): _KEY,
    # Replay by key from the PROJECT_CREATED sync event (same request: same project, proof scope re-initialized).
    ("POST", "/control/projects"): _KEY,
    # Replay by key from the PROJECT_DOCUMENT_WRITTEN sync event; a replace also needs the current SHA-256. The file is
    # replaced only after that event commits; a journal intent is reconciled (rolled back/forward) before any retry.
    ("POST", "/control/projects/{project_id}/documents"): _KEY,
    # Goals and tasks (pados.work_management): created or submitted under a key; every edit names the content hash or
    # revision it was made from, so a repeat finds a newer one and is refused, or finds its own result unchanged.
    ("POST", "/control/projects/{project_id}/goals"): _KEY,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks"): _KEY,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/plans"): _KEY,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/edit"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/confirm"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/archive"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/achieve"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/edit"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/move"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/archive"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/restore"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/report"): _STATE,
    # The model's proposal is shown and not stored; the chosen rows are saved together under one key.
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/suggest"): _NO_WRITE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/save-suggestions"): _KEY,
    # The factory (pados.factory_desk). A repeated draft is a second draft; every change names the revision it saw. A run
    # that is already asked to start, stop or be discarded stays as it is.
    ("POST", "/control/projects/{project_id}/factory-drafts"): _RECONCILE,
    ("POST", "/control/factory-drafts/{draft_id}/edit"): _STATE,
    ("POST", "/control/factory-drafts/{draft_id}/submit"): _STATE,
    ("POST", "/control/factory-drafts/{draft_id}/delete"): _STATE,
    ("POST", "/control/factory-runs/{run_id}/start"): _STATE,
    ("POST", "/control/factory-runs/{run_id}/stop"): _STATE,
    ("POST", "/control/factory-runs/{run_id}/discard"): _STATE,
    # A dependency that is already there, or already gone, stays as it is.
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/dependencies"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/dependencies/remove"): _STATE,
    # A started plan answers with its own run; a withdrawn one is refused as closed.
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/plans/{plan_id}/start"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/plans/{plan_id}/withdraw"): _STATE,
    # Planning (pados.work_management.planning_routes): edits name the revision they were made from; a link that is there
    # and a project that already has the name or the state stay as they are.
    ("POST", "/control/projects/{project_id}/milestones"): _KEY,
    ("POST", "/control/projects/{project_id}/milestones/{milestone_id}/edit"): _STATE,
    ("POST", "/control/projects/{project_id}/milestones/{milestone_id}/archive"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/schedule"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/links"): _STATE,
    ("POST", "/control/projects/{project_id}/goals/{goal_id}/links/remove"): _STATE,
    ("POST", "/control/projects/{project_id}/rename"): _STATE,
    ("POST", "/control/project-order"): _STATE,  # names the order it was made from
    ("POST", "/control/projects/{project_id}/archive"): _STATE,
    ("POST", "/control/projects/{project_id}/restore"): _STATE,
    ("POST", "/control/projects/{project_id}/import/preview"): _NO_WRITE,
    ("POST", "/control/projects/{project_id}/import"): _KEY,
    # Memory page and Obsidian. A repeat of a proposal finds the first one: by key (notes), by its text while it is open
    # (decisions), by the accepted result, or by the hash of the edited note.
    ("POST", "/control/projects/{project_id}/memory/notes"): _KEY,
    ("POST", "/control/projects/{project_id}/memory/decisions"): _STATE,
    ("POST", "/control/projects/{project_id}/memory/results/{candidate_id}/propose"): _STATE,
    ("POST", "/control/projects/{project_id}/memory/check"): _STATE,  # marks only what is still CURRENT
    ("POST", "/control/projects/{project_id}/memory/{memory_id}/decline"): _STATE,  # needs the authority version
    ("POST", "/control/projects/{project_id}/memory/{memory_id}/confirm"): _STATE,
    ("POST", "/control/projects/{project_id}/memory/{memory_id}/retire"): _STATE,
    ("POST", "/control/projects/{project_id}/memory/decisions/{decision_id}/answer"): _STATE,  # answered once
    ("POST", "/control/projects/{project_id}/vault/import"): _STATE,
    ("POST", "/control/projects/{project_id}/vault/export"): _STATE,  # unchanged notes are not written again
    ("PUT", "/control/settings/{key}"): _STATE,  # guarded by the revision of the owner settings file
    ("POST", "/control/work-requests"): _KEY,
    # One request with its approval; asked again while that approval is open, or started again, it answers with what is there.
    ("POST", "/control/projects/{project_id}/work-requests"): _KEY,
    ("POST", "/control/work-requests/{request_id}/dismiss"): _STATE,
    ("POST", "/control/work-requests/{request_id}/plan"): _STATE,
    ("POST", "/control/work-requests/{request_id}/start"): _STATE,
    # A research campaign and its steps (pados.research_campaigns); an edit names the revision it was made on.
    ("POST", "/control/projects/{project_id}/research"): _KEY,
    ("POST", "/control/projects/{project_id}/research/{goal_id}/edit"): _STATE,
    ("POST", "/control/projects/{project_id}/research/{goal_id}/steps"): _KEY,
    # A schedule (pados.schedules); every change names the revision it was made on.
    ("POST", "/control/projects/{project_id}/schedules"): _KEY,
    ("POST", "/control/schedules/{schedule_id}/pause"): _STATE,
    ("POST", "/control/schedules/{schedule_id}/resume"): _STATE,
    ("POST", "/control/schedules/{schedule_id}/delete"): _STATE,
    # A different route under a reused key is refused by the approval-binding check (audited), never replayed.
    ("POST", "/control/work-requests/{request_id}/route"): _KEY,
    ("POST", "/control/approvals"): _KEY,
    # A decision applies once: a decided approval refuses every later decision ("approval is not pending",
    # APPROVAL_NOT_REVOCABLE, or a stale version). The key only lets an exact replay return the current record; a
    # different decision under the same key is not reported as a content conflict, so these are not IDEMPOTENCY_KEY.
    ("POST", "/control/approvals/{approval_id}/approve"): _STATE,
    ("POST", "/control/approvals/{approval_id}/reject"): _STATE,
    ("POST", "/control/approvals/{approval_id}/revise"): _STATE,
    ("POST", "/control/approvals/{approval_id}/revoke"): _STATE,
    # Bound to one preview by its hash and time: a repeat finds other files, gets another hash and deletes nothing.
    ("POST", "/control/operations/storage/cleanup"): _STATE,
    ("POST", "/control/operations/backups/{name}/verify"): _NO_WRITE,
    ("POST", "/control/projections/render"): _RECONCILE,
    ("POST", "/control/jobs/{job_id}/cancel"): _STATE,
    ("POST", "/control/task-goals"): _KEY,
    ("POST", "/control/task-plans"): _KEY,
    ("POST", "/control/loops"): _KEY,
    ("POST", "/control/loops/{loop_id}/result-candidate"): _RECONCILE,
    ("POST", "/control/loops/{loop_id}/start"): _STATE,  # a RUNNING loop is returned unchanged
    ("POST", "/control/loops/{loop_id}/step"): _KEY,
    ("POST", "/control/loops/{loop_id}/pause"): _STATE,  # status predicates (RC2 SEC-3)
    ("POST", "/control/loops/{loop_id}/resume"): _STATE,
    ("POST", "/control/loops/{loop_id}/cancel"): _STATE,
    ("POST", "/control/loops/{loop_id}/close"): _STATE,  # closed once; again gives the same answer
    ("POST", "/api/projects/{project_id}/corpus/batches"): _RECONCILE,
    ("POST", "/api/corpus/batches/{batch_id}/scan"): _RECONCILE,
    ("POST", "/api/corpus/batches/{batch_id}/review"): _RECONCILE,
    ("POST", "/api/corpus/batches/{batch_id}/authorize"): _RECONCILE,
    ("POST", "/api/corpus/batches/{batch_id}/ingest"): _RECONCILE,
    ("POST", "/api/corpus/batches/{batch_id}/retry"): _RECONCILE,
    ("POST", "/api/projects/{project_id}/corpus/search"): _RECONCILE,
    ("POST", "/api/graph/workspaces"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/nodes"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/ingest/url"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/intent"): _RECONCILE,
    ("PATCH", "/api/graph/workspaces/{workspace_id}/nodes/{node_id}"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/nodes/{node_id}/artifact"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/syntheses/{node_id}/refresh"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/syntheses/{node_id}/confirm"): _RECONCILE,
    ("PATCH", "/api/graph/workspaces/{workspace_id}/syntheses/{node_id}/policy"): _RECONCILE,
    ("DELETE", "/api/graph/workspaces/{workspace_id}/nodes/{node_id}"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/edges"): _RECONCILE,
    ("DELETE", "/api/graph/workspaces/{workspace_id}/edges/{edge_id}"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/groups"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/selection/actions"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/selection/plan"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/selection/search"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/selection/run"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/selection/cognitive"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/ideas/{node_id}/incubate"): _RECONCILE,
    ("POST", "/api/graph/incubation/{item_id}/process"): _RECONCILE,
    ("POST", "/api/graph/workspaces/{workspace_id}/capabilities/{capability_id}/reuse"): _RECONCILE,
    # Unified Identity & Session (docs/identity/UNIFIED_IDENTITY_SESSION_DESIGN.md). Each mint issues a new code and
    # each pair consumes a code into a new device and session: never retried automatically.
    ("POST", "/identity/v1/pairing-codes"): _RECONCILE,
    ("POST", "/identity/v1/pair"): _RECONCILE,
    ("POST", "/identity/v1/logout"): _STATE,  # a revoked session stays revoked
    ("POST", "/identity/v1/actor/logout"): _STATE,  # an ended actor session stays ended
    ("POST", "/identity/v1/devices/{device_id}/revoke"): _STATE,  # a revoked device stays revoked
    # Security keys (pados.acceptance_keys): a challenge is used once; a new key waits beside the others.
    ("POST", "/identity/v1/keys/registration-options"): _NO_WRITE,
    ("POST", "/identity/v1/keys"): _RECONCILE,
    ("POST", "/identity/v1/keys/{key_id}/rename"): _STATE,
    ("POST", "/identity/v1/keys/{key_id}/discard"): _STATE,  # only a key that waits; a discarded one is gone
    ("POST", "/identity/v1/keys/{key_id}/change/challenge"): _NO_WRITE,
    ("POST", "/identity/v1/keys/{key_id}/change"): _STATE,  # one assertion for one act on an active key
    ("POST", "/identity/v1/keys/{key_id}/approval/challenge"): _NO_WRITE,
    ("POST", "/identity/v1/keys/{key_id}/approval"): _STATE,  # one assertion, and only a waiting key becomes active
    ("POST", "/identity/v1/results/{candidate_id}/challenge"): _RECONCILE,
    ("POST", "/identity/v1/results/{candidate_id}/decision"): _STATE,  # one proof, one decision for each candidate
    # Phase 2 (design §4): an actor's work request, keyed as actor:<actor_id>:<key> on the control creation path.
    ("POST", "/identity/v1/projects/{project_id}/work-requests"): _KEY,
    # AI providers (pados.providers.routes). Setup writes carry the setup revision: a stale revision is a conflict and a
    # repeat of the same change finds the newer revision, so nothing is applied twice.
    ("PUT", "/control/providers/{provider_id}"): _STATE,
    ("POST", "/control/providers/{provider_id}/enable"): _STATE,
    ("POST", "/control/providers/{provider_id}/disable"): _STATE,
    # Probes only (health, discovery, an optional fixed PUBLIC probe prompt); it changes no state and appends only
    # content-free attempt receipts, so a repeat is safe.
    ("POST", "/control/providers/{provider_id}/diagnostics"): _NO_WRITE,
    # Devices (pados.compute_node.routes). A check asks the device and replaces its last answer; taking an
    # authorization back and choosing a rule end in the same state when repeated.
    ("POST", "/control/devices/{node_id}/check"): _STATE,
    ("POST", "/control/devices/{node_id}/revoke"): _STATE,
    ("POST", "/control/devices/rule"): _STATE,
    # Project knowledge (pados.project_knowledge.routes).
    ("POST", "/control/projects/{project_id}/knowledge/documents/{document_id}/classification"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/documents/{document_id}/metadata"): _STATE,  # replaces the whole set
    ("POST", "/control/projects/{project_id}/knowledge/documents/{document_id}/remove"): _STATE,  # needs the fingerprint of the current preview
    ("POST", "/control/projects/{project_id}/knowledge/imports"): _RECONCILE,  # the same bytes again end as KNOWLEDGE_ALREADY_IN_PROJECT
    ("POST", "/control/projects/{project_id}/knowledge/jobs/{job_id}/cancel"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/jobs/{job_id}/retry"): _STATE,  # only a FAILED job is queued again
    ("POST", "/control/projects/{project_id}/knowledge/reindex"): _RECONCILE,  # a repeat finds nothing left to do
    ("POST", "/control/projects/{project_id}/knowledge/relationships"): _RECONCILE,  # unique per pair and type
    ("POST", "/control/projects/{project_id}/knowledge/relationships/proposals"): _RECONCILE,  # a known pair is never proposed again
    ("POST", "/control/projects/{project_id}/knowledge/relationships/{relationship_id}/confirm"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/relationships/{relationship_id}/reject"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/relationships/{relationship_id}/delete"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/search"): _NO_WRITE,
    ("POST", "/control/projects/{project_id}/knowledge/folder/plan"): _NO_WRITE,
    ("POST", "/control/projects/{project_id}/knowledge/folder/links"): _STATE,  # the same listing again finds nothing left to link
    ("POST", "/control/projects/{project_id}/knowledge/originals"): _STATE,  # sets the choice, whatever it was
    ("POST", "/control/projects/{project_id}/knowledge/originals/delete"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/documents/{document_id}/review"): _STATE,
    ("POST", "/control/projects/{project_id}/knowledge/versions/cleanup"): _STATE,  # needs the fingerprint of the current preview
    ("POST", "/control/projects/{project_id}/knowledge/unlinked/{document_id}/link"): _STATE,  # a linked document is not in the list any more
    ("POST", "/control/projects/{project_id}/memory/index"): _STATE,  # fills missing vectors only
    ("DELETE", "/control/providers/{provider_id}"): _STATE,  # needs the setup revision; a repeat finds nothing to remove
    # A started server is recorded with its process identity: a second start or stop is refused.
    ("POST", "/control/providers/{provider_id}/start"): _STATE,
    ("POST", "/control/providers/{provider_id}/stop"): _STATE,
    # One current price per model: a repeat ends with the same price, and recorded costs keep the price they used.
    ("PUT", "/control/model-prices"): _STATE,
    ("DELETE", "/control/model-prices"): _STATE,
    # AI Chat (pados.chat.routes). A question or a new answer is made once per key. A repeated creation adds an empty
    # conversation, which the list shows. Stopping an ended answer and deleting a deleted conversation change nothing.
    ("POST", "/control/chat/conversations"): _RECONCILE,
    ("DELETE", "/control/chat/conversations/{conversation_id}"): _STATE,
    ("POST", "/control/chat/conversations/{conversation_id}/messages"): _KEY,
    ("POST", "/control/chat/conversations/{conversation_id}/cloud-offer"): _NO_WRITE,  # looks and sends nothing
    ("POST", "/control/chat/conversations/{conversation_id}/cloud-approval"): _KEY,  # one approval, one call
    ("POST", "/control/chat/conversations/{conversation_id}/continue"): _KEY,
    ("POST", "/control/chat/conversations/{conversation_id}/summary"): _STATE,  # once; the same text again changes nothing
    ("POST", "/control/chat/conversations/{conversation_id}/pictures"): _STATE,  # the same picture again is the same row
    ("POST", "/control/chat/conversations/{conversation_id}/picture-files"): _STATE,
    ("POST", "/control/chat/conversations/{conversation_id}/made-pictures"): _RECONCILE,  # each asks the model again
    ("POST", "/control/chat/pictures/{picture_id}/discard"): _STATE,
    ("POST", "/control/model-downloads/offer"): _NO_WRITE,  # asks the publisher
    ("POST", "/control/model-downloads"): _STATE,  # one at a time; the same start continues the same download
    ("POST", "/control/model-downloads/{download_id}/cancel"): _STATE,
    ("POST", "/control/model-measurements"): _STATE,  # one at a time, and only while nothing else uses the GPU
    ("POST", "/control/model-measurements/cancel"): _STATE,
    ("POST", "/control/model-measurements/register"): _STATE,  # the same measurement again changes nothing
    ("POST", "/control/models/revoke"): _STATE,  # only removes rights
    ("POST", "/control/embedding-model/install"): _STATE,  # one at a time; it goes on where it stopped
    ("POST", "/control/embedding-model/cancel"): _STATE,
    ("POST", "/control/chat/picture-check"): _RECONCILE,  # each check asks the model again
    ("POST", "/control/chat/messages/{message_id}/cancel"): _STATE,
    ("POST", "/control/chat/messages/{message_id}/retry"): _KEY,
    # A limit is one value per gateway: the same limit again, or removing one that is gone, changes nothing.
    ("PUT", "/control/spending-limits"): _STATE,
    ("DELETE", "/control/spending-limits"): _STATE,
    ("POST", "/control/provider-templates/openai-compatible"): _STATE,  # guarded by the setup revision
}
