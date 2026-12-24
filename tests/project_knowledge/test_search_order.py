# SPDX-License-Identifier: AGPL-3.0-only
"""Passages with equal scores keep one order, whatever random ids an import gave them."""
from __future__ import annotations

from uuid import uuid4

from pados.project_knowledge.search import Hit, bm25, fuse

TEXTS = ("the seal is checked weekly", "the pump is checked weekly", "the fan is checked weekly")


def _orders() -> tuple[tuple[str, ...], tuple[str, ...]]:
    passages = [(uuid4(), body) for body in TEXTS]
    words = {chunk: body for chunk, body in passages}
    keyword = bm25(["checked"], passages, total=3)
    joined = fuse([Hit(passages[0][0], TEXTS[0], 2.0)], [Hit(passages[1][0], TEXTS[1], 0.9)])
    return tuple(hit.text for hit in keyword), tuple(words[chunk] for chunk, _ in joined)


def test_equal_scores_do_not_follow_the_random_ids() -> None:
    [(keyword, joined)] = {_orders() for _ in range(40)}
    assert sorted(keyword) == sorted(TEXTS) and sorted(joined) == sorted(TEXTS[:2])


def test_equal_scores_favour_neither_a_ranking_nor_a_language() -> None:
    first = {"keyword": 0, "english": 0}
    for number in range(200):
        english, chinese = Hit(uuid4(), f"Pump {number} is checked.", 1.0), Hit(uuid4(), f"泵浦 {number} 每週檢查。", 1.0)
        by_word, by_meaning = (english, chinese) if number % 2 else (chinese, english)
        winner = fuse([by_word], [by_meaning])[0][0]
        first["keyword"] += winner == by_word.chunk
        first["english"] += winner == english.chunk
    assert all(70 < count < 130 for count in first.values()), first
