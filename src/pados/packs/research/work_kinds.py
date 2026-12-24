# SPDX-License-Identifier: AGPL-3.0-only
"""Four kinds of work for research with the project's own documents. All are deterministic; none uses a model.

They share one set of inputs, the dossier of a campaign (``pados.research_campaigns``), so a person fills it in once.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from pados.packs.research import render
from pados.packs.research.comparison import compare
from pados.packs.research.discussion import citations_in, judge
from pados.packs.research.evidence import Dossier, Stance, read_dossier, read_hypotheses
from pados.packs.research.passages import QUOTE_MAX, find
from pados.packs.research.words import LABELS, LANGUAGES, Words
from pados.work_kinds.contract import (
    Choice,
    Column,
    FieldKind,
    InputField,
    Label,
    Outcome,
    OutputFile,
    Runs,
    ToolInput,
    ToolRefused,
    ToolResult,
    WorkKind,
)
from pados.work_kinds.writing import warning_notes

HYPOTHESES_MAX, DOCUMENTS_MAX, EVIDENCE_MAX = 8, 8, 40


def _words(given: ToolInput) -> Words:
    language = str(given.values.get("language") or "")
    if language not in LANGUAGES:
        raise ToolRefused("WORK_INPUT_MISSING")
    return Words(language)


def _markdown(lines: Sequence[str]) -> bytes:
    return "\n".join(lines).encode("utf-8")


def _json(record: Mapping[str, Any]) -> bytes:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def _record(dossier: Dossier) -> dict[str, Any]:
    return {"question": dossier.question, "criteria": dossier.criteria,
            "hypotheses": [{"key": item.key, "statement": item.statement} for item in dossier.hypotheses],
            "documents": [{"key": f"D{number}", "document_id": item.document_id, "version": item.version,
                           "title": item.title, "file_name": item.file_name, "sha256": item.sha256,
                           "warnings": list(item.warnings)}
                          for number, item in enumerate(dossier.documents, start=1)],
            "evidence": [item.record() for item in dossier.items]}


def _sources(dossier: Dossier, given: ToolInput, words: Words) -> list[str]:
    language = str(given.values["language"])
    return render.sources(dossier, words, [warning_notes(item.warnings, language) for item in dossier.documents])


def _outcome(dossier: Dossier, complete: bool = True) -> Outcome:
    if not dossier.usable:
        return Outcome.UNRESOLVED
    return Outcome.COMPLETE if dossier.settled and complete else Outcome.PARTIAL


def _counts(dossier: Dossier) -> dict[str, Any]:
    return {"rows": len(dossier.items), "quotes_found": sum(item.anchor is not None for item in dossier.items),
            "usable": len(dossier.usable), "not_judged": sum(item.stance is Stance.OPEN for item in dossier.items),
            "without_place": [item.evidence_id for item in dossier.items if item.anchor is None]}


def _enough(given: ToolInput) -> int:
    return int(str(given.values.get("enough_quotes") or "1"))


# --- the tools --------------------------------------------------------------------------------------------------------
def find_passages(given: ToolInput) -> ToolResult:
    words, hypotheses = _words(given), read_hypotheses(given)
    documents = given.documents.get("documents", ())
    if not documents:
        raise ToolRefused("WORK_INPUT_MISSING")
    found = find(hypotheses, documents)
    dossier = Dossier("", "", hypotheses, documents, ())
    with_terms = sum(bool(item.terms) for item in hypotheses)
    outcome = Outcome.UNRESOLVED if not with_terms else (
        Outcome.COMPLETE if with_terms == len(hypotheses) else Outcome.PARTIAL)
    lines = [*render.passages(found, render.head(dossier, given.title, words), words), *_sources(dossier, given, words)]
    return ToolResult(outcome, {"passages.md": _markdown(lines), "passages.json": _json(
        {**_record(dossier), "passages": [item.record() for item in found]})},
        {"passages": len(found), "documents": len(documents),
         "hypotheses_without_search_terms": [item.key for item in hypotheses if not item.terms],
         "hypotheses_without_passage": sorted({item.key for item in hypotheses} - {item.hypothesis for item in found})})


def evidence_table(given: ToolInput) -> ToolResult:
    words, dossier = _words(given), read_dossier(given)
    if not dossier.items:
        raise ToolRefused("WORK_INPUT_MISSING")
    lines = [*render.head(dossier, given.title, words), *render.evidence(dossier, words), *_sources(dossier, given, words),
             *render.limits(words)]
    return ToolResult(_outcome(dossier), {"evidence.md": _checked(lines, dossier), "evidence.csv": render.evidence_csv(dossier),
                                          "evidence.json": _json(_record(dossier))}, _counts(dossier))


def comparison(given: ToolInput) -> ToolResult:
    words, dossier = _words(given), read_dossier(given)
    if not dossier.items:
        raise ToolRefused("WORK_INPUT_MISSING")
    found = compare(dossier, _enough(given))
    lines = [*render.head(dossier, given.title, words), *render.comparison(found, words), *render.gaps(found, words),
             *render.evidence(dossier, words), *_sources(dossier, given, words), *render.limits(words)]
    return ToolResult(_outcome(dossier), {"comparison.md": _checked(lines, dossier), "comparison.json": _json(
        {**_record(dossier), "comparison": found.record()})}, {**_counts(dossier), "gaps": len(found.gaps)})


def _rules(given: ToolInput, words: Words) -> list[str]:
    set_before = [f"- {words['enough']}: {_enough(given)}"]
    if given.values.get("budget_steps"):
        set_before.append(f"- {words['budget']}: {given.values['budget_steps']}")
    return [f"## {words['rules']}", "", *set_before, ""]


def report(given: ToolInput) -> ToolResult:
    words, dossier = _words(given), read_dossier(given)
    found = compare(dossier, _enough(given))
    text, origin = str(given.values.get("discussion") or ""), str(given.values.get("discussion_origin") or "PERSON")
    sentences = judge(text, {item.evidence_id for item in dossier.usable})
    lines = [*render.head(dossier, given.title, words), *_rules(given, words), *render.comparison(found, words),
             *render.discussion(sentences, origin, words), *render.gaps(found, words), *render.evidence(dossier, words),
             *_sources(dossier, given, words), *render.limits(words)]
    record = {**_record(dossier), "comparison": found.record(), "discussion_origin": origin if text else None,
              "discussion": [{"text": item.text, "citations": item.citations, "verdict": item.verdict.value}
                             for item in sentences]}
    left_out = sum(not item.kept for item in sentences)
    return ToolResult(_outcome(dossier, complete=not left_out),
                      {"research-report.md": _checked(lines, dossier), "research-report.json": _json(record)},
                      {**_counts(dossier), "gaps": len(found.gaps), "sentences": len(sentences),
                       "sentences_left_out": left_out,
                       "sentences_without_source": sum(item.kept and not item.citations for item in sentences)})


def _checked(lines: Sequence[str], dossier: Dossier) -> bytes:
    """The last look at the finished text: no citation in it without a usable anchor, wherever it came from."""
    text = "\n".join(lines)
    if not set(citations_in(text)) <= {item.evidence_id for item in dossier.usable}:
        raise ToolRefused("RESEARCH_CITATION_WITHOUT_ANCHOR")
    return text.encode("utf-8")


# --- the form ---------------------------------------------------------------------------------------------------------
def _numbered(letter: str, count: int) -> tuple[Choice, ...]:
    return tuple(Choice(f"{letter}{n}", Label(f"{letter}{n}", f"{letter}{n}")) for n in range(1, count + 1))


def _counted(*numbers: int) -> tuple[Choice, ...]:
    return tuple(Choice(str(n), Label(str(n), str(n))) for n in numbers)


_QUESTION = InputField("question", FieldKind.TEXT, Label("研究問題", "Research question"), 500, required=False)
_CRITERIA = InputField("criteria", FieldKind.TEXT, Label("納入條件", "Inclusion criteria"), 1000,
                       Label("什麼樣的內容才算數。每行一條。", "What may count as evidence. One on each line."), required=False)
_HYPOTHESES = InputField("hypotheses", FieldKind.TABLE, Label("假設", "Hypotheses"), HYPOTHESES_MAX, columns=(
    Column("key", Label("編號", "Number"), _numbered("H", HYPOTHESES_MAX)),
    Column("statement", Label("假設內容", "What it says"), maximum=300),
    Column("terms", Label("搜尋詞（以逗號分隔）", "Search terms (separated by commas)"), required=False, maximum=200)))
_DOCUMENTS = InputField("documents", FieldKind.DOCUMENTS, Label("來源文件", "Sources"), DOCUMENTS_MAX,
                        Label("依選擇順序編為 D1、D2……", "Numbered D1, D2 ... in the order you choose them."))
_ROWS = (
    Column("hypothesis", Label("假設", "Hypothesis"), _numbered("H", HYPOTHESES_MAX)),
    Column("document", Label("文件", "Document"), _numbered("D", DOCUMENTS_MAX)),
    Column("quote", Label("引文（逐字）", "Quote (word for word)"), maximum=QUOTE_MAX),
    Column("stance", Label("您的判斷", "Your judgement"),
           tuple(Choice(item.value, LABELS[item.value]) for item in (Stance.OPEN, *(one for one in Stance if one is not Stance.OPEN)))),
    Column("passage", Label("段落編號", "Passage number"), required=False, maximum=6),
    Column("note", Label("備註", "Note"), required=False, maximum=200))
_EVIDENCE_HELP = Label("程式會檢查每段引文是否一字不差地出現在所選的文件版本中。立場由您判斷。",
                       "Code checks that each quote stands word for word in the chosen version. The judgement is yours.")
_EVIDENCE = InputField("evidence", FieldKind.TABLE, LABELS["evidence"], EVIDENCE_MAX, _EVIDENCE_HELP, columns=_ROWS)
_EVIDENCE_OPTIONAL = InputField("evidence", FieldKind.TABLE, LABELS["evidence"], EVIDENCE_MAX, _EVIDENCE_HELP,
                                required=False, columns=_ROWS)
_ENOUGH = InputField("enough_quotes", FieldKind.CHOICE, LABELS["enough"], 1, choices=_counted(1, 2, 3, 5))
_LANGUAGE = InputField("language", FieldKind.CHOICE, Label("檔案語言", "Language of the files"), 1, choices=(
    Choice("zh", Label("繁體中文", "Traditional Chinese")), Choice("en", Label("英文", "English"))))
_REPORT_ONLY = (
    InputField("discussion", FieldKind.TEXT, LABELS["discussion"], 3000,
               Label("以 [E1] 引用證據。引用不存在的證據，或宣稱證明、首創、顯著的句子不會列入報告。",
                     "Cite evidence with [E1]. A sentence that cites missing evidence, or claims proof, novelty or "
                     "significance, is left out of the report."), required=False),
    InputField("discussion_origin", FieldKind.CHOICE, Label("討論文字的來源", "Who wrote the discussion"), 1, required=False,
               choices=(Choice("PERSON", Label("我自己寫的", "I wrote it")),
                        Choice("MODEL_DRAFT", Label("AI 模型的草稿", "Draft by an AI model")))),
    InputField("budget_steps", FieldKind.CHOICE, LABELS["budget"], 1, required=False, choices=_counted(5, 10, 20, 40)))


def _out(name: str, media_type: str, zh: str, en: str) -> OutputFile:
    return OutputFile(name, media_type, Label(zh, en))


WORK_KINDS = (
    WorkKind("RESEARCH_FIND_PASSAGES", "2", Label("研究：尋找段落", "Research: find passages"),
             Label("列出來源文件中含有搜尋詞的句子與位置，供您閱讀。不使用 AI，也不判斷立場。",
                   "Lists the sentences of your sources that hold the search terms, with their place, for you to read. No "
                   "AI; it suggests no judgement."), Runs.TOOL,
             inputs=(_HYPOTHESES, _DOCUMENTS, _LANGUAGE),
             outputs=(_out("passages.md", "text/markdown", "找到的段落", "Passages found"),
                      _out("passages.json", "application/json", "段落與位置", "Passages and places")), tool=find_passages),
    WorkKind("RESEARCH_EVIDENCE_TABLE", "2", Label("研究：證據表", "Research: evidence table"),
             Label("檢查每段引文是否在確切的文件版本中，並記錄位置與雜湊。",
                   "Checks every quote against the exact version of its document and records place and digest."), Runs.TOOL,
             inputs=(_QUESTION, _CRITERIA, _HYPOTHESES, _DOCUMENTS, _EVIDENCE, _LANGUAGE),
             outputs=(_out("evidence.md", "text/markdown", "證據表", "Evidence table"),
                      _out("evidence.csv", "text/csv", "證據表（CSV）", "Evidence table (CSV)"),
                      _out("evidence.json", "application/json", "證據與位置", "Evidence and places")), tool=evidence_table),
    WorkKind("RESEARCH_COMPARISON", "2", Label("研究：假設比較", "Research: compare hypotheses"),
             Label("並列每個假設的支持與反對引文，並指出缺口。只計數，不下結論。",
                   "Puts the quotes for and against each hypothesis side by side and names the gaps. It counts and gives no "
                   "verdict."), Runs.TOOL,
             inputs=(_QUESTION, _CRITERIA, _HYPOTHESES, _DOCUMENTS, _EVIDENCE, _ENOUGH, _LANGUAGE),
             outputs=(_out("comparison.md", "text/markdown", "假設比較", "Comparison of the hypotheses"),
                      _out("comparison.json", "application/json", "比較與缺口", "Comparison and gaps")), tool=comparison),
    WorkKind("RESEARCH_REPORT", "2", Label("研究：附引用的報告", "Research: report with citations"),
             Label("把問題、證據、比較、缺口與您的討論整理成報告。每個引用都必須對應到確切的文件版本。",
                   "Arranges question, evidence, comparison, gaps and your discussion into a report. Every citation must "
                   "lead to an exact document version."), Runs.TOOL,
             inputs=(_QUESTION, _CRITERIA, _HYPOTHESES, _DOCUMENTS, _EVIDENCE_OPTIONAL, _ENOUGH, _LANGUAGE, *_REPORT_ONLY),
             outputs=(_out("research-report.md", "text/markdown", "研究報告", "Research report"),
                      _out("research-report.json", "application/json", "證據、比較與句子檢查",
                           "Evidence, comparison and checked sentences")), tool=report),
)
