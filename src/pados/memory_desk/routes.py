# SPDX-License-Identifier: AGPL-3.0-only
"""``/control/projects/{project_id}/memory``: the memory of one project, behind the ``control_auth`` of the API.

SESSION SCOPES (enforced by ``pados.identity.scopes``; the project is always part of the path):
  every GET                                      -> allowed for sessions (this project only)
  POST notes, decisions, results/{id}/propose    -> allowed: writes a CANDIDATE or a PROPOSED decision, nothing more
  POST {memory_id}/decline                       -> allowed: closes a candidate; no worker was ever given it
  POST check                                     -> allowed: compares sources; can only mark a memory STALE
  POST {memory_id}/confirm, {memory_id}/retire   -> control token only: changes what workers are given
  POST decisions/{decision_id}/answer            -> control token only: an answer in the decision ledger
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, Query, Request
from sqlalchemy.orm import Session

from pados.control.security import CONTROL_TOKEN_HEADER
from pados.memory_desk import accepted_results, changes, reads
from pados.work_management.routes import run

SessionFactory = Callable[[Any], AbstractContextManager[Session]]
BASE = "/control/projects/{project_id}/memory"
StateFilter = Literal["CANDIDATE", "PROMOTED", "HUMAN_CONFIRMED", "CONFLICT_CANDIDATE", "SUPERSEDED", "REJECTED",
                      "LEGACY_UNKNOWN"]
FreshnessFilter = Literal["CURRENT", "STALE", "EXPIRED", "UNKNOWN"]


def actor_of(request: Request) -> str:
    """The same two names the knowledge routes record: PADOS has one operator and paired browsers of that operator."""
    return "operator:control-token" if request.headers.get(CONTROL_TOKEN_HEADER) else "operator:session"


def register_memory_routes(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory) -> None:
    _register_reads(app, settings, control_auth, session_scope)
    _register_proposals(app, settings, control_auth, session_scope)
    _register_authority(app, settings, control_auth, session_scope)


def _register_reads(app: FastAPI, settings: Any, control_auth: Any, session_scope: SessionFactory) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get(BASE)
    def memory_list(project_id: UUID, _: ControlAuth, q: Annotated[str, Query(max_length=500)] = "",
                    state: StateFilter | None = None, freshness: FreshnessFilter | None = None,
                    limit: Annotated[int, Query(ge=1, le=100)] = 30,
                    offset: Annotated[int, Query(ge=0, le=100_000)] = 0) -> object:
        def _list() -> dict[str, Any]:
            with session_scope(settings) as session:
                return reads.list_memories(session, str(project_id), reads.Filter(
                    query=q, state=state, freshness=freshness, limit=limit, offset=offset))

        return run(_list)

    @app.get(BASE + "/results")
    def memory_missing_results(project_id: UUID, _: ControlAuth) -> object:
        def _missing() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"results": accepted_results.accepted_without_memory(session, str(project_id))}

        return run(_missing)

    @app.get(BASE + "/{memory_id}")
    def memory_one(project_id: UUID, memory_id: UUID, _: ControlAuth) -> object:
        def _one() -> dict[str, Any]:
            with session_scope(settings) as session:
                return reads.memory_detail(session, str(project_id), str(memory_id))

        return run(_one)


def _register_proposals(app: FastAPI, settings: Any, control_auth: Any, session_scope: SessionFactory) -> None:
    ControlAuth = Annotated[None, control_auth]

    def write(action: Callable[[Session], dict[str, Any]]) -> dict[str, Any]:
        def _write() -> dict[str, Any]:
            with session_scope(settings) as session:
                return action(session)

        return run(_write)

    @app.post(BASE + "/notes")
    def memory_note(project_id: UUID, payload: changes.NewNote, request: Request, _: ControlAuth) -> object:
        return write(lambda session: {"memory_id": changes.add_note(session, str(project_id), payload,
                                                                    actor=actor_of(request))})

    @app.post(BASE + "/decisions")
    def memory_decision(project_id: UUID, payload: changes.DecisionProposal, _: ControlAuth) -> object:
        return write(lambda session: {"decision_id": changes.propose_decision(session, str(project_id), payload)})

    @app.post(BASE + "/results/{candidate_id}/propose")
    def memory_result(project_id: UUID, candidate_id: str, _: ControlAuth) -> object:
        return write(lambda session: {"memory_id": accepted_results.propose_again(
            session, settings, str(project_id), candidate_id)})

    @app.post(BASE + "/check")
    def memory_check(project_id: UUID, _: ControlAuth) -> object:
        return write(lambda session: {"check": changes.check(session, str(project_id))})

    @app.post(BASE + "/{memory_id}/decline")
    def memory_decline(project_id: UUID, memory_id: UUID, payload: changes.DeclineMemory, request: Request,
                       _: ControlAuth) -> object:
        return write(lambda session: changes.decline(session, str(project_id), str(memory_id), payload,
                                                     actor=actor_of(request)))


def _register_authority(app: FastAPI, settings: Any, control_auth: Any, session_scope: SessionFactory) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(BASE + "/{memory_id}/confirm")
    def memory_confirm(project_id: UUID, memory_id: UUID, payload: changes.ConfirmMemory, request: Request,
                       _: ControlAuth) -> object:
        def _confirm() -> dict[str, Any]:
            with session_scope(settings) as session:
                return changes.confirm(session, str(project_id), str(memory_id), payload, actor=actor_of(request))

        return run(_confirm)

    @app.post(BASE + "/{memory_id}/retire")
    def memory_retire(project_id: UUID, memory_id: UUID, payload: changes.RetireMemory, _: ControlAuth) -> object:
        def _retire() -> dict[str, Any]:
            with session_scope(settings) as session:
                changes.retire(session, str(project_id), str(memory_id), payload)
            return {"memory_id": str(memory_id)}

        return run(_retire)

    @app.post(BASE + "/decisions/{decision_id}/answer")
    def memory_answer(project_id: UUID, decision_id: UUID, payload: changes.Answer, request: Request,
                      _: ControlAuth) -> object:
        def _answer() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"decision_id": changes.answer_decision(session, str(project_id), str(decision_id), payload,
                                                               actor=actor_of(request))}

        return run(_answer)
