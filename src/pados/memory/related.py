# SPDX-License-Identifier: AGPL-3.0-only
"""Memories that another search found for a piece of work, lent to the memory search for one call.

The search by words lives in this package. A search by meaning needs a model, and no model may run while a transaction
is open, so its adapter (``pados.memory_desk.work``) looks before the work starts and lends what it found here. A lent id
only names a candidate: the project, the authority state, the verification, the freshness and the token budget are read
and decided by the memory search as before. Nothing lent means the search by words, as without a model.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class Related:
    """``ids``: best first. ``reason``: why the search went by words only, or None."""

    ids: tuple[str, ...] = ()
    mode: str = "KEYWORD"
    reason: str | None = None


@dataclass(frozen=True)
class _Lent:
    project_id: str
    question: str
    found: Related


NOTHING = Related()
_LENT: ContextVar[_Lent | None] = ContextVar("pados_related_memories", default=None)


@contextmanager
def lending(project_id: str, question: str, found: Related) -> Iterator[None]:
    """For this project and exactly this question, until the end of the block."""
    before = _LENT.set(_Lent(project_id, question, found))
    try:
        yield
    finally:
        _LENT.reset(before)


def related_to(project_id: str, question: str) -> Related:
    lent = _LENT.get()
    return lent.found if lent is not None and (lent.project_id, lent.question) == (project_id, question) else NOTHING
