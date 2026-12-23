# SPDX-License-Identifier: AGPL-3.0-only
"""What of the knowledge base may reach a model: only the authorized level, only current text, never a key."""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

import pytest

from pados.chat.context import KEY_LIKE_TEXT, OVER_BUDGET, SEARCH, SELECTED, UNREADABLE, ContextRequest, Omission, Passage, RetrievedContext
from pados.chat.history import Turn, sendable
from pados.chat.knowledge_source import ABOVE_LEVEL, FILE_ABOVE_LEVEL, KNOWLEDGE, UNAVAILABLE, KnowledgeSource, ProjectSources
from pados.chat.prompt import Prompt, build_prompt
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
        self.asked: list[str] = []
        self.best: dict[str, list[str]] = {}  # question -> evidence ids; without an entry, every item

    def reading_order(self, project_id: str, document_ids: Collection[str], *, limit: int) -> list[dict[str, Any]]:
        if self.error:
            raise KnowledgeError(self.error)
        return [{"evidence_id": key, **{name: item[name] for name in ("document_id", "file_name", "classification")}}
                for wanted in document_ids for key, item in [pair for pair in self.items.items()
                                                             if pair[1]["document_id"] == wanted][:limit]]

    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int,
               document_ids: Collection[str] | None = None) -> dict[str, Any]:
        self.ceilings.append(ceiling)
        self.asked.append(query)
        if self.error:
            raise KnowledgeError(self.error)
        if query in self.best:
            return {"results": [{"evidence_id": key} for key in self.best[query]], "withheld_documents": self.withheld}
        return {"results": [{"evidence_id": key} for key in self.items], "withheld_documents": self.withheld}

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]:
        if evidence_id in self.gone:
            raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
        return self.items[evidence_id]

    def levels(self, project_id: str, *, document_ids: Collection[str], hashes: Collection[str]) -> dict[str, LEVEL]:
        if self.error:
            raise KnowledgeError(self.error)
        known = [item for key, item in self.items.items() if key not in self.gone]
        return {key: LEVEL(item["classification"]) for item in known for key in (item["document_id"], item["content_hash"])
                if key in {*document_ids, *hashes}}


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

    def still_allowed(self, project_id: str, sources: Sequence[Mapping[str, Any]], classification: LEVEL) -> list[bool]:
        raise AssertionError("the knowledge base decides")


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


def _turns(*documents: str, level: str | None = "INTERNAL") -> list[Turn]:
    return [Turn(f"q{item}", f"quotes {item}", level, ({"document_id": item, "sha256": "a" * 64},)) for item in documents]


def _sources(knowledge: FakeKnowledge) -> ProjectSources:
    return ProjectSources(Files(), KnowledgeSource(knowledge))


@pytest.mark.parametrize("change", ["raised", "removed"])
def test_an_answer_whose_document_was_raised_or_removed_is_not_sent_again_nor_is_what_followed(change: str) -> None:
    raised = _evidence(2, classification="CONFIDENTIAL" if change == "raised" else "INTERNAL", content_hash="c" * 64)
    knowledge = FakeKnowledge(_evidence(1), raised, _evidence(3))
    if change == "removed":
        knowledge.gone.add("e2")
    turns = _turns("d1", "d2", "d3")
    assert sendable(turns, _sources(knowledge), "p", LEVEL.INTERNAL) == (turns[:1], 2)


@pytest.mark.parametrize("level", ["CONFIDENTIAL", None, "nonsense"])
def test_an_answer_written_under_a_higher_or_unknown_level_is_not_sent_again(level: str | None) -> None:
    assert sendable(_turns("d1", level=level), _sources(FakeKnowledge(_evidence(1))), "p", LEVEL.INTERNAL) == ([], 1)


def test_without_an_answer_from_the_knowledge_base_nothing_it_could_restrict_is_sent() -> None:
    down, absent = (_sources(FakeKnowledge(error=code)) for code in ("KNOWLEDGE_UNAVAILABLE", "KNOWLEDGE_NOT_CONFIGURED"))
    file = [Turn("q", "a", "INTERNAL", ({"sha256": "b" * 64},))]
    assert sendable(file, down, "p", LEVEL.INTERNAL) == ([], 1)
    assert sendable(file, absent, "p", LEVEL.INTERNAL) == (file, 0)
    assert sendable(_turns("d1"), absent, "p", LEVEL.INTERNAL) == ([], 1)


def test_history_that_is_held_back_is_reported_and_absent_from_the_prompt() -> None:
    prompt = build_prompt(question="Why?", turns=[], held_turns=2, window=8192, max_output=768, project_id="p", mode="OFF",
                          documents=(), classification=LEVEL.INTERNAL, retrieve=lambda _: RetrievedContext())
    assert prompt.context["classification"] == "INTERNAL"
    assert prompt.context["omitted"] == [{"document": "conversation (2)", "reason": "HISTORY_NOT_PERMITTED"}]


@pytest.mark.parametrize("mode", [SEARCH, SELECTED])
def test_a_file_that_was_imported_with_a_higher_level_is_not_read_from_the_folder_instead(mode: str) -> None:
    knowledge = FakeKnowledge(_evidence(1, classification="CONFIDENTIAL", content_hash="b" * 64))
    found = ProjectSources(Files("the deal"), KnowledgeSource(knowledge)).retrieve(ask(mode))
    assert not found.passages and Omission("f0.md", FILE_ABOVE_LEVEL) in found.omissions


def _follow_up(knowledge: FakeKnowledge) -> RetrievedContext:
    return KnowledgeSource(knowledge).retrieve(replace(ask(), question="And the second one?", earlier="Which pumps leak?"))


def test_a_follow_up_is_searched_with_the_question_before_it_and_alone() -> None:
    knowledge = FakeKnowledge(*(_evidence(number) for number in range(1, 6)))
    joined = "Which pumps leak?\nAnd the second one?"
    knowledge.best = {joined: ["e1", "e2", "e3"], "And the second one?": ["e4", "e1", "e5"]}
    found = _follow_up(knowledge)
    assert knowledge.asked == [joined, "And the second one?"]
    assert [item.evidence_id for item in found.passages] == ["e1", "e4", "e2", "e3", "e5"]


def test_the_prompt_passes_the_last_question_and_records_that_it_was_used() -> None:
    seen: list[ContextRequest] = []

    def retrieve(request: ContextRequest) -> RetrievedContext:
        seen.append(request)
        return RetrievedContext()

    def build(turns: list[Turn], **options: Any) -> Prompt:
        return build_prompt(question="And the second?", turns=turns, window=8192, max_output=768, project_id="p",
                            documents=(), classification=LEVEL.INTERNAL, retrieve=retrieve, **{"mode": SEARCH, **options})

    turns = [Turn("Old?", "a"), Turn("Which pumps leak?", "Two.")]
    summary = Turn("Asked before the summary?", "They spoke about pumps.")
    assert build(turns).context["earlier_question_used"] is True
    assert build([]).context["earlier_question_used"] is False
    assert build([], summary=summary).context["summary_included"] is True
    build(turns, held_turns=1)  # what may not be sent does not steer the search either
    assert [item.earlier for item in seen] == ["Which pumps leak?", "", "Asked before the summary?", ""]


def _choose(knowledge: FakeKnowledge, *documents: str, tokens: int = 1000) -> RetrievedContext:
    return KnowledgeSource(knowledge).retrieve(replace(ask(SELECTED, tokens), knowledge_documents=documents))


def test_a_chosen_document_is_given_whole_in_its_own_order() -> None:
    parts = [_evidence(number, document_id="d", file_name="manual.pdf") for number in range(1, 5)]
    knowledge = FakeKnowledge(*parts, _evidence(9))
    knowledge.best = {"what was found?": ["e3"]}
    found = _choose(knowledge, "d")
    assert [item.evidence_id for item in found.passages] == ["e1", "e2", "e3", "e4"] and not found.omissions


def test_a_chosen_document_that_is_too_long_gives_its_best_passages_and_says_so() -> None:
    parts = [_evidence(number, document_id="d", file_name="manual.pdf", quote="word " * 60) for number in range(1, 20)]
    knowledge = FakeKnowledge(*parts)
    knowledge.best = {"what was found?": ["e17", "e4"]}
    found = _choose(knowledge, "d", tokens=300)
    assert [item.evidence_id for item in found.passages] == ["e4", "e17"]
    assert found.omissions == (Omission("manual.pdf", OVER_BUDGET),)


def test_a_chosen_document_of_another_project_or_above_the_level_gives_nothing_but_a_notice() -> None:
    knowledge = FakeKnowledge(_evidence(1, classification="CONFIDENTIAL"))
    knowledge.best = {"what was found?": []}
    assert _choose(knowledge, "d1") == RetrievedContext((), (Omission(KNOWLEDGE, ABOVE_LEVEL),))
    assert _choose(knowledge, "elsewhere") == RetrievedContext((), (Omission(KNOWLEDGE, UNREADABLE),))
    assert _choose(FakeKnowledge(error="KNOWLEDGE_NOT_CONFIGURED"), "d1").omissions == (Omission(KNOWLEDGE, UNAVAILABLE),)


def test_chosen_files_and_documents_share_the_room() -> None:
    parts = [_evidence(number, document_id="d", quote="found " * 60) for number in range(8)]
    knowledge = FakeKnowledge(*parts)
    request = replace(ask(SELECTED, 600), knowledge_documents=("d",), documents=("f0.md",))
    found = ProjectSources(Files("word " * 40), KnowledgeSource(knowledge)).retrieve(request)
    assert sum(item.tokens for item in found.passages) <= 600 and {item.place is None for item in found.passages} == {True, False}


def test_a_document_after_a_very_long_one_is_still_read_and_keys_do_not_cost_endless_reads() -> None:
    long = [_evidence(number, document_id="long", file_name="long.pdf") for number in range(1, 2500)]
    knowledge = FakeKnowledge(*long, _evidence(9000, document_id="short", file_name="short.md"))
    knowledge.best = {"what was found?": ["e9000"]}
    found = _choose(knowledge, "long", "short", tokens=300)
    assert "short.md" in {item.document for item in found.passages}
    assert found.omissions == (Omission("long.pdf", OVER_BUDGET),)

    keys = FakeKnowledge(*(_evidence(number, document_id="d", text="ghp_" + "a1B2" * 9) for number in range(500)))
    keys.best = {"what was found?": []}
    reads: list[str] = []
    evidence = keys.evidence
    keys.evidence = lambda project, item: reads.append(item) or evidence(project, item)  # type: ignore[method-assign, func-returns-value]
    assert _choose(keys, "d").passages == () and len(reads) < 20
