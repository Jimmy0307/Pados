# SPDX-License-Identifier: AGPL-3.0-only
"""Which terms of a question are looked for: never only its beginning, and nothing that says nothing."""
from __future__ import annotations

from uuid import UUID

import pytest

from pados.project_knowledge.search import bm25
from pados.project_knowledge.terms import MAX_COUNTED, MAX_TERMS, Choice, candidates, informative, parts, tokens

LONG = "我們公司去年換了三個供應商，倉庫的同事一直在抱怨流程太複雜而且表單很多，想請教一下離心泵的潤滑油更換週期"


def test_the_end_of_a_long_chinese_question_is_kept() -> None:
    found = candidates(LONG)
    assert len(tokens(LONG)) > 24 and {"潤滑", "週期"} <= set(found.terms) and not found.limited
    holding = {term: 3 for term in found.terms} | {"潤滑": 1, "週期": 1}
    chosen = informative(found, holding, counted=100, total=100)
    assert {"潤滑", "週期"} <= set(chosen.terms)


def test_function_words_are_left_out_unless_nothing_else_was_asked() -> None:
    assert candidates("What is the port of the server? 請問如何").terms == ("port", "server", "問如")
    assert candidates("to be or not to be").terms == ("to", "be", "or", "not")


def test_terms_that_occur_nowhere_or_everywhere_are_left_out() -> None:
    found = Choice(("pump", "pados", "absent"))
    assert informative(found, {"pump": 4, "pados": 3000}, counted=3000, total=3000) == Choice(("pump",))
    assert informative(Choice(("pados",)), {"pados": 3000}, counted=3000, total=3000) == Choice(("pados",))
    assert informative(found, {"pump": 4, "pados": 100}, counted=100, total=100) == Choice(("pump", "pados"))
    assert informative(found, {}, counted=100, total=100) == Choice(())


def test_too_many_terms_keep_the_rarest_and_say_so() -> None:
    many = Choice(tuple(f"w{number}" for number in range(MAX_TERMS + 10)))
    chosen = informative(many, {term: 50 - number // 2 for number, term in enumerate(many.terms)}, counted=100, total=100)
    assert chosen.limited and len(chosen.terms) == MAX_TERMS and chosen.terms[-1] == many.terms[-1]


def test_a_term_that_a_sample_did_not_show_is_still_looked_for() -> None:
    found = Choice(tuple(f"w{number}" for number in range(MAX_TERMS)) + ("zygomorphic",))
    chosen = informative(found, {term: 9 for term in found.terms[:-1]}, counted=1000, total=9000)
    assert "zygomorphic" in chosen.terms and chosen.limited


def test_a_pasted_text_keeps_the_question_before_and_after_it() -> None:
    found = candidates("first " + " ".join(f"filler{number}" for number in range(900)) + " last")
    assert found.limited and len(found.terms) == MAX_COUNTED and (found.terms[0], found.terms[-1]) == ("first", "last")
    assert parts("a" * 10 + "b" * 30 + "c" * 10 + "d" * 10, 10, 3) == Choice(("a" * 10, "c" * 10, "d" * 10), limited=True)
    assert parts("short", 10, 3) == Choice(("short",))


def test_the_last_sentence_is_also_read_alone() -> None:
    told = "We moved to a new office last month. Can a sandbox mount my home directory?"
    assert parts(told, 500, 4).terms == (told, "Can a sandbox mount my home directory?")
    assert parts("Can a sandbox mount it? Thanks.", 500, 4).terms[-1] == "Can a sandbox mount it?"
    assert parts("我們上週換了辦公室。配對碼多久會失效？", 500, 4).terms[-1] == "配對碼多久會失效"


@pytest.mark.parametrize("question", ["配對碼多久會失效？", "配對碼多久會失效", "How long is a code valid?", "請問：配對碼多久會失效？！\n"])
def test_a_question_of_one_sentence_is_read_once(question: str) -> None:
    assert len(parts(question, 500, 4).terms) == 1


def test_a_cut_candidate_list_does_not_make_a_common_term_look_rare() -> None:
    body = [(UUID(int=1), "pump valve"), (UUID(int=2), "pump seal")]
    exact, cut = bm25(["pump"], body, total=1000), bm25(["pump"], body, total=1000, holding={"pump": 800})
    assert cut[0].score < exact[0].score
