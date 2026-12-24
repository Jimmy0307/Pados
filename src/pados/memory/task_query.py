# SPDX-License-Identifier: AGPL-3.0-only
"""The question that finds the memories fitting a piece of work: its title and the words of its description.

The memory search itself is ``search_rows``. Short and very common English words are left out of the description, because
the search takes any single word when a whole sentence finds nothing, and "with" would then fit every memory.
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.orm import Session

from pados.memory.related import NOTHING, Related
from pados.memory.retrieval import RetrievalRequest, search_memory

QUESTION_MAX = 1500
WORDS_MAX = 60
_COMMON = frozenset("about after also because been before being between both could does each from have here into just like make more most must "
                    "need only other over please same should some such than that their them then there these they this those through under "
                    "using very want well were what when where which while will with would your".split())
_PLAIN = re.compile(r"[A-Za-z][A-Za-z'-]*")


def task_query(title: str, body: Any = "") -> str:
    """One question. A description that is JSON (the frozen inputs of a step) counts with its texts, not its names."""
    words = list(dict.fromkeys(word for word in re.findall(r"[^\W_]+(?:[-_'][^\W_]+)*", plain_text(body)) if _tells_something(word)))
    return " ".join([" ".join(title.split()), *words[:WORDS_MAX]]).strip()[:QUESTION_MAX]


def _tells_something(word: str) -> bool:
    return len(word) >= 4 and word.casefold() not in _COMMON if _PLAIN.fullmatch(word) else not word.isdigit()


def plain_text(body: object) -> str:
    """The texts of a description, also when it is JSON."""
    if isinstance(body, str) and body.lstrip().startswith(("{", "[")):
        try:
            return plain_text(json.loads(body)) or body
        except ValueError:
            return body
    if isinstance(body, dict):
        return " ".join(plain_text(item) for item in body.values())
    if isinstance(body, list):
        return " ".join(plain_text(item) for item in body)
    return body if isinstance(body, str) else ""


def fitting_memory_ids(session: Session, project_id: str, query: str, limit: int, related: Related = NOTHING) -> list[str]:
    """Ids of confirmed, verified and current memories of this project that fit, best first. A memory of another project,
    a candidate and a stale memory are never among them, also when ``related`` (found by meaning) names one."""
    question = task_query(query)
    if not question:
        return []
    found = search_memory(session, RetrievalRequest(
        project_id=project_id, query=question, purpose="project-context", max_tokens=2400, related=related.ids))
    return [item.memory_id for item in found if item.context_eligible and item.project_id == project_id
            and item.verification_status == "VERIFIED" and item.freshness_status == "CURRENT"][:limit]
