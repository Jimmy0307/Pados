# SPDX-License-Identifier: AGPL-3.0-only
"""The research kinds on synthetic documents: quotes, places, stances, gaps and citations."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import replace
from typing import Any

import pytest

from pados.packs.research.discussion import Verdict, citations_in, judge
from pados.packs.research.work_kinds import WORK_KINDS, comparison, evidence_table, find_passages, report
from pados.project_knowledge import parsers
from pados.work_kinds.contract import Document, Outcome, Passage, ToolInput, ToolRefused
from pados.work_kinds.inputs import clean

NOTES = """# Trial notes

Beds with compost held water longer. In week four the compost beds were 12 percent wetter.

# Yield

Yield did not differ between the beds. The sandy corner dried out in every bed.
"""
OTHER = "# Second garden\n\nCompost beds needed water every third day.\nBare beds needed it daily.\n"


def document(name: str, text: str, number: int, version: int = 1) -> Document:
    units = parsers.parse("markdown", text.encode()).units
    return Document(f"doc-{number}", version, name, f"{name}.md", "Markdown", hashlib.sha256(text.encode()).hexdigest(),
                    tuple(Passage(place, unit.anchor, unit.section, unit.text)
                          for place, unit in enumerate(units, start=1)))


DOCUMENTS = (document("Notes", NOTES, 1, version=3), document("Second", OTHER, 2))
HYPOTHESES = [{"key": "H1", "statement": "Compost keeps soil moist", "terms": "compost, water"},
              {"key": "H2", "statement": "Compost raises yield", "terms": "yield"}]


def row(hypothesis: str, doc: str, quote: str, stance: str, **more: str) -> dict[str, str]:
    return {"hypothesis": hypothesis, "document": doc, "quote": quote, "stance": stance, "passage": "", "note": "", **more}


GOOD = [row("H1", "D1", "the compost beds were 12 percent wetter", "FOR"),
        row("H2", "D1", "Yield did not differ between the beds.", "AGAINST", note="weighed once")]


def given(evidence: list[dict[str, str]] | None = None, **values: Any) -> ToolInput:
    filled = {"question": "Does compost help?", "criteria": "Own trials only", "hypotheses": HYPOTHESES,
              "enough_quotes": "1", "language": "en", **values}
    if evidence is not None:
        filled["evidence"] = evidence
    return ToolInput("Compost", "", filled, {"documents": DOCUMENTS})


def test_the_forms_accept_the_same_dossier() -> None:
    values = {"question": "q", "hypotheses": HYPOTHESES, "documents": [{"document_id": "a", "version": 1}],
              "evidence": GOOD, "enough_quotes": "2", "language": "zh"}
    for kind in WORK_KINDS:
        names = {field.name for field in kind.inputs}
        assert clean(kind, {key: value for key, value in values.items() if key in names})


def test_passages_are_found_with_their_place_and_without_a_stance() -> None:
    result = find_passages(given())
    record = json.loads(result.files["passages.json"])
    assert result.outcome is Outcome.COMPLETE
    first = record["passages"][0]
    assert first["quote"].startswith("Beds with compost") and first["terms"] == ["compost", "water"]
    assert (first["anchor"]["version"], first["anchor"]["file_sha256"]) == (3, DOCUMENTS[0].sha256)
    assert "stance" not in first and b"no stance" in result.files["passages.md"]
    # what was found can be entered as evidence as it is
    rows = [row(item["hypothesis"], item["document"], item["quote"], "NEITHER") for item in record["passages"]]
    assert evidence_table(given(rows)).outcome is Outcome.COMPLETE


def test_a_hypothesis_without_search_terms_is_named() -> None:
    result = find_passages(given(hypotheses=[HYPOTHESES[0], {**HYPOTHESES[1], "terms": " , "}]))
    assert result.outcome is Outcome.PARTIAL and result.evidence["hypotheses_without_search_terms"] == ["H2"]


def test_a_quote_gets_its_exact_place_or_is_not_evidence() -> None:
    rows = [*GOOD, row("H1", "D1", "compost beds were 21 percent wetter", "FOR"), row("H1", "D7", "Compost beds", "FOR"),
            row("H5", "D1", "Yield did not differ", "FOR"), row("H1", "D2", "bed", "FOR"),
            row("H1", "D2", "needed water every third day.\nBare beds", "OPEN")]
    result = evidence_table(given(rows))
    record = json.loads(result.files["evidence.json"])["evidence"]
    assert [item["check"] for item in record] == ["FOUND", "FOUND", "QUOTE_NOT_FOUND", "DOCUMENT_NOT_CHOSEN",
                                                  "HYPOTHESIS_NOT_WRITTEN", "QUOTE_TOO_SHORT", "FOUND"]
    assert record[0]["anchor"]["document_id"] == "doc-1" and record[2]["anchor"] is None
    held = DOCUMENTS[0].passages[record[0]["anchor"]["passage"] - 1]
    assert record[0]["anchor"]["passage_sha256"] == hashlib.sha256(held.text.encode()).hexdigest()
    assert result.outcome is Outcome.PARTIAL and result.evidence["usable"] == 2
    assert evidence_table(given(rows[2:3])).outcome is Outcome.UNRESOLVED


def test_a_named_passage_must_hold_the_quote() -> None:
    wrong = {**GOOD[0], "passage": "99"}
    assert json.loads(evidence_table(given([wrong])).files["evidence.json"])["evidence"][0]["check"] == "QUOTE_NOT_FOUND"


def test_csv_cells_are_no_formulas() -> None:
    result = evidence_table(given([{**GOOD[0], "note": "=HYPERLINK(1)"}]))
    cells = list(csv.reader(io.StringIO(result.files["evidence.csv"].decode("utf-8-sig"))))
    assert cells[1][5] == "'=HYPERLINK(1)"


def test_the_comparison_counts_both_sides_and_names_the_gaps() -> None:
    result = comparison(given([*GOOD, row("H1", "D2", "Compost beds needed water", "OPEN")], enough_quotes="2"))
    found = json.loads(result.files["comparison.json"])["comparison"]
    assert [(item["hypothesis"], item["supporting"], item["against"], item["sides"]) for item in found["rows"]] == [
        ("H1", ["E1"], [], "ONLY_FOR"), ("H2", [], ["E2"], "ONLY_AGAINST")]
    gaps = {(item["code"], item["about"]) for item in found["gaps"]}
    assert {("NOTHING_AGAINST", "H1"), ("NOTHING_FOR", "H2"), ("ONE_DOCUMENT", "H1"), ("TOO_FEW", "H1"),
            ("NOT_JUDGED", "E3"), ("DOCUMENT_NOT_USED", "D2")} <= gaps
    assert result.outcome is Outcome.PARTIAL
    assert comparison(given(GOOD)).outcome is Outcome.COMPLETE


def test_a_report_keeps_only_sentences_whose_citations_exist() -> None:
    text = ("Compost beds stayed wetter [E1]. Yield was equal. [E2] This proves the idea [E1]. More water was seen [E9].\n"
            "We measured once.")
    result = report(given(GOOD, discussion=text, discussion_origin="MODEL_DRAFT"))
    body = result.files["research-report.md"].decode()
    kept, left = body.split("## Sentences left out")
    assert "Compost beds stayed wetter [E1]." in kept and "Yield was equal. [E2]" in kept
    assert "We measured once. (no source cited)" in kept and "Draft: this text comes from an AI model" in kept
    assert "This proves" not in kept and "More water" not in kept
    assert "This proves the idea" in left and "\\[E9\\]" in left
    assert result.outcome is Outcome.PARTIAL and result.evidence["sentences_left_out"] == 2
    assert set(citations_in(body)) == {"E1", "E2"}
    assert DOCUMENTS[0].sha256 in body and "version 3" in body


def test_a_report_without_evidence_is_unresolved_and_a_clean_one_is_complete() -> None:
    empty = report(given(discussion="A thought [E1]."))
    assert empty.outcome is Outcome.UNRESOLVED and citations_in(empty.files["research-report.md"].decode()) == ()
    clean_one = report(given(GOOD, discussion="Beds stayed wetter [E1, E2].", language="zh", budget_steps="10"))
    body = clean_one.files["research-report.md"].decode()
    assert clean_one.outcome is Outcome.COMPLETE and "步驟上限: 10" in body and "[E1, E2]" in body


def test_text_from_a_person_or_a_document_can_not_pass_for_a_citation() -> None:
    rows = [{**GOOD[0], "note": "see [E7]"}]
    body = report(given(rows, criteria="only [E8]", question="[E5]?")).files["research-report.md"].decode()
    assert citations_in(body) == ("E1",)


@pytest.mark.parametrize("text", ["Seen [E1]. Also [E9 ].", "Seen [E1] and [E9 ].", "Seen [E1; E9].", "Seen [see E9].", "Seen [e9].",
                                  "Seen &lbrack;E9&rbrack;.", "Seen &#91;E9&#93;.", "Seen \\[E9].", "Seen \uff3bE9\uff3d."])
def test_what_only_looks_like_a_citation_is_left_out(text: str) -> None:
    assert judge(text, {"E1"})[-1].verdict is Verdict.CITATION_WITHOUT_ANCHOR


def test_a_word_in_brackets_is_no_citation() -> None:
    assert [item.verdict for item in judge("Seen in June [see 3 beds] [E1].", {"E1"})] == [Verdict.CITED]


def test_a_citation_can_not_be_made_a_link() -> None:
    text = "[E1]: http://evil.example\nWetter [E1](http://evil.example) &amp; colder [E1]."
    body = report(given(GOOD, discussion=text)).files["research-report.md"].decode()
    assert "[E1]:" not in body and "[E1](" not in body and " &amp;" not in body
    assert "[E1]\\: http" in body and "[E1]\\(http" in body


def test_no_word_of_the_pack_itself_claims_proof() -> None:
    from pados.packs.research.words import LABELS

    for key in set(LABELS) - {"CLAIMS_TOO_MUCH", "limits_text"}:
        assert all(item.verdict is not Verdict.CLAIMS_TOO_MUCH for text in (LABELS[key].zh, LABELS[key].en)
                   for item in judge(text, set())), key


@pytest.mark.parametrize("text", ["這首次證明了假設。", "A significant effect was seen.", "It is novel [E1]."])
def test_claims_are_left_out(text: str) -> None:
    assert [item.verdict for item in judge(text, {"E1"})] == [Verdict.CLAIMS_TOO_MUCH]


def test_chinese_sentences_and_their_citations() -> None:
    found = judge("堆肥床較濕潤。[E1] 產量相同[E2]。沒有來源。", {"E1", "E2"})
    assert [(item.citations, item.verdict) for item in found] == [
        (("E1",), Verdict.CITED), (("E2",), Verdict.CITED), ((), Verdict.NO_SOURCE)]


@pytest.mark.parametrize("change", [{"language": ""}, {"hypotheses": []}, {"hypotheses": [HYPOTHESES[0]] * 2}])
def test_what_can_not_be_read_is_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ToolRefused):
        report(given(GOOD, **change))


@pytest.mark.parametrize("language, said", [("en", "last saved"), ("zh", "上次儲存")])
def test_every_research_file_says_what_the_import_warned_of(language: str, said: str) -> None:
    warned = replace(DOCUMENTS[0], warnings=("FORMULAS_NOT_EVALUATED",))
    asked = replace(given(GOOD, language=language), documents={"documents": (warned, DOCUMENTS[1])})
    for tool in (find_passages, evidence_table, comparison, report):
        files = tool(asked).files
        markdown = next(data.decode() for name, data in files.items() if name.endswith(".md"))
        [source] = [line for line in markdown.splitlines() if line.startswith("- D1: ")]
        assert said in source, tool.__name__
        record = json.loads(next(data for name, data in files.items() if name.endswith(".json")))
        assert [item["warnings"] for item in record["documents"]] == [["FORMULAS_NOT_EVALUATED"], []]
