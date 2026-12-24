# SPDX-License-Identifier: AGPL-3.0-only
"""Least privilege for device sessions on the control plane (design §3.8).

The control token keeps the control plane's full authority, unchanged. A **device session** (the cookie path of the
single ``control_auth`` dependency in ``pados.api.app``) may call only the ``(method, route template)`` pairs listed
in ``SESSION_ALLOWED``. Everything else is refused with ``SESSION_SCOPE_DENIED``: the check is an allowlist, so a
route added later is closed to sessions until someone lists it here on purpose.

The check uses the route template FastAPI matched (``request.scope["route"].path``), never the raw URL, so encoded
slashes, trailing segments or case tricks cannot reach a different decision. A request without a matched route is
refused.

``SESSION_DENIED`` records the ``control_auth`` routes that are kept from sessions deliberately, each with its
reason. It grants nothing (the allowlist alone decides); it exists so that ``tests/identity/test_session_scopes.py``
can prove that every ``control_auth`` route is classified one way or the other.
"""
from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from fastapi import Request

from pados.identity.errors import SESSION_SCOPE_DENIED
from pados.identity.http import refuse
from pados.logging_config import get_logger

RouteKey = tuple[str, str]

# What a paired browser may call (the Control Center's own needs). Grouped by surface; keep each list sorted.
_SESSION_READS: Final[tuple[str, ...]] = (
    # The corpus workspace's document reads: the same text the knowledge routes below give a paired browser.
    # The corpus workspace's other reads and the console's read-only pages. Until 2026-12-24 these answered any program
    # on this computer without a credential, so listing them here narrows who may read them.
    "/api/corpus/batches/{batch_id}",
    "/api/corpus/batches/{batch_id}/file",  # one staged PDF of the project, to look at it before it is authorized
    "/api/corpus/documents/{document_id}",
    "/api/corpus/documents/{document_id}/pages/{page_number}",
    "/api/corpus/documents/{document_id}/versions",
    "/api/corpus/evidence/{evidence_span_id}",
    "/api/database/overview",  # the explorer hides conversations and sign-in events and redacts secrets
    "/api/database/relationships",
    "/api/database/schemas",
    "/api/database/tables",
    "/api/database/tables/{schema}/{table_name}",
    "/api/database/tables/{schema}/{table_name}/columns",
    "/api/database/tables/{schema}/{table_name}/rows",
    "/api/decision-inbox",  # projection only
    "/api/events",
    "/api/health",  # names the database and counts rows; the probe without a credential is /health
    "/api/memories",
    "/api/memories/search",
    "/api/memories/{memory_id}",
    "/api/mission-control",  # projection only
    "/api/projects",
    "/api/projects/{project_id}",
    "/api/projects/{project_id}/corpus/batches",
    "/api/projects/{project_id}/corpus/documents",
    "/api/projects/{project_id}/corpus/status",
    "/api/runs",
    "/api/runtime",
    "/api/system",
    "/control/approvals",
    "/control/approvals/{approval_id}",
    "/control/decisions",  # projection only (every waiting decision and where it is decided)
    "/control/devices",  # what is registered and what it last answered; no credential, no certificate
    "/control/factory-drafts",
    "/control/factory-drafts/{draft_id}",
    "/control/extensions",  # names, states and digests of MCP clients, servers and skills; every change is a command
    "/control/factory-runs",
    "/control/factory-runs/{run_id}",
    "/control/factory-runs/{run_id}/diff",  # the run's own change as text; withheld when it holds a key
    "/control/chat/conversations",
    "/control/chat/conversations/{conversation_id}",
    "/control/chat/messages/{message_id}/stream",  # a view of a saved answer
    "/control/chat/model-suggestion",  # a suggestion with its reasons; changes nothing
    "/control/chat/models",
    "/control/chat/conversations/{conversation_id}/pictures",
    "/control/chat/picture-makers",
    "/control/chat/picture-files",  # names and sizes of the picture files in the project folder
    "/control/chat/picture-files/content",  # one of them, which the browser may attach as well
    "/control/chat/pictures/{picture_id}",  # a picture of a conversation the browser may read
    "/control/exclusive-inference",  # the running session and what to type; starting it has no route at all
    "/control/exclusive-inference/preflight",  # the check only; other programs of the computer appear as one number
    "/control/health",  # no control_auth at all (public); listed so the UI contract is complete
    "/control/integrations",  # what is configured and what is missing; names and codes only, and nothing is contacted
    "/control/embedding-model",  # the files behind search by meaning; installing them is denied below
    "/control/jobs",
    "/control/jobs/{job_id}",
    "/control/jobs/{job_id}/artifacts",
    "/control/jobs/{job_id}/artifacts/{artifact_type}/content",  # digest-verified evidence text, read only
    "/control/jobs/{job_id}/artifacts/{artifact_type}/file",  # the same evidence as a file; a worker's handoff is refused
    "/control/jobs/{job_id}/outputs",
    "/control/loops/{loop_id}/memories",  # titles of the memories a run was given, and the candidate it proposed
    "/control/jobs/{job_id}/outputs/{name}",  # a file the job made, digest-verified, as a download
    "/control/loops",
    "/control/loops/{loop_id}",
    "/control/loops/{loop_id}/events",
    "/control/loops/{loop_id}/iterations",
    "/control/operations/backups",  # names, sizes and dates; restore and create have no route
    "/control/operations/health",
    "/control/operations/identity-audit",  # who signed in and what was revoked; no token, code or address in it
    "/control/operations/storage",
    "/control/operations/storage/cleanup",  # GET is the preview; the POST that deletes is denied below
    "/control/operations/storage/duplicates",
    "/control/operations/summary",
    "/control/model-capacity",
    "/control/model-downloads",  # names, sizes and progress; starting one is denied below
    "/control/model-measurements",  # how a measurement goes; starting, registering and revoking are denied below
    "/control/model-prices",
    "/control/model-usage",
    "/control/models",  # carries the commands for the terminal; measures and authorizes nothing
    "/control/picture-features",  # what works here with pictures and downloads, and why not
    "/control/projects",
    "/control/projects/{project_id}",
    "/control/projects/{project_id}/activity",
    "/control/projects/{project_id}/context-summary",
    "/control/projects/{project_id}/documents",
    "/control/projects/{project_id}/documents/content",
    "/control/projects/{project_id}/knowledge",
    "/control/projects/{project_id}/knowledge/documents",
    "/control/projects/{project_id}/knowledge/documents/{document_id}",
    "/control/projects/{project_id}/knowledge/documents/{document_id}/removal-preview",
    "/control/projects/{project_id}/knowledge/documents/{document_id}/units/{number}",
    "/control/projects/{project_id}/knowledge/documents/{document_id}/versions/{version}/original",  # a kept file, as a download
    "/control/projects/{project_id}/knowledge/evidence/{evidence_id}",
    "/control/projects/{project_id}/knowledge/jobs",
    "/control/projects/{project_id}/knowledge/jobs/{job_id}",
    "/control/projects/{project_id}/knowledge/originals",  # whether files are kept, and how much
    "/control/projects/{project_id}/knowledge/versions/cleanup",  # GET is the preview; the POST that deletes is denied below
    "/control/projects/{project_id}/knowledge/relationships",
    "/control/projects/{project_id}/export",  # the person's own text and dates; no id, state or result
    "/control/projects/{project_id}/export/tasks-csv",
    "/control/projects/{project_id}/goal-map",
    "/control/projects/{project_id}/goals",
    "/control/projects/{project_id}/goals/{goal_id}",
    "/control/projects/{project_id}/memory",
    "/control/projects/{project_id}/memory/results",  # accepted results for which no memory was proposed
    "/control/projects/{project_id}/memory/{memory_id}",
    "/control/projects/{project_id}/messages",
    "/control/projects/{project_id}/research",
    "/control/projects/{project_id}/research/{goal_id}",
    "/control/projects/{project_id}/schedules",
    "/control/projects/{project_id}/vault",
    "/control/projects/{project_id}/vault/archive",  # the project's notes as a ZIP: texts this session reads anyway
    "/control/projects/{project_id}/vault/preview",
    "/control/projects/{project_id}/planning",  # projection only (board and timeline)
    "/control/projects/{project_id}/progress",  # projection only
    "/control/projects/{project_id}/work",  # projection only
    "/control/projects/{project_id}/work-map",  # projection only (Work Map)
    "/control/providers",
    "/control/providers/{provider_id}",
    "/control/recovery",  # projection only
    "/control/resources",  # read-only measured/UNKNOWN metrics and a cleanup preview (no deletion)
    "/control/runs",  # projection only (live loops and jobs)
    "/control/schedules",
    "/control/schedules/{schedule_id}",
    "/control/search",  # names only, of what the pages above already show
    "/control/search/text",  # passages and memories this session reads on their own pages, under the chosen level
    "/control/spending-limits",
    "/control/settings",  # effective settings and their source; a secret is only "set" or "not set"
    "/control/sync/events",
    "/control/task-goals/{goal_id}",
    "/control/today",  # projection only
    "/control/task-plans/{plan_id}",
    "/control/work-kinds",  # what can be asked for, and the form each kind needs
    "/control/work-requests/{request_id}",
    "/control/work-requests/{request_id}/run",
    "/control/workers",
    "/control/workers/{worker_id}/health",
    "/memory/search",
)
_SESSION_WRITES: Final[tuple[str, ...]] = (
    # The corpus workspace stages, checks and ingests the person's own PDFs. These also took no credential before.
    "/api/corpus/batches/{batch_id}/authorize",
    "/api/corpus/batches/{batch_id}/ingest",
    "/api/corpus/batches/{batch_id}/retry",
    "/api/corpus/batches/{batch_id}/review",
    "/api/corpus/batches/{batch_id}/scan",
    "/api/projects/{project_id}/corpus/batches",
    "/api/projects/{project_id}/corpus/search",  # a ranked read
    "/control/approvals",
    "/control/approvals/{approval_id}/approve",  # a ResultCandidate approval still needs WebAuthn step-up
    "/control/approvals/{approval_id}/reject",
    "/control/approvals/{approval_id}/revise",
    "/control/approvals/{approval_id}/revoke",
    # AI Chat has no side effect beyond its own record: no tool, no work, only models already authorized for the project.
    "/control/chat/conversations",
    "/control/chat/conversations/{conversation_id}/continue",  # a new conversation; the first one is not changed
    "/control/chat/conversations/{conversation_id}/cloud-approval",  # one question, only to an already authorized model
    "/control/chat/conversations/{conversation_id}/cloud-offer",  # shows what an approval would send; sends nothing
    "/control/chat/conversations/{conversation_id}/made-pictures",  # by a server of this computer that the owner enabled
    "/control/chat/conversations/{conversation_id}/messages",
    "/control/chat/conversations/{conversation_id}/picture-files",  # copies one picture file of the project
    "/control/chat/conversations/{conversation_id}/pictures",
    "/control/chat/conversations/{conversation_id}/summary",  # what the person read becomes its start, once
    "/control/chat/messages/{message_id}/cancel",
    "/control/chat/messages/{message_id}/retry",
    "/control/chat/picture-check",  # one made picture, only to an already authorized model, within the spending limit
    "/control/chat/pictures/{picture_id}/discard",  # only a picture that no question used
    # A device is added and authorized at a terminal only. A browser may look at it now, take its authorization away,
    # and choose between this computer and devices that the owner already authorized for the project.
    "/control/devices/rule",
    "/control/devices/{node_id}/check",
    "/control/devices/{node_id}/revoke",
    # The factory: a draft allows nothing, and a run exists only after a person approved its plan at a terminal. Approving,
    # deciding and pull requests have no route at all.
    "/control/factory-drafts/{draft_id}/delete",
    "/control/factory-drafts/{draft_id}/edit",
    "/control/factory-drafts/{draft_id}/submit",  # asks for the approval at the terminal
    "/control/factory-runs/{run_id}/discard",  # only takes away: the run can never go on; branch and records stay
    "/control/factory-runs/{run_id}/start",  # an approved run only
    "/control/factory-runs/{run_id}/stop",
    "/control/jobs/{job_id}/cancel",
    "/control/loops",
    "/control/loops/{loop_id}/cancel",
    "/control/loops/{loop_id}/close",  # the same cancel for a waiting run that made files, which stay
    "/control/loops/{loop_id}/result-candidate",  # submission only; acceptance stays with step-up
    "/control/loops/{loop_id}/start",
    "/control/loops/{loop_id}/step",
    "/control/operations/backups/{name}/verify",  # reads one backup in the backup folder and writes nothing
    "/control/project-order",  # the order of the projects on Today; it changes nothing else
    "/control/projects",  # bounded: a folder under the approved workspace root, no path or id typed
    "/control/projects/{project_id}/documents",  # .md only, inside the project root, no silent overwrite
    "/control/projects/{project_id}/knowledge/documents/{document_id}/metadata",  # title, tags, notes, archive; never the level
    "/control/projects/{project_id}/knowledge/documents/{document_id}/review",  # a date to look at it again
    "/control/projects/{project_id}/knowledge/folder/links",  # connects a renamed file to its own document
    "/control/projects/{project_id}/knowledge/folder/plan",  # compares digests, writes nothing
    "/control/projects/{project_id}/knowledge/imports",  # adds the person's own file, bounded and contained
    "/control/projects/{project_id}/knowledge/jobs/{job_id}/cancel",
    "/control/projects/{project_id}/knowledge/jobs/{job_id}/retry",
    "/control/projects/{project_id}/knowledge/reindex",  # fills missing vectors only
    "/control/projects/{project_id}/knowledge/relationships",  # a person's own statement, recorded as theirs
    "/control/projects/{project_id}/knowledge/relationships/proposals",  # writes PROPOSED rows only
    "/control/projects/{project_id}/knowledge/relationships/{relationship_id}/confirm",
    "/control/projects/{project_id}/knowledge/relationships/{relationship_id}/reject",
    "/control/projects/{project_id}/knowledge/search",  # a ranked read
    # Goals and tasks are the person's own text and authorize nothing; a plan still needs its WORK_ROUTE approval.
    "/control/projects/{project_id}/goals",
    "/control/projects/{project_id}/goals/{goal_id}/achieve",  # the person's statement; accepts no result
    "/control/projects/{project_id}/goals/{goal_id}/archive",
    "/control/projects/{project_id}/goals/{goal_id}/confirm",
    "/control/projects/{project_id}/goals/{goal_id}/edit",
    "/control/projects/{project_id}/goals/{goal_id}/plans",
    "/control/projects/{project_id}/goals/{goal_id}/plans/{plan_id}/start",
    "/control/projects/{project_id}/goals/{goal_id}/plans/{plan_id}/withdraw",
    "/control/projects/{project_id}/factory-drafts",
    "/control/projects/{project_id}/goals/{goal_id}/tasks",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/suggest",  # asks the admitted local model; stores no task
    "/control/projects/{project_id}/goals/{goal_id}/tasks/save-suggestions",  # the rows the person chose, as drafts
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/archive",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/dependencies",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/dependencies/remove",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/edit",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/move",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/report",
    "/control/projects/{project_id}/goals/{goal_id}/tasks/{task_id}/restore",
    # Memory: a browser proposes and declines. What workers are given changes with the control token only (denied below).
    "/control/projects/{project_id}/memory/index",  # fills missing search vectors only
    "/control/projects/{project_id}/memory/check",  # compares sources; can only mark a memory STALE
    "/control/projects/{project_id}/memory/decisions",  # a PROPOSED decision
    "/control/projects/{project_id}/memory/notes",  # a CANDIDATE
    "/control/projects/{project_id}/memory/results/{candidate_id}/propose",  # a CANDIDATE of a committed acceptance
    "/control/projects/{project_id}/memory/{memory_id}/decline",  # closes a CANDIDATE that no worker was given
    # Planning: dates, links and names. None of them changes a state, approves or starts anything; archive has a restore.
    "/control/projects/{project_id}/archive",
    "/control/projects/{project_id}/goals/{goal_id}/links",
    "/control/projects/{project_id}/goals/{goal_id}/links/remove",
    "/control/projects/{project_id}/goals/{goal_id}/schedule",
    "/control/projects/{project_id}/import",  # draft goals only
    "/control/projects/{project_id}/import/preview",
    "/control/projects/{project_id}/milestones",
    "/control/projects/{project_id}/milestones/{milestone_id}/archive",
    "/control/projects/{project_id}/milestones/{milestone_id}/edit",
    "/control/projects/{project_id}/rename",
    "/control/projects/{project_id}/restore",
    "/control/projects/{project_id}/messages",
    "/control/projects/{project_id}/vault/import",  # candidates, proposed decisions and work requests only
    "/control/providers/{provider_id}/diagnostics",  # observes; writes only content-free attempt receipts
    "/control/providers/{provider_id}/disable",  # narrows within the configured setup
    "/control/projects/{project_id}/work-requests",  # stores the request and asks for its approval
    # Research: the person's own question, hypotheses and judgements; a step is an ordinary request with its approval.
    "/control/projects/{project_id}/research",
    "/control/projects/{project_id}/research/{goal_id}/edit",
    "/control/projects/{project_id}/research/{goal_id}/steps",
    # A schedule asks for the same work again. Every time needs its own approval; nothing here approves.
    "/control/projects/{project_id}/schedules",
    "/control/schedules/{schedule_id}/delete",
    "/control/schedules/{schedule_id}/pause",
    "/control/schedules/{schedule_id}/resume",
    "/control/task-goals",
    "/control/task-plans",
    "/control/work-requests",
    "/control/work-requests/{request_id}/dismiss",  # puts a draft from the phone aside; narrows only
    "/control/work-requests/{request_id}/plan",  # asks for an approval; approves nothing
    "/control/work-requests/{request_id}/route",
    "/control/work-requests/{request_id}/start",  # needs an approval in force
)

SESSION_ALLOWED: Final[frozenset[RouteKey]] = frozenset(
    {("GET", path) for path in _SESSION_READS} | {("POST", path) for path in _SESSION_WRITES})

# control_auth routes a session may never call, with the reason (design §3.8). The control token still may.
SESSION_DENIED: Final[Mapping[RouteKey, str]] = MappingProxyType({
    ("POST", "/context/assemble"): "assembles a context packet from the memory store across scopes; an operator "
                                   "(control token) action, not a browser one",
    ("POST", "/memory/facts"): "memory write: adds a fact to long-term memory",
    ("POST", "/memory/facts/{memory_id}/promote"): "memory write: promotes a fact's trust level",
    ("POST", "/control/projects/{project_id}/memory/{memory_id}/confirm"): "puts a text into the context of every "
        "worker of the project",
    ("POST", "/control/projects/{project_id}/memory/{memory_id}/retire"): "takes a confirmed text away from workers; "
        "there is no way back except a new memory",
    ("POST", "/control/projects/{project_id}/memory/decisions/{decision_id}/answer"): "answers a project decision, which "
        "until now needed a terminal",
    ("POST", "/control/providers/{provider_id}/enable"): "lifts a restriction the operator set (a disabled "
        "provider); kept to the control token (CLI). A session may still disable, which only narrows",
    ("PUT", "/control/providers/{provider_id}"): "operator configuration: can repoint a runtime endpoint or a gateway "
        "contract; kept to the control token (CLI)",
    ("POST", "/control/projects/{project_id}/knowledge/documents/{document_id}/classification"):
        "can lower a document's level, which widens who and what may read it",
    ("POST", "/control/projects/{project_id}/knowledge/documents/{document_id}/remove"):
        "deletion: ends the project's hold on a document and purges content no project uses",
    ("POST", "/control/projects/{project_id}/knowledge/originals"):
        "decides whether whole original files of this project are stored on the server",
    ("POST", "/control/projects/{project_id}/knowledge/originals/delete"): "deletion: removes every kept original file of the project",
    ("POST", "/control/projects/{project_id}/knowledge/versions/cleanup"): "deletion: removes old versions of documents with their text",
    ("POST", "/control/projects/{project_id}/knowledge/unlinked/{document_id}/link"):
        "brings a document that no project held into this project, at a level the person chooses",
    ("GET", "/control/knowledge/unlinked"): "lists documents outside every project; a session belongs to its project's pages",
    ("POST", "/control/projects/{project_id}/knowledge/relationships/{relationship_id}/delete"):
        "deletion: removes a recorded relationship together with its author and evidence",
    ("PUT", "/control/settings/{key}"): "changes how PADOS runs: it can lengthen how long an approval or a session is "
        "valid; kept to the control token",
    ("POST", "/control/operations/storage/cleanup"): "deletes files from disk; the page shows the preview and the exact "
        "command, and the confirmation needs the control token",
    ("DELETE", "/control/providers/{provider_id}"): "destroys operator configuration",
    ("POST", "/control/providers/{provider_id}/start"): "runs a program on this computer",
    ("POST", "/control/providers/{provider_id}/stop"): "a session could not start the server again; kept with start",
    ("POST", "/control/provider-templates/openai-compatible"): "names a new address on the internet and the key sent to it",
    ("POST", "/control/model-downloads"): "fills this computer's disk from an address that the caller names",
    ("POST", "/control/model-downloads/offer"): "makes this computer contact an address that the caller names",
    ("POST", "/control/model-downloads/{download_id}/cancel"): "a session could not start the download again; kept with start",
    ("POST", "/control/model-measurements"): "holds the GPU of this computer for minutes",
    ("POST", "/control/model-measurements/cancel"): "a session could not start the measurement again; kept with start",
    ("POST", "/control/model-measurements/register"): "decides what PADOS holds as measured, which every model call relies on",
    ("POST", "/control/models/revoke"): "a session could not give the authorization back",
    ("POST", "/control/embedding-model/install"): "fills this computer's disk; as strict as a model download",
    ("POST", "/control/embedding-model/cancel"): "a session could not start the installation again; kept with install",
    ("PUT", "/control/spending-limits"): "decides how much money may be spent",
    ("DELETE", "/control/spending-limits"): "lifts a limit on spending",
    ("PUT", "/control/model-prices"): "sets what every later cost is computed from",
    ("DELETE", "/control/model-prices"): "changes what every later cost is computed from",
    ("DELETE", "/control/chat/conversations/{conversation_id}"): "destroys a conversation and its evidence references",
    ("POST", "/control/projects/{project_id}/vault/export"): "writes files into the vault folder on disk",
    ("POST", "/control/projections/render"): "writes projection files into the vault on disk",
    ("POST", "/control/loops/{loop_id}/pause"): "with resume, a pause from a budget or human-wait stop returns the "
        "loop to RUNNING past its iteration budget (security review 2026-11-16); the Control Center does not pause, "
        "and the control token (CLI) still may",
    ("POST", "/control/loops/{loop_id}/resume"): "see pause: kept to the control token (CLI)",
})

_HEAD_AS: Final = "GET"


def route_template(request: Request) -> str | None:
    """The path template of the route FastAPI matched for this request, or ``None`` when there is none."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path.startswith("/") else None


def session_may_call(method: str, template: str | None) -> bool:
    if template is None:
        return False
    verb = method.upper()
    return ((_HEAD_AS if verb == "HEAD" else verb), template) in SESSION_ALLOWED


def enforce_session_scope(request: Request) -> None:
    """Refuse a device-session request whose (method, matched template) is not on the allowlist."""
    template = route_template(request)
    if session_may_call(request.method, template):
        return
    # The method and the route template only: never the raw URL, a cookie or a header value.
    get_logger("pados.identity").info("identity.session.scope_denied", error_code=SESSION_SCOPE_DENIED,
                                      method=request.method.upper(), route=template or "UNMATCHED")
    refuse(SESSION_SCOPE_DENIED)
