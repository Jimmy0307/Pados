# SPDX-License-Identifier: AGPL-3.0-only
"""A report of exact quotes: every place where the chosen documents contain the words a person asks for.

It finds letters, not meaning: no model takes part, nothing is summarized, and a word without a quote is named. (The
report of ``pados.packs.intelligence`` is something else: it describes one governed run and needs its ledger entry.)
"""
from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from pados.packs.extraction.matching import divides, whole
from pados.packs.extraction.places import place
from pados.work_kinds.contract import (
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
from pados.work_kinds.writing import (
    LANGUAGE,
    csv_file,
    json_file,
    markdown_table,
    plain,
    warning_notes,
)

TERMS_MAX, QUOTES_MAX, QUOTE_CHARS = 20, 500, 400
_WORDS = {
    "zh": {"title": "引文報告", "method": "逐字搜尋所選文件（不分大小寫），沒有使用 AI，也沒有摘要或解釋。只找相同的字，不找相同的意思。英文字與數字必須完整相符：找 part 不會找到 parts，找 12 不會找到 12.5。中文沒有字詞的界線，因此也會在較長的詞中找到。",
           "sources": "來源文件", "found": "找到的引文", "none": "在匯入時讀到的文字中沒有這個詞。圖片與下列未讀取的部分沒有搜尋。", "cut": "引文超過 {max} 則，其餘 {left} 則未列出。",
           "shortened": "「…」表示引文在該處縮短，沒有列出整段文字。", "head": ("詞", "引文數", "出現次數"), "times": "在此引文中出現 {n} 次", "notes": "匯入時的說明", "source_head": ("編號", "文件", "版本", "SHA-256"), "digest": "段落 SHA-256"},
    "en": {"title": "Report of quotes", "method": "Searched the chosen documents for the exact words, upper or lower case. No "
           "AI, no summary and no interpretation. It finds the same words, not the same meaning. Words and numbers must be whole: part does not find parts, and 12 does "
           "not find 12.5. Chinese has no word boundaries, so a word is also found inside a longer one.",
           "sources": "Source documents", "found": "Quotes", "none": "This is not in the text that was imported. Pictures and the parts listed as not read were not searched.",
           "cut": "More than {max} quotes were found; {left} are not listed.", "shortened": "… means that the quote is shortened there.", "head": ("Words", "Quotes", "Times found"),
           "times": "found {n} times in this quote", "notes": "Notes of the import",
           "source_head": ("No.", "Document", "Version", "SHA-256"), "digest": "SHA-256 of the passage"}}


@dataclass(frozen=True)
class Quote:
    term: str
    document: int  # number in the list of sources, from 1
    place: str
    section: str
    quote: str
    passage_sha256: str
    times: int  # how often the words are in this quote
    cut_start: bool = False  # the line goes on before the quote
    cut_end: bool = False

    @property
    def shown(self) -> str:
        return f"{'… ' if self.cut_start else ''}{plain(self.quote, QUOTE_CHARS + len(self.term))}{' …' if self.cut_end else ''}"

    @property
    def cut(self) -> str:
        return ", ".join(name for name, was in (("start", self.cut_start), ("end", self.cut_end)) if was)


def terms_of(values: Mapping[str, Any]) -> list[str]:
    terms = list(dict.fromkeys(" ".join(line.split()) for line in str(values.get("terms") or "").split("\n")))
    terms = [term for term in terms if term]
    if not terms:
        raise ToolRefused("WORK_INPUT_MISSING", "terms")
    if len(terms) > TERMS_MAX or any(len(term) < 2 for term in terms):
        raise ToolRefused("QUOTE_WORDS_INVALID")
    return terms


def _check(values: Mapping[str, Any]) -> None:
    terms_of(values)


def _around(text: str, start: int, end: int) -> tuple[str, bool, bool]:
    """The line of the hit, or the part of a long line around it, and whether it was cut before and after. Always an exact
    piece of the text that begins and ends with whole words."""
    first, last = text.rfind("\n", 0, start) + 1, text.find("\n", end)
    last = len(text) if last < 0 else last
    spare = max(0, (QUOTE_CHARS - (end - start)) // 2)
    left, right = max(first, start - spare), min(last, end + spare)
    while left < start and left > first and divides(text, left):
        left += 1
    while right > end and right < last and divides(text, right):
        right -= 1
    return text[left:right].strip(), bool(text[first:left].strip()), bool(text[right:last].strip())


def _in_passage(term: str, number: int, passage: Passage) -> Iterator[Quote]:
    digest = hashlib.sha256(passage.text.encode("utf-8")).hexdigest()
    found = Counter(_around(passage.text, *hit) for hit in whole(term, passage.text))
    for (quote, cut_start, cut_end), times in found.items():
        yield Quote(term, number, place(passage), passage.section or "", quote, digest, times, cut_start, cut_end)


def find(terms: Sequence[str], documents: Sequence[Document]) -> list[Quote]:
    return [quote for term in terms for number, document in enumerate(documents, start=1)
            for passage in document.passages for quote in _in_passage(term, number, passage)]


def _report(title: str, terms: Sequence[str], documents: Sequence[Document], quotes: Sequence[Quote], left: int,
            words: Mapping[str, Any]) -> str:
    counts = [(term, sum(quote.term == term for quote in quotes), sum(quote.times for quote in quotes if quote.term == term))
              for term in terms]
    language = "en" if words is _WORDS["en"] else "zh"
    notes = [f"- [{number}] {plain(note)}" for number, item in enumerate(documents, start=1) for note in warning_notes(item.warnings, language)]
    lines = [f"# {words['title']}: {plain(title)}", "", words["method"], "",
             *markdown_table(words["head"], counts), f"## {words['sources']}", "",
             *markdown_table(words["source_head"], [(number, item.title, item.version, item.sha256)
                                                    for number, item in enumerate(documents, start=1)]),
             *([f"### {words['notes']}", "", *notes, ""] if notes else []), f"## {words['found']}", ""]
    if left:
        lines += [words["cut"].format(max=QUOTES_MAX, left=left), ""]
    if any(quote.cut for quote in quotes):
        lines += [words["shortened"], ""]
    for term, count, _ in counts:
        lines += [f"### {plain(term)}", "", *([] if count else [words["none"], ""])]
        for quote in quotes:
            if quote.term == term:
                section = f", {plain(quote.section)}" if quote.section else ""
                lines += [f"> {quote.shown}", "",
                          f"[{quote.document}] {plain(quote.place)}{section}; {words['digest']} `{quote.passage_sha256}`"
                          + (f"; {words['times'].format(n=quote.times)}" if quote.times > 1 else ""), ""]
    return "\n".join(lines)


def quote_report(given: ToolInput) -> ToolResult:
    documents, terms = given.documents.get("documents", ()), terms_of(given.values)
    if not documents:
        raise ToolRefused("WORK_INPUT_MISSING", "documents")
    found = find(terms, documents)
    quotes, left = found[:QUOTES_MAX], max(0, len(found) - QUOTES_MAX)
    without = [term for term in terms if not any(quote.term == term for quote in found)]
    sources = [{"number": number, "title": item.title, "file_name": item.file_name, "version": item.version,
                "sha256": item.sha256, "import_warnings": list(item.warnings)} for number, item in enumerate(documents, start=1)]
    record = {"schema": "pados.quote-report.v1", "terms": terms, "sources": sources, "quotes": [asdict(item) for item in quotes],
              "without_quote": without, "not_listed": left}
    rows = [("term", "document", "version", "place", "section", "quote", "cut", "times", "document_sha256", "passage_sha256"),
            *((item.term, documents[item.document - 1].title, documents[item.document - 1].version, item.place, item.section,
               item.quote, item.cut, item.times, documents[item.document - 1].sha256, item.passage_sha256) for item in quotes)]
    words = _WORDS[str(given.values.get("language") or "zh")]
    return ToolResult(Outcome.PARTIAL if without or left else Outcome.COMPLETE,
                      {"quotes.md": _report(given.title, terms, documents, quotes, left, words).encode("utf-8"),
                       "quotes.csv": csv_file(rows), "quotes.json": json_file(record)},
                      {"documents": len(documents), "words": len(terms), "quotes": len(found), "times_found": sum(item.times for item in found), "not_listed": left,
                       "words_without_quote": len(without)})


QUOTE_REPORT = WorkKind(
    "QUOTE_REPORT", "5", Label("從文件找出引文", "Find quotes in documents"),
    Label("列出所選文件中含有指定詞語的每一處原文，附上位置與雜湊值。只找相同的字，不判斷意思；有詞語找不到時，結果會標示為不完整。",
          "Lists every place where the chosen documents contain your words: the exact text, where it is, and its digest. It "
          "finds the same words, not the same meaning. When a word is not found, the result is marked as not complete."),
    Runs.TOOL,
    inputs=(InputField("documents", FieldKind.DOCUMENTS, Label("文件", "Documents"), 10),
            InputField("terms", FieldKind.TEXT, Label("要找的詞語", "Words to look for"), 1000,
                       Label("每行一個，最多 20 個，每個至少 2 個字。", "One on each line, at most 20, each with 2 or more "
                             "characters.")),
            LANGUAGE),
    outputs=(OutputFile("quotes.md", "text/markdown", Label("引文報告", "Report of quotes")),
             OutputFile("quotes.csv", "text/csv", Label("引文表格", "Table of quotes")),
             OutputFile("quotes.json", "application/json", Label("完整資料", "Full data"))),
    tool=quote_report, check=_check)
