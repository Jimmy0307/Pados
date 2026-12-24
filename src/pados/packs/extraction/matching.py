# SPDX-License-Identifier: AGPL-3.0-only
"""Finding a quote as whole words and whole numbers.

"unable to ship" does not contain the quote "able to ship", and "12,500" does not contain "500": letters that match in the
middle of a word or number say something else. White space may differ (a file breaks its lines anywhere), but it may not
appear or vanish between Latin letters or digits. The one exception is a word that a line break divides; it is named.

Chinese and Japanese have no word boundaries, so a negation directly before the quote is refused instead, as in English:
the person adds it to the quote.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

CUTS, NEGATED = "QUOTE_CUTS_A_WORD", "QUOTE_LEAVES_OUT_A_NEGATION"
LINE_BREAK = "LINE_BREAK_IN_WORD"
AROUND = 60  # characters shown on each side
_WIDE = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff01-\uff0f\uff1a-\uff20\uac00-\ud7af"
_CJK = re.compile(f"[{_WIDE}\U00020000-\U0003ffff]")
_IN_WORD = rf"[^\W{_WIDE}]"  # a letter or digit of a script that writes words apart
_HYPHEN = "\\-\u2010\u2011\u2212"
_JOIN = rf"[.,:/'\u2019{_HYPHEN}\u2013]"  # holds a word or number together when a letter or digit is on both sides
_BREAK = r"(?:-?[ \t]*\r?\n[ \t]*)?"
# What must not stand directly before the quote, and directly after it. ``number``: only when the quote begins or ends with a digit.
_BEFORE = re.compile(rf"(?:{_IN_WORD}|{_IN_WORD}{_JOIN})\Z")
_BEFORE_NUMBER = re.compile(rf"(?:[{_HYPHEN}\u2013+<>\u2264\u2265\u00b1~\u2248]|\d[.,'\u2019/:])\Z")
_BEFORE_GROUP = re.compile(r"(?<!\d)\d{1,3}[ \u00a0\u2009\u202f]\Z")
_AFTER = re.compile(rf"{_IN_WORD}|{_JOIN}{_IN_WORD}")
# "5" is not "5 %", "5 million" or "5 萬", and "12" is not "12 500".
_AFTER_NUMBER = re.compile(r"\s?(?:[%\u2030\uff05十百千萬億兆万亿]|(?:hundred|thousand|million|billion|trillion)\b)|[ \u00a0\u2009\u202f]\d{3}(?!\d)",
                           re.IGNORECASE)
_NEGATION = re.compile(
    "(?:[不未無无非沒没勿毋]|沒有|没有|無法|无法|不能|不可|不得|不會|不会|不是|未能|未經|未经|禁止"
    r"|(?:\b(?:not|no|never|cannot|without|nor)|n['\u2019]t)\s+)\Z", re.IGNORECASE)


@dataclass(frozen=True)
class Found:
    around: str  # the quote in brackets, with the words before and after it
    note: str  # LINE_BREAK when a line break divided a word


def _between(left: str, right: str, spaced: bool) -> str:
    """The white space allowed between two neighbouring characters of the quote."""
    if _CJK.match(left) or _CJK.match(right):
        return r"\s*"
    if spaced:
        return r"\s+"
    return _BREAK if left.isalpha() and right.isalpha() else ""


def _pattern(quote: str, flags: int = 0) -> re.Pattern[str]:
    words, parts = " ".join(quote.split()), []
    for at, char in enumerate(words):
        if char == " ":
            continue
        if at:
            spaced = words[at - 1] == " "
            parts.append(_between(words[at - 2] if spaced else words[at - 1], char, spaced))
        parts.append(re.escape(char))
    return re.compile("".join(parts), flags)


def _cuts(text: str, start: int, end: int) -> bool:
    """Whether the hit begins or ends inside a word or a number of the text."""
    before, after, first, last = text[max(0, start - 8):start], text[end:end + 8], text[start], text[end - 1]
    if not _CJK.match(first) and re.match(rf"{_IN_WORD}|{_JOIN}", first) and _BEFORE.search(before):
        return True
    if not _CJK.match(last) and re.match(rf"{_IN_WORD}|{_JOIN}", last) and _AFTER.match(after):
        return True
    group = re.match(r"\d+", text[start:end])
    if group and (_BEFORE_NUMBER.search(before) or (len(group[0]) == 3 and _BEFORE_GROUP.search(before))):
        return True
    return last.isdigit() and bool(_AFTER_NUMBER.match(after))


def _divided(hit: str) -> bool:
    return bool(re.search(rf"{_IN_WORD}-?[ \t]*\r?\n[ \t]*{_IN_WORD}", hit))


def _hits(quote: str, text: str, flags: int = 0) -> Iterator[tuple[int, int]]:
    pattern, at = _pattern(quote, flags), 0
    while (hit := pattern.search(text, at)) is not None:
        yield hit.span()
        at = hit.start() + 1


def whole(words: str, text: str) -> Iterator[tuple[int, int]]:
    """Every place where the words stand whole, in upper or lower case. For a search, where the reader judges what it means."""
    end = 0
    for start, stop in _hits(words, text, re.IGNORECASE):
        if start >= end and not _cuts(text, start, stop):
            end = stop
            yield start, stop


def search(quote: str, text: str) -> Found | str | None:
    """The first place where the quote stands whole; else the reason why its letters do not count; else None."""
    reason = None
    for start, end in _hits(quote, text):
        if _cuts(text, start, end):
            reason = reason or CUTS
        elif _NEGATION.search(text[max(0, start - 12):start]):
            reason = NEGATED
        else:
            left, right = text[max(0, start - AROUND):start], text[end:end + AROUND]
            around = f"{'…' if start > AROUND else ''}{left}[{text[start:end]}]{right}{'…' if end + AROUND < len(text) else ''}"
            joined = len(re.findall(r"\s+", text[start:end])) > len(quote.split()) - 1
            return Found(" ".join(around.split()), LINE_BREAK if joined and _divided(text[start:end]) else "")
    return reason
