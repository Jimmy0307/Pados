# SPDX-License-Identifier: AGPL-3.0-only
"""The words of the research files, in both languages, and the escaping of what a person or a document wrote."""
from __future__ import annotations

from types import MappingProxyType

from pados.packs.research.discussion import CITATION
from pados.work_kinds.contract import Label

LABELS = MappingProxyType({
    # the parts of a file
    "question": Label("研究問題", "Research question"), "criteria": Label("納入條件", "Inclusion criteria"),
    "hypotheses": Label("假設", "Hypotheses"), "comparison": Label("支持與反對的證據", "Evidence for and against"),
    "evidence": Label("證據", "Evidence"), "gaps": Label("缺口", "Gaps"), "sources": Label("來源文件", "Sources"),
    "discussion": Label("討論", "Discussion"), "left_out": Label("未列入的句子", "Sentences left out"),
    "limits": Label("這份檔案的界限", "What this file does not say"), "passages": Label("找到的段落", "Passages found"),
    "rules": Label("事先訂下的規則", "Rules set beforehand"),
    # columns and small words
    "quotes": Label("引文", "Quote"), "place": Label("位置", "Place"), "stance": Label("立場", "Stance"),
    "note": Label("備註", "Note"), "documents": Label("文件數", "Documents"), "none": Label("（無）", "(none)"),
    "version": Label("版本", "version"), "passage": Label("段落", "passage"), "terms": Label("搜尋詞", "Search terms"),
    "no_source": Label("沒有引用來源", "no source cited"), "not_evidence": Label("不算作證據", "not counted as evidence"),
    "budget": Label("步驟上限", "Most steps"), "enough": Label("每個假設所需的引文數", "Quotes wanted for each hypothesis"),
    # stances
    "FOR": Label("支持", "For"), "AGAINST": Label("反對", "Against"), "NEITHER": Label("兩者皆非", "Neither"),
    "OPEN": Label("尚未判斷", "Not judged yet"),
    # what became of a quote or a sentence
    "FOUND": Label("引文在該版本中找到", "Quote found in this version"),
    "QUOTE_NOT_FOUND": Label("在該文件版本中找不到這段引文", "The quote is not in this version of the document"),
    "QUOTE_TOO_SHORT": Label("引文太短，無法確認位置", "The quote is too short to fix its place"),
    "DOCUMENT_NOT_CHOSEN": Label("沒有選擇這份文件", "This document was not chosen"),
    "HYPOTHESIS_NOT_WRITTEN": Label("沒有這個假設", "There is no such hypothesis"),
    "CITATION_WITHOUT_ANCHOR": Label("引用了不存在、找不到或尚未判斷的證據",
                                     "It cites evidence that does not exist, was not found or is not judged"),
    "CLAIMS_TOO_MUCH": Label("用了證明、首創或顯著一類的字眼，這裡無法支持",
                             "It uses a word of proof, novelty or significance, which nothing here can support"),
    # gaps
    "NO_EVIDENCE": Label("還沒有任何支持或反對的引文", "No quote for or against yet"),
    "NOTHING_AGAINST": Label("只有支持的引文；尚未找到或尚未尋找反對的內容",
                             "Only quotes for it; nothing against was found or looked for"),
    "NOTHING_FOR": Label("只有反對的引文", "Only quotes against it"),
    "ONE_DOCUMENT": Label("所有引文都來自同一份文件", "All quotes come from one document"),
    "TOO_FEW": Label("引文數少於事先訂下的數量", "Fewer quotes than set beforehand"),
    "NOT_JUDGED": Label("引文找到了，但還沒有人判斷立場", "The quote was found, but nobody has judged it yet"),
    "NO_ANCHOR": Label("引文沒有找到，因此不算作證據", "The quote was not found, so it is not evidence"),
    "DOCUMENT_NOT_USED": Label("這份文件沒有用到任何引文", "No quote from this document is used"),
    # who wrote the discussion
    "PERSON": Label("由使用者撰寫。", "Written by a person."),
    "MODEL_DRAFT": Label("草稿：這段文字來自 AI 模型。程式只檢查了引用是否存在，沒有檢查內容是否正確。",
                         "Draft: this text comes from an AI model. Code checked that its citations exist, not that it is "
                         "right."),
    "limits_text": Label("程式確認每段引文一字不差地出現在所列的文件版本中，並計算數量。立場是使用者的判斷。引文的多寡不代表假設成立與否；"
                         "這份檔案沒有證明任何事，也不判斷新穎性或重要性。",
                         "Code confirmed that every quote stands word for word in the listed version of the document, and "
                         "counted. The stance is a person's judgement. The number of quotes does not decide a hypothesis; "
                         "this file shows no proof and does not judge how new or important anything is."),
    "passages_text": Label("這是含有搜尋詞的句子，供您閱讀；還不是證據，也沒有立場。",
                           "These are sentences that hold the search terms, for you to read. They are not evidence yet and "
                           "have no stance."),
})
LANGUAGES = ("zh", "en")


class Words:
    def __init__(self, language: str) -> None:
        self._chinese = language == "zh"

    def __getitem__(self, key: str) -> str:
        label = LABELS[key]
        return label.zh if self._chinese else label.en


def escaped(value: str) -> str:
    """One line of plain text in Markdown; its brackets are escaped, so it can not pass for a citation."""
    return "".join(f"\\{ch}" if ch in "\\`*_[]<>#|&" else ch for ch in " ".join(value.split()))


def escaped_with_citations(value: str) -> str:
    """``(`` or ``:`` straight after a citation would make a link of it, or give every ``[E1]`` a target."""
    parts, last = [], 0
    for found in CITATION.finditer(value):
        parts += [_after(value[last:found.start()], last), " " if value[:found.start()].endswith(" ") else "", found[0]]
        last = found.end()
    return "".join([*parts, _after(value[last:], last)])


def _after(text: str, place: int) -> str:
    return f"\\{escaped(text)}" if place and text[:1] in {"(", ":"} else escaped(text)


def csv_cell(value: str) -> str:
    """A CSV cell that no spreadsheet program takes for a formula."""
    return f"'{value}" if value[:1] in {"=", "+", "-", "@", "\t", "\r"} else value
