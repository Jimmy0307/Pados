# SPDX-License-Identifier: AGPL-3.0-only
"""The question a piece of work asks the project memory."""
from __future__ import annotations

import json

import pytest

from pados.memory.task_query import QUESTION_MAX, WORDS_MAX, task_query


@pytest.mark.parametrize(("body", "expected"), [
    ("", "Backup"), (None, "Backup"), ("Please move it to the new disk with care", "Backup move disk care"),
    ("把備份移到新的磁碟", "Backup 把備份移到新的磁碟"), ("run 2024 A4 plan-b", "Backup A4 plan-b"),
    (json.dumps({"instructions": {"text": "Summarize toner"}, "steps": [{"title": "Order paper"}], "count": 4}), "Backup Summarize toner Order paper"),
    ("{not json toner", "Backup json toner")])
def test_the_title_and_the_telling_words_of_the_description(body: object, expected: str) -> None:
    assert task_query("  Backup ", body) == expected


def test_a_long_description_is_bounded() -> None:
    question = task_query("T", " ".join(f"word{number}" for number in range(5000)))
    assert len(question.split()) == WORDS_MAX + 1 and len(task_query("x" * 9000)) == QUESTION_MAX
