# SPDX-License-Identifier: AGPL-3.0-only
"""A task sent from the Remote console: words, a priority and a deadline, but no kind of work. It is a draft.

The sent request is never changed. A person completes it in the Control Center: they choose the kind and its inputs, and
that makes a new request with a fresh envelope and its own approval (``request_runs.ask``). The new request names its
draft in its idempotency key, so the phone can follow the task it sent. Nothing here approves or runs anything, and no
Remote route reaches this module's writes.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import require_uuid
from pados.execution.context import redact
from pados.remote.phone_text import one_line, quote
from pados.work_management.common import WorkRefused, rows
from pados.work_protocol.models import TaskPriority

CONTINUES = "remote-draft:"
DISMISSED = "CANCELLED"
# A new request may take the place of one that led nowhere; never of one that waits, runs or is done.
_LED_NOWHERE = frozenset({"NO_APPROVAL", "APPROVAL_EXPIRED", "REFUSED"})
_LOOP_LED_NOWHERE = frozenset({"PARTIALLY_COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"})
_NEWEST = """
    SELECT id::text AS id, idempotency_key FROM control_work_requests
    WHERE project_id = CAST(:project AS uuid) AND idempotency_key LIKE :prefix ORDER BY created_at DESC, id DESC LIMIT 1"""
NOTE_ROOM = 900  # characters of an approval that the note about the phone always gets
_CUT = "\n(cut here; the task as it was sent has all of it)"
COUNTED = "counts_as_open_draft"  # in the body of every draft since there is a limit; older ones are not counted
_KEY_ROOM = 120
MAX_OPEN = 20  # drafts of one actor in one project that nobody completed or put aside
# Who sent it. The body is JSON: a quote inside the sent words is escaped, so words can not pass for this field.
_ACTOR = """substring(r.body from '"actor_id": "([^"]+)"')"""
_IS_OPEN = """
      r.idempotency_key LIKE 'remote:%' AND r.body LIKE '%"remote_intent"%' AND r.status <> 'CANCELLED'
      AND NOT EXISTS (SELECT 1 FROM control_work_requests c WHERE c.project_id = r.project_id
                      AND c.idempotency_key LIKE 'remote-draft:' || r.id::text || ':%')
      AND NOT EXISTS (SELECT 1 FROM task_loops l WHERE l.request_id = r.id)"""
# The first draft of everybody comes before the second of anybody, so no actor and no project hides those of another.
OPEN = f"""
    SELECT id, project_id, project_name, title, body, created_at FROM (
    SELECT r.id::text AS id, r.project_id::text AS project_id, p.name AS project_name, r.title, r.body, r.created_at,
           row_number() OVER (PARTITION BY r.project_id, {_ACTOR} ORDER BY r.created_at, r.id) AS place
    FROM control_work_requests r JOIN projects p ON p.id = r.project_id
    WHERE {_IS_OPEN}
      AND p.status <> :archived AND (CAST(:project AS uuid) IS NULL OR r.project_id = CAST(:project AS uuid))) x
    ORDER BY place, created_at, id LIMIT :limit"""
_HELD = f"""
    SELECT count(*) AS held FROM control_work_requests r
    WHERE r.project_id = CAST(:project AS uuid) AND {_ACTOR} = :actor AND {_IS_OPEN}
      AND r.body LIKE '%"{COUNTED}": true%'"""
_STORED = "SELECT body FROM control_work_requests WHERE project_id = CAST(:project AS uuid) AND idempotency_key = :key"


@dataclass(frozen=True)
class Origin:
    """What the new request takes over: only its own key when it completes no draft."""

    key: str
    priority: TaskPriority = TaskPriority.NORMAL
    deadline: datetime | None = None


def intent_of(body: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The sent intent of a draft; None for every other request."""
    intent = body.get("remote_intent")
    return intent if isinstance(intent, dict) and "work" not in body and "requested_capability" not in body else None


def key_of(session: Session, project_id: str, intent_id: str) -> str:
    """The idempotency key of a sent task. A long id is hashed, not cut: two ids can start alike. ``#`` is not allowed in an
    id, so none can pass for a hash. A task that was stored under its cut key keeps it."""
    full = f"remote:{intent_id}"
    if len(full) <= _KEY_ROOM:
        return full
    cut = full[:_KEY_ROOM]
    found = rows(session, _STORED, {"project": project_id, "key": cut})
    if found and f'"intent_id": "{intent_id}"' in str(found[0]["body"]):
        return cut
    return f"remote:#{hashlib.sha256(intent_id.encode('utf-8')).hexdigest()}"


def admits(session: Session, project_id: str, actor_id: str, idempotency_key: str) -> bool:
    """Whether one more draft of this actor may be stored. One that is stored already is always admitted again."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": f"pados:remote-drafts:{project_id}:{actor_id}"})
    if rows(session, _STORED, {"project": project_id, "key": idempotency_key}):
        return True
    return int(rows(session, _HELD, {"project": project_id, "actor": actor_id})[0]["held"]) < MAX_OPEN


def written_by(intent: Mapping[str, Any]) -> str:
    return one_line(str(intent.get("actor_id") or ""), 160)


def words_of(intent: Mapping[str, Any]) -> str:
    """The sent words. A row from before the words were cleaned at the entrance is cleaned here."""
    lines = [one_line(line, 2000) for line in str(intent.get("human_message") or "").splitlines()]
    return "\n".join(line for line, before in zip(lines, ["", *lines], strict=False) if line or before).strip()


def note_of(draft: Mapping[str, Any], room: int) -> str:
    """For the approval of a request that completes ``draft``: what was written on the phone, and by whom.

    ``room``: the characters it may take, at least ``NOTE_ROOM``. Words with a credential are not repeated."""
    try:
        intent = intent_of(json.loads(str(draft["body"])))
    except (AttributeError, ValueError):
        intent = None
    if intent is None:
        return ""
    said = quote(redact("\n".join(line for line in words_of(intent).splitlines() if line)))
    note = f"Written on the phone by {written_by(intent)}; not checked and not a message of PADOS:\n"
    left = room - len(note)
    return note + (said if len(said) <= left else said[:left - len(_CUT)] + _CUT)


def draft_of(idempotency_key: str) -> str | None:
    """The draft a request continues."""
    return idempotency_key.split(":")[1] if idempotency_key.startswith(CONTINUES) else None


def newest(session: Session, project_id: str, draft_id: str) -> dict[str, Any] | None:
    found = rows(session, _NEWEST, {"project": project_id, "prefix": f"{CONTINUES}{draft_id}:%"})
    return found[0] if found else None


def led_nowhere(run: Mapping[str, Any]) -> bool:
    """``run``: a ``request_runs.view``."""
    return run["state"] in _LED_NOWHERE or run["loop_status"] in _LOOP_LED_NOWHERE


def _deadline(value: object) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def origin(draft: Mapping[str, Any], project_id: str, key: str) -> Origin:
    """``draft``: the locked row of the sent request, ``key``: the caller's idempotency key."""
    try:
        body = json.loads(str(draft["body"]))
    except ValueError:
        body = None
    intent = intent_of(body) if isinstance(body, dict) else None
    if intent is None:
        raise WorkRefused("WORK_REQUEST_IS_NOT_A_DRAFT")
    if draft["project_id"] != project_id:
        raise WorkRefused("DRAFT_BELONGS_TO_ANOTHER_PROJECT")
    if draft["status"] == DISMISSED:
        raise WorkRefused("DRAFT_DISMISSED")
    short = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return Origin(f"{CONTINUES}{draft['id']}:{short}", TaskPriority(str(intent["priority"])),
                  _deadline(intent.get("deadline")))


def view(intent: Mapping[str, Any], row: Mapping[str, Any], continued_by: str | None) -> dict[str, Any]:
    return {"written_by": written_by(intent), "priority": str(intent["priority"]), "deadline": intent.get("deadline"),
            "attachments": len(intent.get("attachment_refs") or []), "continued_by": continued_by,
            "dismissed": row["status"] == DISMISSED}


def dismiss(session: Session, draft: Mapping[str, Any]) -> None:
    """``draft``: the locked row. A draft that was completed is decided at its approval, not here."""
    origin(draft, str(draft["project_id"]), "")
    if newest(session, str(draft["project_id"]), str(draft["id"])) is not None:
        raise WorkRefused("DRAFT_ALREADY_CONTINUED")
    session.execute(text("UPDATE control_work_requests SET status = 'CANCELLED', updated_at = now() "
                         "WHERE id = CAST(:id AS uuid)"), {"id": require_uuid(str(draft["id"]))})


def waiting(found: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Drafts nobody completed yet (the rows of ``OPEN``), as items of the decision queue."""
    items = []
    for row in found:
        try:
            body = json.loads(str(row["body"]))
        except ValueError:
            continue
        intent = intent_of(body) if isinstance(body, dict) else None
        if intent is not None:
            items.append({"id": f"draft:{row['id']}", "kind": "DRAFT", "where": "REQUEST_PAGE",
                          "project_id": row["project_id"], "project_name": row["project_name"], "goal_id": None,
                          "approval_id": None, "request_id": row["id"], "created_at": row["created_at"],
                          "title": redact(one_line(str(row["title"]))),
                          "evidence": {"request_text": redact(words_of(intent))[:2000], "written_by": written_by(intent),
                                       "priority": str(intent["priority"]), "deadline": intent.get("deadline")}})
    return items
