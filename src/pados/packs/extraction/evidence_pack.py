# SPDX-License-Identifier: AGPL-3.0-only
"""An evidence pack: facts a person read in the documents, each with the exact place of its quote, and what disagrees.

A fact counts only when its quote stands in the named version of the document as whole words and whole numbers, letter for
letter (``matching.py``). The report shows the words around it. Two facts about the same topic with different values are a conflict; nothing here decides
which of them is right.
"""
from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from pados.packs.extraction.matching import CUTS, DIVIDED, NEGATED, Found, search
from pados.packs.extraction.places import place
from pados.work_kinds.contract import (
    Choice,
    Column,
    Document,
    FieldKind,
    InputField,
    Label,
    Outcome,
    OutputFile,
    Passage,
    Runs,
    ToolInput,
    ToolRefused,
    ToolResult,
    WorkKind,
)
from pados.work_kinds.writing import LANGUAGE, csv_file, json_file, markdown_table, plain, warning_notes

DOCUMENTS_MAX, FACTS_MAX, QUOTE_MIN, QUOTE_MAX = 10, 40, 6, 400
_WORDS: dict[str, dict[str, Any]] = {
    "zh": {"title": "證據包", "method": "每項事實由使用者填寫。程式只確認引文以完整的字詞與數字、一字不差地出現在所列的文件版本中，並比較同一主題的內容；沒有使用 AI，也不判斷哪一個來源正確。",
           "conflicts": "互相衝突的事實", "facts": "有來源的事實", "missing": "沒有來源、不算數的事實", "sources": "來源文件", "notes": "匯入時的說明",
           "head": ("主題", "內容", "引文在文件中的前後文", "來源"), "missing_head": ("主題", "內容", "引文", "原因"), "source_head": ("編號", "文件", "版本", "SHA-256"),
           "none": "（無）", "topic": "主題", "QUOTE_NOT_FOUND": "在該文件版本中找不到這段引文", "QUOTE_TOO_SHORT": "引文太短，無法確認位置", CUTS: "這些字只出現在更長的字或數字之中",
           NEGATED: "引文前面緊接著否定的字，請把它包含在引文中", "LINE_BREAK_IN_WORD": "文件中有一個字被換行分開",
           DIVIDED: "引文中或引文邊緣的字或數字在文件中被換行或空白分開，無法確定是否相連。請照文件的寫法，把前後的部分一起包含在引文中", "DOCUMENT_NOT_CHOSEN": "沒有選擇這份文件"},
    "en": {"title": "Evidence pack", "method": "A person entered every fact. The program only confirmed that each quote stands in whole words and numbers in the "
           "listed version of the document, and compared what is said about the same topic. No AI was used, and nothing here decides which source "
           "is right.",
           "conflicts": "Facts that disagree", "facts": "Facts with a source", "missing": "Facts without a source, not counted",
           "sources": "Source documents", "notes": "Notes of the import", "head": ("Topic", "What it says", "Quote with the words around it", "Source"),
           "missing_head": ("Topic", "What it says", "Quote", "Reason"), "source_head": ("No.", "Document", "Version", "SHA-256"), "none": "(none)",
           "topic": "Topic", "QUOTE_NOT_FOUND": "The quote is not in this version of the document",
           "QUOTE_TOO_SHORT": "The quote is too short to fix its place",
           CUTS: "These letters are only inside a longer word or number", NEGATED: "A word that negates it stands directly before the quote: include it",
           DIVIDED: "White space or a line break divides a word or number here, and nobody can tell what belongs together: include both parts, written as in the document",
           "LINE_BREAK_IN_WORD": "a line break divides a word in the document", "DOCUMENT_NOT_CHOSEN": "This document was not chosen"},
}


@dataclass(frozen=True)
class Fact:
    fact_id: str
    topic: str
    value: str
    quote: str
    document: int  # number in the list of sources, from 1
    problem: str | None = None  # why it has no place; then it is never counted
    place: str = ""
    passage_sha256: str = ""
    around: str = ""  # the quote in brackets, as it stands in the document
    note: str = ""


def _line(value: object) -> str:
    return " ".join(str(value or "").split())


def _same(value: str) -> str:
    """Two spellings of one word or value: width and case do not make a difference, anything else does."""
    return _line(unicodedata.normalize("NFKC", value)).casefold()


def _passage(document: Document, quote: str) -> tuple[Passage, Found] | str:
    """Where the quote stands, or why it proves nothing."""
    reason = None
    texts = ["", *(item.text for item in document.passages), ""]
    for at, item in enumerate(document.passages):
        found = search(quote, item.text, texts[at], texts[at + 2])
        if isinstance(found, Found):
            return item, found
        reason = reason or found
    return reason or "QUOTE_NOT_FOUND"


def read_facts(rows: Sequence[Mapping[str, str]], documents: Sequence[Document]) -> tuple[Fact, ...]:
    found = []
    for number, row in enumerate(rows, start=1):
        chosen, quote = int(row["document"].removeprefix("D")), _line(row["quote"])
        fact = (f"F{number}", _line(row["topic"]), _line(row["value"]), quote, chosen)
        if chosen > len(documents):
            found.append(Fact(*fact, problem="DOCUMENT_NOT_CHOSEN"))
        elif len(quote.replace(" ", "")) < QUOTE_MIN:
            found.append(Fact(*fact, problem="QUOTE_TOO_SHORT"))
        elif isinstance(hit := _passage(documents[chosen - 1], quote), str):
            found.append(Fact(*fact, problem=hit))
        else:
            passage, at = hit
            found.append(Fact(*fact, place=place(passage), passage_sha256=hashlib.sha256(passage.text.encode("utf-8")).hexdigest(),
                              around=at.around, note=at.note))
    return tuple(found)


def conflicts(facts: Sequence[Fact]) -> tuple[tuple[Fact, ...], ...]:
    """The groups of facts with a source that say different things about one topic."""
    topics: dict[str, tuple[Fact, ...]] = {}
    for fact in facts:
        if fact.problem is None:
            topics = {**topics, _same(fact.topic): (*topics.get(_same(fact.topic), ()), fact)}
    return tuple(group for group in topics.values() if len({_same(fact.value) for fact in group}) > 1)


def _rows(facts: Sequence[Fact], words: Mapping[str, Any]) -> list[tuple[str, str, str, str]]:
    return [(fact.topic, fact.value, fact.around or fact.quote, words[fact.problem] if fact.problem else
             f"{fact.fact_id} [{fact.document}] {fact.place}" + (f"; {words[fact.note]}" if fact.note else "")) for fact in facts]


def _report(given: ToolInput, facts: Sequence[Fact], disagree: Sequence[Sequence[Fact]], documents: Sequence[Document]) -> bytes:
    language = str(given.values["language"])
    words = _WORDS[language]
    lines = [f"# {words['title']}: {plain(given.title)}", "", str(words["method"]), "", f"## {words['conflicts']}", ""]
    for group in disagree:
        lines += [f"### {words['topic']}: {plain(group[0].topic)}", "", *markdown_table(words["head"], _rows(group, words))]
    lines += [] if disagree else [str(words["none"]), ""]
    for name, chosen in (("facts", [item for item in facts if not item.problem]), ("missing", [item for item in facts if item.problem])):
        head = words["head" if name == "facts" else "missing_head"]
        lines += [f"## {words[name]}", "", *(markdown_table(head, _rows(chosen, words)) if chosen else [str(words["none"]), ""])]
    notes = [f"- [{number}] {plain(note)}" for number, item in enumerate(documents, start=1) for note in warning_notes(item.warnings, language)]
    lines += [f"## {words['sources']}", "", *markdown_table(words["source_head"], [
        (number, item.title, item.version, item.sha256) for number, item in enumerate(documents, start=1)])]
    lines += [f"### {words['notes']}", "", *notes, ""] if notes else []
    return "\n".join(lines).encode("utf-8")


def _table(facts: Sequence[Fact], disagree: Sequence[Sequence[Fact]], documents: Sequence[Document]) -> bytes:
    in_conflict = {fact.fact_id for group in disagree for fact in group}
    head = ("id", "topic", "value", "quote", "state", "document", "version", "place", "document_sha256", "passage_sha256",
            "in_the_document", "note")
    rows: list[tuple[object, ...]] = []
    for fact in facts:
        source = documents[fact.document - 1] if fact.problem is None else None
        state = fact.problem or ("CONFLICT" if fact.fact_id in in_conflict else "WITH_SOURCE")
        rows.append((fact.fact_id, fact.topic, fact.value, fact.quote, state, source.title if source else "", source.version if source else "",
                     fact.place, source.sha256 if source else "", fact.passage_sha256, fact.around, fact.note))
    return csv_file([head, *rows])


def evidence_pack(given: ToolInput) -> ToolResult:
    documents, rows = given.documents.get("documents", ()), given.values.get("facts") or []
    if not documents or not rows:
        raise ToolRefused("WORK_INPUT_MISSING", "documents" if not documents else "facts")
    facts = read_facts(rows, documents)
    disagree, supported = conflicts(facts), sum(fact.problem is None for fact in facts)
    outcome = Outcome.UNRESOLVED if not supported else (
        Outcome.COMPLETE if supported == len(facts) and not disagree else Outcome.PARTIAL)
    record = {"schema": "pados.evidence-pack.v1", "title": given.title, "facts": [asdict(fact) for fact in facts],
              "conflicts": [{"topic": group[0].topic, "facts": [fact.fact_id for fact in group]} for group in disagree],
              "sources": [{"number": number, "document_id": item.document_id, "title": item.title, "file_name": item.file_name,
                           "version": item.version, "sha256": item.sha256, "import_warnings": list(item.warnings)}
                          for number, item in enumerate(documents, start=1)]}
    return ToolResult(outcome, {"evidence-pack.md": _report(given, facts, disagree, documents),
                                "evidence-pack.csv": _table(facts, disagree, documents), "evidence-pack.json": json_file(record)},
                      {"facts": len(facts), "with_source": supported, "without_source": len(facts) - supported,
                       "conflicting_topics": len(disagree)})


_DOCUMENTS = tuple(Choice(f"D{number}", Label(f"第 {number} 份文件", f"Document {number}")) for number in range(1, DOCUMENTS_MAX + 1))
EVIDENCE_PACK = WorkKind(
    "EVIDENCE_PACK", "1", Label("證據包：有來源的事實與衝突", "Evidence pack: facts with sources, and conflicts"),
    Label("您逐列填寫從文件讀到的事實與引文。程式確認每段引文確實在文件中，並列出同一主題內容不同的事實。有衝突或找不到引文時，結果會標示為不完整。",
          "You enter facts you read in the documents, each with its quote. The program confirms that every quote is in the document and "
          "lists facts that say different things about the same topic. With a conflict or a missing quote the result is marked as not complete."),
    Runs.TOOL,
    inputs=(InputField("documents", FieldKind.DOCUMENTS, Label("文件", "Documents"), DOCUMENTS_MAX,
                       Label("下方以選擇的順序稱為第 1 份、第 2 份文件。", "Below they are called document 1, document 2, in the order you chose them.")),
            InputField("facts", FieldKind.TABLE, Label("事實", "Facts"), FACTS_MAX, columns=(
                Column("topic", Label("主題", "Topic"), maximum=120),
                Column("value", Label("文件說了什麼", "What the document says about it"), maximum=200),
                Column("quote", Label("引文（逐字）", "Quote, word for word"), maximum=QUOTE_MAX),
                Column("document", Label("文件", "Document"), _DOCUMENTS))),
            LANGUAGE),
    outputs=(OutputFile("evidence-pack.md", "text/markdown", Label("證據包", "Evidence pack")),
             OutputFile("evidence-pack.csv", "text/csv", Label("事實表格", "Table of facts")),
             OutputFile("evidence-pack.json", "application/json", Label("完整記錄", "Complete record"))),
    tool=evidence_pack)
