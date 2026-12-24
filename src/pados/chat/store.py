# SPDX-License-Identifier: AGPL-3.0-only
"""Conversations and messages in PostgreSQL. SQL only; who may call what is the service's decision."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.pictures.contract import Picture

ACTIVE = ("QUEUED", "STREAMING")
FINAL = ("COMPLETE", "TRUNCATED", "CANCELLED", "FAILED", "INTERRUPTED")
MAX_CONVERSATIONS = 200
MAX_MESSAGES = 400
_MESSAGE = ("id::text, conversation_id::text, seq, role, state, content, reply_to::text, model, context, citations, "
            "error_code, cancel_requested, created_at, finished_at")


def project(session: Session, project_id: str) -> dict[str, Any] | None:
    row = session.execute(text("SELECT id::text, name, root_path, classification FROM projects "
                               "WHERE id = CAST(:id AS uuid)"), {"id": project_id}).mappings().first()
    return dict(row) if row else None


def create_conversation(session: Session, project_id: str, title: str) -> dict[str, Any]:
    return dict(session.execute(text(
        "INSERT INTO chat_conversations(project_id, title) VALUES (CAST(:p AS uuid), :t) "
        "RETURNING id::text, project_id::text, title, created_at, updated_at"),
        {"p": project_id, "t": title}).mappings().one())


def conversations(session: Session, project_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(
        "SELECT c.id::text, c.project_id::text, c.title, c.created_at, c.updated_at, "
        "(SELECT count(*) FROM chat_messages m WHERE m.conversation_id = c.id AND m.role = 'user' "
        "AND m.context->>'kind' IS NULL) AS questions "
        "FROM chat_conversations c WHERE c.project_id = CAST(:p AS uuid) ORDER BY c.updated_at DESC LIMIT :n"),
        {"p": project_id, "n": MAX_CONVERSATIONS}).mappings()]


def conversation(session: Session, conversation_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    row = session.execute(text(
        "SELECT id::text, project_id::text, title, created_at, updated_at FROM chat_conversations "
        f"WHERE id = CAST(:id AS uuid) {'FOR UPDATE' if lock else ''}"), {"id": conversation_id}).mappings().first()
    return dict(row) if row else None


def delete_conversation(session: Session, conversation_id: str) -> None:
    session.execute(text("DELETE FROM chat_conversations WHERE id = CAST(:id AS uuid)"), {"id": conversation_id})


def messages(session: Session, conversation_id: str) -> list[dict[str, Any]]:
    """The newest messages, oldest first."""
    rows = session.execute(text(f"SELECT {_MESSAGE} FROM chat_messages WHERE conversation_id = CAST(:c AS uuid) "
                                "ORDER BY seq DESC LIMIT :n"), {"c": conversation_id, "n": MAX_MESSAGES}).mappings()
    return [dict(row) for row in rows][::-1]


def message(session: Session, message_id: str) -> dict[str, Any] | None:
    row = session.execute(text(f"SELECT {_MESSAGE}, request FROM chat_messages WHERE id = CAST(:id AS uuid)"),
                          {"id": message_id}).mappings().first()
    return dict(row) if row else None


def answer_for_key(session: Session, conversation_id: str, client_key: str) -> str | None:
    """The answer already started for this key: a repeated request must not ask twice."""
    row = session.execute(text(
        "SELECT a.id::text FROM chat_messages q JOIN chat_messages a ON a.reply_to = q.id "
        "WHERE q.conversation_id = CAST(:c AS uuid) AND q.client_key = :k ORDER BY a.seq LIMIT 1"),
        {"c": conversation_id, "k": client_key}).first()
    if row is None:  # a retry keeps its key on the answer itself
        row = session.execute(text("SELECT id::text FROM chat_messages WHERE conversation_id = CAST(:c AS uuid) "
                                   "AND client_key = :k AND role = 'assistant'"),
                              {"c": conversation_id, "k": client_key}).first()
    return str(row[0]) if row else None


def active(session: Session, conversation_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(
        "SELECT id::text, owner_pid, owner_created FROM chat_messages WHERE conversation_id = CAST(:c AS uuid) "
        "AND state IN ('QUEUED', 'STREAMING')"), {"c": conversation_id}).mappings()]


def _next_seq(session: Session, conversation_id: str) -> int:
    return int(session.execute(text("SELECT coalesce(max(seq), 0) + 1 FROM chat_messages "
                                    "WHERE conversation_id = CAST(:c AS uuid)"), {"c": conversation_id}).scalar_one())


def add_question(session: Session, conversation_id: str, content: str, client_key: str,
                 context: dict[str, Any] | None = None) -> str:
    return str(session.execute(text(
        "INSERT INTO chat_messages(conversation_id, seq, role, state, content, client_key, context, finished_at) "
        "VALUES (CAST(:c AS uuid), :seq, 'user', 'COMPLETE', :content, :key, CAST(:x AS jsonb), now()) RETURNING id::text"),
        {"c": conversation_id, "seq": _next_seq(session, conversation_id), "content": content,
         "key": client_key, "x": json.dumps(context or {})}).scalar_one())


def add_carrier(session: Session, conversation_id: str, context: dict[str, Any]) -> str:
    """The first row of a conversation that continues another one (see ``continuation``). Its text comes later."""
    return str(session.execute(text(
        "INSERT INTO chat_messages(conversation_id, seq, role, state, context, finished_at) "
        "VALUES (CAST(:c AS uuid), :seq, 'user', 'COMPLETE', CAST(:x AS jsonb), now()) RETURNING id::text"),
        {"c": conversation_id, "seq": _next_seq(session, conversation_id), "x": json.dumps(context)}).scalar_one())


def continuation_for_key(session: Session, source_id: str, key: str) -> str | None:
    """The conversation already started from ``source_id`` with this key."""
    row = session.execute(text(
        "SELECT m.conversation_id::text FROM chat_messages m JOIN chat_conversations c ON c.id = m.conversation_id "
        "WHERE c.project_id = (SELECT project_id FROM chat_conversations WHERE id = CAST(:s AS uuid)) "
        "AND m.seq = 1 AND m.context->>'from' = CAST(:f AS text) AND m.context->>'key' = :k"), {"s": source_id, "f": source_id, "k": key}).first()
    return str(row[0]) if row else None


def use_carrier(session: Session, message_id: str, *, content: str, context: dict[str, Any]) -> None:
    session.execute(text("UPDATE chat_messages SET content = :t, context = CAST(:x AS jsonb), finished_at = now() "
                         "WHERE id = CAST(:id AS uuid)"), {"id": message_id, "t": content, "x": json.dumps(context)})


def add_answer(session: Session, conversation_id: str, *, message_id: str, question_id: str, request: dict[str, Any],
               model: dict[str, Any], context: dict[str, Any], owner: tuple[int, float],
               client_key: str | None = None) -> None:
    session.execute(text("UPDATE chat_conversations SET updated_at = now() WHERE id = CAST(:c AS uuid)"),
                    {"c": conversation_id})
    session.execute(text(
        """
        INSERT INTO chat_messages(id, conversation_id, seq, role, state, reply_to, request, model, context, owner_pid,
                                  owner_created, client_key)
        VALUES (CAST(:id AS uuid), CAST(:c AS uuid), :seq, 'assistant', 'QUEUED', CAST(:q AS uuid), CAST(:request AS jsonb),
                CAST(:model AS jsonb), CAST(:context AS jsonb), :pid, :created, :key)
        """),
        {"id": message_id, "c": conversation_id, "seq": _next_seq(session, conversation_id), "q": question_id,
         "request": json.dumps(request), "model": json.dumps(model), "context": json.dumps(context),
         "pid": owner[0], "created": owner[1], "key": client_key})


def progress(session: Session, message_id: str, *, state: str, content: str) -> bool:
    """Save what was generated so far. Returns whether somebody asked to stop, or the answer is gone."""
    row = session.execute(text(
        "UPDATE chat_messages SET state = :state, content = :content WHERE id = CAST(:id AS uuid) "
        "AND state IN ('QUEUED', 'STREAMING') RETURNING cancel_requested"),
        {"id": message_id, "state": state, "content": content}).first()
    return row is None or bool(row[0])


def switch_model(session: Session, message_id: str, *, model: dict[str, Any], context: dict[str, Any]) -> None:
    session.execute(text("UPDATE chat_messages SET model = CAST(:m AS jsonb), context = CAST(:x AS jsonb) "
                         "WHERE id = CAST(:id AS uuid)"),
                    {"id": message_id, "m": json.dumps(model), "x": json.dumps(context)})


def finish(session: Session, message_id: str, *, state: str, content: str, citations: list[dict[str, Any]],
           error_code: str | None) -> None:
    session.execute(text(
        "UPDATE chat_messages SET state = :state, content = :content, citations = CAST(:cites AS jsonb), "
        "error_code = :code, finished_at = now(), owner_pid = NULL, owner_created = NULL "
        "WHERE id = CAST(:id AS uuid) AND state IN ('QUEUED', 'STREAMING')"),
        {"id": message_id, "state": state, "content": content, "cites": json.dumps(citations),
         "code": error_code})


def interrupt(session: Session, message_id: str) -> dict[str, Any] | None:
    """The process that was writing this answer is gone; what it saved stays, marked as unfinished.

    Returns the lost call to the one caller that made the change, and only when the model had begun to answer."""
    row = session.execute(text(
        "UPDATE chat_messages SET state = 'INTERRUPTED', error_code = 'PROCESS_ENDED', finished_at = now(), "
        "owner_pid = NULL, owner_created = NULL WHERE id = CAST(:id AS uuid) AND state IN ('QUEUED', 'STREAMING') "
        "RETURNING model, context, length(content) > 0 AS answering, (SELECT project_id::text FROM chat_conversations "
        "WHERE id = conversation_id) AS project_id"), {"id": message_id}).mappings().first()
    return {k: row[k] for k in ("model", "context", "project_id")} if row is not None and row["answering"] else None


def request_cancel(session: Session, message_id: str) -> None:
    session.execute(text("UPDATE chat_messages SET cancel_requested = true WHERE id = CAST(:id AS uuid) "
                         "AND state IN ('QUEUED', 'STREAMING')"), {"id": message_id})


def usage_of(session: Session, message_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not message_ids:
        return {}
    rows = session.execute(text(
        "SELECT chat_message_id::text AS message_id, input_tokens, input_basis, output_tokens, output_basis, "
        "duration_ms, duration_basis, cost::text, currency, cost_basis FROM model_usage "
        "WHERE chat_message_id = ANY(CAST(:ids AS uuid[])) ORDER BY recorded_at"), {"ids": message_ids}).mappings()
    return {row["message_id"]: {k: v for k, v in row.items() if k != "message_id"} for row in rows}


# --- pictures (see ``pictures``) --------------------------------------------------------------------------------------
_PICTURE = ("id::text, conversation_id::text, name, origin, made_by, media_type, width, height, size_bytes, sha256, source_sha256, "
            "created_at")


def add_picture(session: Session, conversation_id: str, *, name: str, origin: str, picture: Picture,
                source_sha256: str, made_by: dict[str, Any] | None = None) -> dict[str, Any]:
    return dict(session.execute(text(
        "INSERT INTO chat_pictures(conversation_id, name, origin, media_type, width, height, size_bytes, sha256, "
        "source_sha256, data, made_by) VALUES (CAST(:c AS uuid), :name, :origin, :type, :width, :height, :size, :sha, "
        f":source, :data, CAST(:made AS jsonb)) RETURNING {_PICTURE}"),
        {"made": json.dumps(made_by) if made_by else None, "c": conversation_id, "name": name, "origin": origin, "type": picture.media_type, "width": picture.width,
         "height": picture.height, "size": len(picture.data), "sha": picture.sha256, "source": source_sha256,
         "data": picture.data}).mappings().one())


def same_picture(session: Session, conversation_id: str, sha256: str, source_sha256: str) -> dict[str, Any] | None:
    row = session.execute(text(f"SELECT {_PICTURE} FROM chat_pictures WHERE conversation_id = CAST(:c AS uuid) "
                               "AND sha256 = :sha AND source_sha256 = :source"),
                          {"c": conversation_id, "sha": sha256, "source": source_sha256}).mappings().first()
    return dict(row) if row else None


def list_pictures(session: Session, conversation_id: str) -> list[dict[str, Any]]:
    """Without their bytes, the oldest first."""
    return [dict(row) for row in session.execute(text(
        f"SELECT {_PICTURE} FROM chat_pictures WHERE conversation_id = CAST(:c AS uuid) ORDER BY created_at, id"),
        {"c": conversation_id}).mappings()]


def pictures_kept(session: Session, conversation_id: str) -> tuple[int, int]:
    row = session.execute(text("SELECT count(*), coalesce(sum(size_bytes), 0) FROM chat_pictures "
                               "WHERE conversation_id = CAST(:c AS uuid)"), {"c": conversation_id}).one()
    return int(row[0]), int(row[1])


def picture(session: Session, picture_id: str) -> dict[str, Any] | None:
    row = session.execute(text(f"SELECT {_PICTURE}, data FROM chat_pictures WHERE id = CAST(:id AS uuid)"),
                          {"id": picture_id}).mappings().first()
    return dict(row) if row else None


def pictures_there(session: Session, conversation_id: str, picture_ids: list[str]) -> bool:
    if not picture_ids:
        return True
    return int(session.execute(text("SELECT count(*) FROM chat_pictures WHERE conversation_id = CAST(:c AS uuid) "
                                    "AND id = ANY(CAST(:ids AS uuid[]))"),
                               {"c": conversation_id, "ids": picture_ids}).scalar_one()) == len(picture_ids)


def picture_used(session: Session, conversation_id: str, picture_id: str) -> bool:
    return bool(session.execute(text(
        "SELECT EXISTS (SELECT 1 FROM chat_messages WHERE conversation_id = CAST(:c AS uuid) AND role = 'user' "
        "AND context->'pictures' @> CAST(:wanted AS jsonb))"),
        {"c": conversation_id, "wanted": json.dumps([{"id": picture_id}])}).scalar_one())


def delete_picture(session: Session, picture_id: str) -> None:
    session.execute(text("DELETE FROM chat_pictures WHERE id = CAST(:id AS uuid)"), {"id": picture_id})
