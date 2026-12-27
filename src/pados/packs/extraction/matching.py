# SPDX-License-Identifier: AGPL-3.0-only
"""Finding a quote as whole words and whole numbers.

"unable to ship" does not contain the quote "able to ship", and "12,500" does not contain "500": letters that match in the
middle of a word or number say something else. White space may differ (a file breaks its lines anywhere), but it may not
appear or vanish between Latin letters or digits. The one exception is a word that a line break divides; it is named. A
quote that begins or ends at such a break ("un-" / "able to ship") is refused: nobody can tell there what belongs together.

Chinese and Japanese have no word boundaries, so a negation directly before the quote is refused instead, as in English:
the person adds it to the quote.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

CUTS, NEGATED = "QUOTE_CUTS_A_WORD", "QUOTE_LEAVES_OUT_A_NEGATION"
DIVIDED = "QUOTE_AT_A_DIVIDED_WORD_OR_NUMBER"
LINE_BREAK = "LINE_BREAK_IN_WORD"
AROUND = 60  # characters shown on each side
_NEAR = 80  # characters read on each side
_UNSEEN = "\u00ad\u200b\u200c\u200d\u2060\ufeff"  # soft hyphen, zero width: they divide a word without showing it
_WIDE = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff01-\uff0f\uff1a-\uff20\uac00-\ud7af"
_CJK = re.compile(f"[{_WIDE}\U00020000-\U0003ffff]")
_IN_WORD = rf"[^\W{_WIDE}]"  # a letter or digit of a script that writes words apart
_HYPHEN = "\\-\u2010\u2011\u2212"
_JOIN = rf"[.,:/'\u2019{_HYPHEN}\u2013]"  # holds a word or number together when a letter or digit is on both sides
_NEW_LINE = r"[^\S\r\n\f\v\x85\u2028\u2029]*[\r\n\f\v\x85\u2028\u2029]\s*"
_BREAK = rf"[{_UNSEEN}]*(?:{_NEW_LINE}|[{_HYPHEN}]\s+)?"  # the import puts the lines of a PDF page behind each other, with a space
_AFTER_JOIN = rf"[{_UNSEEN}]*(?:{_NEW_LINE})?"  # "well-" / "known", "-" / "500"
# After "3." a new sentence may begin with "5". The white space is captured, so that the hit can be refused with its reason.
_AFTER_POINT = rf"[{_UNSEEN}]*(\s*)"
# What must not stand directly before the quote, and directly after it. ``number``: only when the quote begins or ends with a digit.
_BEFORE = re.compile(rf"(?:{_IN_WORD}|{_IN_WORD}{_JOIN})\Z")
_BEFORE_NUMBER = re.compile(rf"(?:[{_HYPHEN}\u2013+<>\u2264\u2265\u00b1~\u2248]|[\u2212\u2264\u2265\u00b1\u2248<]\s+|\d[.,'\u2019/:])\Z")
# The same where a line ends in between. A comma or point divides a number only between digits, or every sentence would count.
_BEFORE_BREAK = re.compile(rf"{_IN_WORD}[{_HYPHEN}]\s+\Z")
_BEFORE_BREAK_NUMBER = re.compile(rf"(?:[{_HYPHEN}\u2013+]{_NEW_LINE}|\S[^\S\r\n]+[{_HYPHEN}+]\s+|\d[.,'\u2019]{_NEW_LINE})\Z")
_AFTER_BREAK = re.compile(rf"[{_HYPHEN}]\s+{_IN_WORD}")
_AFTER_BREAK_NUMBER = re.compile(rf"[.,'\u2019\u2013]{_NEW_LINE}\d|[.,'\u2019]\s+\d{{3}}(?!\d)")
_BEFORE_BREAK_GROUP = re.compile(r"(?<!\d)\d{1,3}[.,'\u2019]\s+\Z")  # "12, 500": thousands or a list, nobody can tell
_BEFORE_GROUP = re.compile(r"(?<!\d)\d{1,3}[ \u00a0\u2009\u202f]\Z")
_AFTER = re.compile(rf"{_IN_WORD}|{_JOIN}{_IN_WORD}")
# "5" is not "5 %", "5 million" or "5 萬", and "12" is not "12 500".
_AFTER_NUMBER = re.compile(r"\s*(?:[%\u2030\uff05十百千萬億兆万亿]|(?:hundred|thousand|million|billion|trillion)\b)|[ \u00a0\u2009\u202f]\d{3}(?!\d)",
                           re.IGNORECASE)
_NEGATION = re.compile(
    "(?:(?:[不未無无非沒没勿毋]|沒有|没有|無法|无法|不能|不可|不得|不會|不会|不是|未能|未經|未经|禁止)\\s*"
    r"|(?:\b(?:not|no|never|cannot|without|nor)|n['\u2019]t)\s+)\Z", re.IGNORECASE)


@dataclass(frozen=True)
class Found:
    around: str  # the quote in brackets, with the words before and after it
    note: str  # LINE_BREAK when a line break divided a word


def divides(text: str, at: int) -> bool:
    """Whether a cut before the character ``at`` goes through a word or number, also a joined one ("well-known", "12.5")."""
    return 0 < at < len(text) and not any(char.isspace() or _CJK.match(char) for char in text[at - 1:at + 1])


def _seen(text: str) -> str:
    """Without the characters nobody sees. A soft hyphen at the end of a line is a hyphen there."""
    shown = re.sub(rf"\u00ad(?={_NEW_LINE})", "-", text)
    return re.sub(f"[{_UNSEEN}]", "", shown)


def _between(left: str, right: str, spaced: bool) -> str:
    """The white space allowed between two neighbouring characters of the quote."""
    if _CJK.match(left) or _CJK.match(right):
        return r"\s*"
    if spaced:
        return rf"[{_UNSEEN}]*\s[\s{_UNSEEN}]*"
    if left.isalpha() and right.isalpha():
        return _BREAK
    if left in ".,:/'\u2019" and right.isdigit():
        return _AFTER_POINT
    return _AFTER_JOIN if re.match(rf"[{_HYPHEN}]", left) else f"[{_UNSEEN}]*"


def _pattern(quote: str, flags: int = 0) -> re.Pattern[str]:
    words, parts = " ".join(_seen(quote).split()), []
    for at, char in enumerate(words):
        if char == " ":
            continue
        if at:
            spaced = words[at - 1] == " "
            parts.append(_between(words[at - 2] if spaced else words[at - 1], char, spaced))
        parts.append(re.escape(char))
    return re.compile("".join(parts), flags)


def _cuts(hit: str, before: str, after: str) -> str | None:
    """Why the hit is only a part: it begins or ends inside a word or a number of the text."""
    first, last, digits = hit[0], hit[-1], (hit[0].isdigit(), hit[-1].isdigit())
    if _inside_word(first, last, before, after) or _inside_number(hit, before, after):
        return CUTS
    if (re.match(_IN_WORD, first) and _BEFORE_BREAK.search(before)) or (digits[0] and _BEFORE_BREAK_NUMBER.search(before)):
        return DIVIDED
    if re.match(r"\d{3}(?!\d)", hit) and _BEFORE_BREAK_GROUP.search(before):
        return DIVIDED
    if (re.match(_IN_WORD, last) and _AFTER_BREAK.match(after)) or (digits[1] and _AFTER_BREAK_NUMBER.match(after)):
        return DIVIDED
    return None


def _inside_word(first: str, last: str, before: str, after: str) -> bool:
    if not _CJK.match(first) and re.match(rf"{_IN_WORD}|{_JOIN}", first) and _BEFORE.search(before):
        return True
    return not _CJK.match(last) and bool(re.match(rf"{_IN_WORD}|{_JOIN}", last)) and bool(_AFTER.match(after))


def _inside_number(hit: str, before: str, after: str) -> bool:
    group = re.match(r"\d+", hit)
    if group and (_BEFORE_NUMBER.search(before) or (len(group[0]) == 3 and _BEFORE_GROUP.search(before))):
        return True
    return hit[-1].isdigit() and bool(_AFTER_NUMBER.match(after))


def _near(text: str, start: int, end: int, lead: str = "", tail: str = "") -> tuple[str, str]:
    """What stands before and after a hit. ``lead`` and ``tail``: the text of the passages around ``text``."""
    before = f"{lead[-_NEAR:]}\n" if lead and start < _NEAR else ""
    after = f"\n{tail[:_NEAR]}" if tail and end + _NEAR > len(text) else ""
    return _seen(before + text[max(0, start - _NEAR):start]), _seen(text[end:end + _NEAR] + after)


def _divided(hit: str) -> bool:
    return bool(re.search(rf"(?:{_IN_WORD}|[{_HYPHEN}.,]){_NEW_LINE}{_IN_WORD}|{_IN_WORD}[{_HYPHEN}]\s+{_IN_WORD}", hit))


def _hits(quote: str, text: str, flags: int = 0) -> Iterator[tuple[int, int, bool]]:
    """Where the letters stand, and whether white space divides a number there that the quote writes as one."""
    pattern, at = _pattern(quote, flags), 0
    while (hit := pattern.search(text, at)) is not None:
        yield *hit.span(), any(hit.groups())
        at = hit.start() + 1


def whole(words: str, text: str) -> Iterator[tuple[int, int]]:
    """Every place where the words stand whole, in upper or lower case. For a search, where the reader judges what it means."""
    end = 0
    for start, stop, divided in _hits(words, text, re.IGNORECASE):
        if start >= end and not divided and not _cuts(text[start:stop], *_near(text, start, stop)):
            end = stop
            yield start, stop


def search(quote: str, text: str, lead: str = "", tail: str = "") -> Found | str | None:
    """The first place where the quote stands whole; else the reason why its letters do not count; else None."""
    reason = None
    for start, end, divided in _hits(quote, text):
        before, after = _near(text, start, end, lead, tail)
        if (cut := DIVIDED if divided else _cuts(text[start:end], before, after)) is not None:
            reason = reason or cut
        elif _NEGATION.search(before):
            reason = NEGATED
        else:
            left, right = text[max(0, start - AROUND):start], text[end:end + AROUND]
            around = f"{'…' if start > AROUND else ''}{left}[{text[start:end]}]{right}{'…' if end + AROUND < len(text) else ''}"
            joined = len(re.findall(r"\s+", text[start:end])) > len(_seen(quote).split()) - 1
            return Found(" ".join(_seen(around).split()), LINE_BREAK if joined and _divided(text[start:end]) else "")
    return reason
