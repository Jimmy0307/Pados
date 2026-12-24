# SPDX-License-Identifier: AGPL-3.0-only
"""The memories that fit a piece of work by their meaning, for the step driver and for the product loop.

An adapter beside the Memory core. The model reads the question while no transaction is open; then the ids are looked up
in this project alone, among the memories a worker may be given. They are lent to the core (``pados.memory.related``),
which reads and judges every one again. Whatever fails here, the work goes on with the search by words.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.logging_config import get_logger
from pados.memory.related import Related, lending
from pados.memory.task_query import plain_text, task_query
from pados.memory_desk.meaning import NO_KNOWLEDGE, usable_related
from pados.project_knowledge.indexing import Embedder, query_vector
from pados.project_knowledge.terms import parts
from pados.step_driver.run_watch import step_loop

_LOG = get_logger("pados.memory_desk")
PART_CHARS, MAX_PARTS, TEXT_MAX = 500, 4, 8000
FITTING_MAX = 20
Sessions = Callable[[Any], AbstractContextManager[Session]]
_NEXT_STEP = text("""
    SELECT l.project_id::text AS project_id, r.body, s.title FROM task_loops l
    JOIN control_work_requests r ON r.id = l.request_id JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id
    WHERE l.id = CAST(:l AS uuid) AND l.status = 'RUNNING' AND s.status IN ('READY', 'PENDING') AND NOT EXISTS (
      SELECT 1 FROM task_loop_iterations i WHERE i.loop_id = l.id
      AND i.status IN ('CREATED', 'ROUTING', 'RUNNING', 'VALIDATING'))
    AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(to_jsonb(s.dependencies)) needed WHERE NOT EXISTS (
      SELECT 1 FROM task_plan_steps done WHERE done.task_plan_id = s.task_plan_id
      AND done.sequence = needed::int AND done.status = 'PASSED'))
    ORDER BY s.sequence LIMIT 1""")


class WorkMemories:
    """``embedder_of`` gives the model of the document search, or None where that is not set up."""

    def __init__(self, sessions: Callable[[], AbstractContextManager[Session]],
                 embedder_of: Callable[[], Embedder | None]) -> None:
        self._sessions, self._embedder_of = sessions, embedder_of

    def find(self, project_id: str, question: str) -> Related:
        """Never call it inside a transaction: the model may take seconds."""
        embedder = self._embedder_of()
        if embedder is None:
            return Related(reason=NO_KNOWLEDGE)
        vectors: list[Sequence[float]] = []
        for piece in parts(question[:TEXT_MAX], PART_CHARS, MAX_PARTS).terms:
            vector, reason = query_vector(embedder, piece)
            if vector is None:
                return Related(reason=reason)
            vectors.append(vector)
        if not vectors:
            return Related()
        try:
            with self._sessions() as session:
                return Related(tuple(usable_related(session, project_id, embedder, vectors, FITTING_MAX)), "HYBRID")
        except SQLAlchemyError as exc:
            _LOG.warning("memory.related_failed", error_type=type(exc).__name__)
            return Related(reason="DATABASE_UNAVAILABLE")

    def step(self, settings: Any, *, loop_id: str, artifact_root: Path, idempotency_key: str,
             session_factory: Sessions, **more: Any) -> dict[str, Any]:
        """``step_loop`` with the memories that fit its next step at hand. It decides nothing about the step."""
        def go() -> dict[str, Any]:
            return step_loop(settings, loop_id=loop_id, artifact_root=artifact_root, idempotency_key=idempotency_key,
                             session_factory=session_factory, **more)

        try:
            with session_factory(settings) as session:
                row = session.execute(_NEXT_STEP, {"l": loop_id}).mappings().first()
        except Exception as exc:  # noqa: BLE001 - only a help; the step itself says what is wrong with the database
            _LOG.warning("memory.next_step_unread", error_type=type(exc).__name__)
            row = None
        if row is None:  # nothing is routed now: the loop waits for a job, or has no step left
            return go()
        title, body = str(row["title"]), row["body"]
        found = self.find(str(row["project_id"]), f"{title}\n{plain_text(body)}")
        with lending(str(row["project_id"]), task_query(title, body), found):
            return go()
