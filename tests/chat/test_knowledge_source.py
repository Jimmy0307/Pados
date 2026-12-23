# SPDX-License-Identifier: AGPL-3.0-only
"""What of the knowledge base may reach a model: only the authorized level, only current text, never a key."""
from __future__ import annotations

from typing import Any

import pytest

from pados.chat.context import KEY_LIKE_TEXT, SEARCH, SELECTED, ContextRequest, Omission, Passage, RetrievedContext
from pados.chat.knowledge_source import ABOVE_LEVEL, KNOWLEDGE, UNAVAILABLE, KnowledgeSource, ProjectSources
from pados.chat.prompt import build_prompt
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError

LEVEL = DataClassification


def _evidence(number: int, **changes: Any) -> dict[str, Any]:
    return {"id": f"e{number}", "document_id": f"d{number}", "file_name": f"report{number}.pdf", "section": None,
            "classification": "INTERNAL", "content_hash": "a" * 64, "anchor_label": f"p. {number}",
            "quote": f"finding {number}", "text": f"finding {number}", **changes}


class FakeKnowledge:
    def __init__(self, *items: dict[str, Any], withheld: int = 0, error: str | None = None) -> None:
        self.items, self.withheld, self.error = {item["id"]: item for item in items}, withheld, error
        self.gone: set[str] = set()
        self.ceilings: list[DataClassification] = []

    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int) -> dict[str, Any]:
        self.ceilings.append(ceiling)
        if self.error:
            raise KnowledgeError(self.error)
        return {"results": [{"evidence_id": key} for key in self.items], "withheld_documents": self.withheld}

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]:
        if evidence_id in self.gone:
            raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
        return self.items[evidence_id]


class Files:
    def __init__(self, *texts: str) -> None:
        self.texts, self.room = texts, 0

    def retrieve(self, request: ContextRequest) -> RetrievedContext:
        self.room = request.max_tokens
        kept: list[Passage] = []
        for number, text in enumerate(self.texts):
            passage = Passage(f"f{number}.md", "b" * 64, 1, 1, text)
            if sum(item.tokens for item in kept) + passage.tokens <= self.room:
                kept.append(passage)
        return RetrievedContext(tuple(kept))


def ask(mode: str = SEARCH, tokens: int = 1000) -> ContextRequest:
    return ContextRequest("p", "what was found?", mode, (), tokens, LEVEL.INTERNAL)


def test_a_passage_names_its_place_and_evidence_in_the_prompt_and_the_record() -> None:
    source = KnowledgeSource(FakeKnowledge(_evidence(3, anchor_label='S"><x!A1')))
    prompt = build_prompt(question="Why?", turns=[], window=8192, max_output=768, project_id="p", mode=SEARCH,
                          documents=(), classification=LEVEL.INTERNAL, retrieve=source.retrieve)
    assert '<source id="S1" document="report3.pdf" place="S x!A1">' in prompt.messages[-1]["content"]
    (kept,) = prompt.context["sources"]
    assert (kept["evidence_id"], kept["document_id"], kept["sha256"]) == ("e3", "d3", "a" * 64)


def test_the_ceiling_is_the_level_of_the_model_and_kept_back_documents_are_counted_not_named() -> None:
    knowledge = FakeKnowledge(_evidence(1), withheld=2)
    found = KnowledgeSource(knowledge).retrieve(ask())
    assert knowledge.ceilings == [LEVEL.INTERNAL]
    assert found.omissions == (Omission(f"{KNOWLEDGE} (2)", ABOVE_LEVEL),)


def test_a_document_raised_or_removed_after_the_search_is_not_sent() -> None:
    knowledge = FakeKnowledge(_evidence(1), _evidence(2, classification="CONFIDENTIAL"), _evidence(3))
    knowledge.gone.add("e1")
    found = KnowledgeSource(knowledge).retrieve(ask())
    assert [item.document for item in found.passages] == ["report3.pdf"]
    assert found.omissions == (Omission(KNOWLEDGE, ABOVE_LEVEL),)


@pytest.mark.parametrize("field", ["text", "file_name", "section"])
def test_text_near_a_key_is_named_and_not_sent(field: str) -> None:
    found = KnowledgeSource(FakeKnowledge(_evidence(1, **{field: "DB_PASS" + "WORD=hunter2hunter2"}))).retrieve(ask())
    assert not found.passages and [item.reason for item in found.omissions] == [KEY_LIKE_TEXT]
    assert "hunter2" not in found.omissions[0].document


@pytest.mark.parametrize(("code", "omissions"), [
    ("KNOWLEDGE_UNAVAILABLE", (Omission(KNOWLEDGE, UNAVAILABLE),)), ("KNOWLEDGE_NOT_CONFIGURED", ()),
    ("KNOWLEDGE_QUERY_EMPTY", ())])
def test_a_missing_knowledge_base_never_stops_a_question(code: str, omissions: tuple[Omission, ...]) -> None:
    assert KnowledgeSource(FakeKnowledge(error=code)).retrieve(ask()) == RetrievedContext((), omissions)


def test_nothing_is_searched_unless_the_person_asked_for_a_search() -> None:
    knowledge = FakeKnowledge(_evidence(1))
    assert KnowledgeSource(knowledge).retrieve(ask(SELECTED)) == RetrievedContext() and not knowledge.ceilings


@pytest.mark.parametrize("texts", [(), ("word " * 40,), ("word " * 40,) * 30])
def test_files_and_knowledge_share_the_room_and_never_pass_it(texts: tuple[str, ...]) -> None:
    long = [_evidence(number, quote="found " * 60) for number in range(8)]
    found = ProjectSources(Files(*texts), KnowledgeSource(FakeKnowledge(*long))).retrieve(ask(tokens=400))
    assert sum(item.tokens for item in found.passages) <= 400
    assert any(item.place for item in found.passages) and (not texts or any(item.place is None for item in found.passages))
