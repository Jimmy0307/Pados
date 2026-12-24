# SPDX-License-Identifier: AGPL-3.0-only
"""The A3 report, and the evidence pack: facts with a checked place, and what disagrees."""
from __future__ import annotations

import csv
import io
import json
from typing import Any

import pytest

from pados.packs.extraction.evidence_pack import evidence_pack
from pados.packs.problem_solving.work_kinds import a3
from pados.work_kinds.contract import Outcome, ToolInput, ToolRefused
from tests.work_kinds.test_work_kinds import bound, document

SECTIONS = ("BACKGROUND", "CURRENT", "GOAL", "ROOT_CAUSE", "COUNTERMEASURE", "PLAN", "FOLLOW_UP")


def a3_facts(*sections: str) -> list[dict[str, str]]:
    return [{"section": section, "fact": f"Fact {number}", "kind": "OBSERVATION", "source": "shift log"}
            for number, section in enumerate(sections)]


def test_a3_is_complete_only_when_every_needed_section_has_a_fact() -> None:
    whole = a3(ToolInput("Late trucks", "", {"facts": a3_facts(*SECTIONS[:-1]), "language": "en"}, {}))
    text = whole.files["a3-report.md"].decode()
    assert whole.outcome is Outcome.COMPLETE and text.startswith("# A3: Late trucks") and "## Root cause analysis" in text
    part = a3(ToolInput("延遲", "", {"facts": a3_facts("BACKGROUND", "GOAL"), "language": "zh"}, {}))
    assert part.outcome is Outcome.PARTIAL and "PLAN" in part.evidence["open_sections"]
    assert "待補" in part.files["a3-report.md"].decode() and json.loads(part.files["a3-report.json"])["report"]["profile_id"] == "a3"


def test_the_a3_form_takes_only_its_own_sections() -> None:
    assert bound("A3_REPORT", {"facts": a3_facts("PLAN"), "language": "en"})["facts"][0]["section"] == "PLAN"
    with pytest.raises(ValueError, match="WORK_INPUT_INVALID"):
        bound("A3_REPORT", {"facts": a3_facts("D4"), "language": "en"})


ONE = document("a.md", "# Pump\n\nThe pump runs at 40 °C\nin normal use.\n")
TWO = document("b.txt", "Pump manual. The pump runs at 55 °C in normal use.")


def fact(topic: str, value: str, quote: str, source: str = "D1") -> dict[str, str]:
    return {"topic": topic, "value": value, "quote": quote, "document": source}


def pack(*rows: dict[str, str], language: str = "en") -> tuple[Any, dict[str, Any], list[dict[str, str]]]:
    made = evidence_pack(ToolInput("Pump", "", {"facts": list(rows), "language": language}, {"documents": (ONE, TWO)}))
    return made, json.loads(made.files["evidence-pack.json"]), list(csv.DictReader(io.StringIO(made.files["evidence-pack.csv"].decode("utf-8-sig"))))


def test_facts_with_a_quote_get_their_place_and_agreeing_sources_are_no_conflict() -> None:
    made, record, rows = pack(fact("Use", "Normal", "at 40 °C in normal use"), fact("use", "ＮＯＲＭＡＬ", "55 °C in normal use", "D2"))
    assert made.outcome is Outcome.COMPLETE and record["conflicts"] == []
    assert [row["state"] for row in rows] == ["WITH_SOURCE"] * 2 and rows[0]["document_sha256"] == ONE.sha256
    assert record["facts"][0]["place"].startswith("lines") and len(record["facts"][0]["passage_sha256"]) == 64


def test_different_values_for_one_topic_are_a_conflict_nobody_decides() -> None:
    made, record, rows = pack(fact("Temperature", "40 °C", "runs at 40 °C"), fact("temperature ", "55 °C", "runs at 55 °C", "D2"),
                              fact("Colour", "blue", "runs at 40 °C"))
    assert made.outcome is Outcome.PARTIAL and record["conflicts"] == [{"topic": "Temperature", "facts": ["F1", "F2"]}]
    assert [row["state"] for row in rows] == ["CONFLICT", "CONFLICT", "WITH_SOURCE"]
    text = made.files["evidence-pack.md"].decode()
    assert text.index("Facts that disagree") < text.index("Topic: Temperature") < text.index("Facts with a source")


@pytest.mark.parametrize(("row", "problem"), [
    (fact("T", "41", "runs at 41 °C"), "QUOTE_NOT_FOUND"), (fact("T", "40", "40 °C"), "QUOTE_TOO_SHORT"),
    (fact("T", "40", "runs at 40 °C", "D3"), "DOCUMENT_NOT_CHOSEN"), (fact("T", "55", "runs at 55 °C"), "QUOTE_NOT_FOUND")])
def test_a_fact_without_its_quote_never_counts_or_conflicts(row: dict[str, str], problem: str) -> None:
    made, record, rows = pack(row)
    assert made.outcome is Outcome.UNRESOLVED and rows[0]["state"] == problem and rows[0]["document_sha256"] == ""
    made, record, _ = pack(row, fact("T", "40 °C", "runs at 40 °C"))
    assert made.outcome is Outcome.PARTIAL and record["conflicts"] == [] and made.evidence["without_source"] == 1


def test_words_of_a_person_are_neither_markup_nor_a_formula() -> None:
    made, _, rows = pack(fact("=1+1", "<b>x</b> | y", "runs at 40 °C"), language="zh")
    assert rows[0]["topic"] == "'=1+1" and "<b>" not in made.files["evidence-pack.md"].decode().replace("\\<", "")


def test_without_facts_or_documents_it_is_refused() -> None:
    for values, documents in (({"facts": [], "language": "en"}, {"documents": (ONE,)}), ({"facts": [fact("a", "b", "c")], "language": "en"}, {})):
        with pytest.raises(ToolRefused, match="WORK_INPUT_MISSING"):
            evidence_pack(ToolInput("x", "", values, documents))
