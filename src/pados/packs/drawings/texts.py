# SPDX-License-Identifier: AGPL-3.0-only
"""The words of a drawing: bytes to characters by the code page that the file states, and formatting codes to plain text.

The code page is never guessed. What it can not hold becomes U+FFFD and is counted, and when the bytes would be sound
Big5, GBK, Shift-JIS or UTF-8 text the reader says so, because only a person can tell which one was meant.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable

MAX_TEXT = 20_000  # characters of one text
_SAMPLES = 5_000
_PAGES = {"932": "cp932", "936": "gbk", "949": "cp949", "950": "cp950", "1361": "johab", "874": "cp874",
          **{str(page): f"cp{page}" for page in range(1250, 1259)}}
_NAMED = {"gb2312": "gbk", "gbk": "gbk", "big5": "cp950", "utf8": "utf-8", "utf-8": "utf-8", "ascii": "ascii"}
_WIDE = {"utf-8": "UTF-8", "cp950": "Big5", "gbk": "GBK", "cp932": "Shift-JIS"}
_M_PAGES = {"1": "cp932", "2": "cp950", "3": "cp949", "4": "johab", "5": "gbk"}
_UNICODE = re.compile(r"\\U\+([0-9A-Fa-f]{4})")
_MULTIBYTE = re.compile(r"\\M\+([1-5])([0-9A-Fa-f]{4})")
_PERCENT = re.compile(r"%%(%|[0-9]{3}|[A-Za-z])")
_SIGNS = {"c": "Ø", "d": "°", "p": "±", "%": "%", "o": "", "u": "", "k": "", "127": "°", "128": "±", "129": "Ø"}
# Signs that nobody sees and that change the order in which others are shown, so that 1200 can look like 0021.
_UNSEEN = re.compile("[\u00ad\u061c\u180e\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]")
MARKED = re.compile(r"\[U\+[0-9A-F]{4,5}\]")
_FRAME = re.compile(r"\{\\Fgdt;([A-Za-z])\}", re.IGNORECASE)
_GDT = dict(zip("abcdefghijklmnprstu", "∠⟂⏥⌓○∥⌭↗⌯⌖⌒ⓁⓂ⌀Ⓟ◎Ⓢ⌰⏤", strict=True))
# One part of an MTEXT: an escaped sign, a stacked fraction, a code that ends with ;, a one-letter code, or a brace.
_PART = re.compile(r"\\([\\{}])|\\S((?:\\[\s\S]|[^;\\])*)(?:;|$)|\\[ACcFfHhpQTWw][^;\\{}]*;|\\([PNX~])|\\[LlOoKk]|[{}]|\^([IJM ])")
_LINES = {"P": "\n", "N": "\n", "X": "\n", "~": " ", "I": " ", "J": "\n", "M": "", " ": "^"}


def page_of(stated: str) -> str | None:
    name = stated.strip().lower()
    number = re.fullmatch(r"(?:ansi|cp|dos|windows)?[_-]?([0-9]{3,5})", name)
    found = _PAGES.get(number[1]) if number else _NAMED.get(name)
    if found is None and number and number[1] in {"437", "850", "852", "855", "857", "860", "861", "863", "864", "865", "866", "869"}:
        return f"cp{number[1]}"
    return found


def _fits(raw: bytes, page: str) -> bool:
    try:
        raw.decode(page)
    except UnicodeDecodeError:
        return False
    return True


def _everyday(samples: Iterable[bytes], page: str) -> float:
    """The share of the characters that stand in the part of Big5 or GBK for everyday ones. Text that is read with the
    wrong one of the two is sound but full of rare characters. 0 when there are too few to say."""
    signs = [sign for raw in samples for char in raw.decode(page, "replace") if len(sign := char.encode(page, "ignore")) == 2]
    words = [sign for sign in signs if sign[0] >= (0xA4 if page == "cp950" else 0xAA) or (page == "gbk" and sign[0] < 0xA1)]
    common = [sign for sign in words if (sign[0] <= 0xC6 if page == "cp950" else 0xB0 <= sign[0] <= 0xD7 and sign[1] >= 0xA1)]
    return len(common) / len(words) if len(words) >= 4 else 0.0


class Decoder:
    """``unicode``: the version of the file writes UTF-8 (AutoCAD 2007 and later) whatever code page it names."""

    def __init__(self, stated: str, unicode: bool) -> None:
        self.stated, self.unicode = stated, unicode
        self.page = page_of(stated) if stated else None
        self.damaged = 0  # texts with a character that could not be read
        self.by_page = 0  # texts of a UTF-8 file that are not UTF-8, read with the stated code page
        self.cut = 0
        self._samples: set[bytes] = set()

    def __call__(self, raw: object) -> str:
        if not isinstance(raw, bytes):
            return "" if raw is None else str(raw)
        if raw.isascii():
            return raw.decode("ascii")
        if len(self._samples) < _SAMPLES:
            self._samples.add(raw)
        if self.unicode and _fits(raw, "utf-8"):
            return raw.decode("utf-8")
        if self.page is not None and _fits(raw, self.page):
            self.by_page += self.unicode
            return raw.decode(self.page)
        self.damaged += 1
        return raw.decode("utf-8" if self.unicode else self.page or "ascii", "replace")

    def doubtful(self) -> list[str]:
        """Names of the encodings that every text fits, when the stated one is damaged, can not show Chinese at all, or
        gives rare characters where another gives everyday ones."""
        wide = self.unicode or self.page in _WIDE.keys() - {"utf-8"} or self.page in {"cp949", "johab"}
        high = sum(1 for raw in self._samples for byte in raw if byte > 127)
        if high < 4:
            return []
        found = [name for page, name in _WIDE.items() if page != self.page and all(_fits(raw, page) for raw in self._samples)]
        if self.damaged or not wide:
            return [name for name in found if not (self.unicode and name == "UTF-8")]
        other = {"cp950": "gbk", "gbk": "cp950"}.get(self.page or "", "") if not self.unicode else ""
        swapped = bool(other) and _everyday(self._samples, self.page or "") < 0.5 and _everyday(self._samples, other) > 0.9
        return [name for name in found if not self.unicode and (name == "UTF-8" and high >= 6 or swapped and name == _WIDE[other])]


def visible(value: str) -> str:
    """``[U+202E]`` in place of a sign that nobody sees."""
    return _UNSEEN.sub(lambda match: f"[U+{ord(match[0]):04X}]", value)


def clean(value: str) -> str:
    """No control character but the line break: PostgreSQL, a report and a terminal all have to hold it."""
    return visible("".join(ch if ch == "\n" or unicodedata.category(ch) not in {"Cc", "Cs"} else " " for ch in value)).strip("\n ")


def cut(value: str, limit: int = MAX_TEXT) -> str:
    """The beginning, and a mark of the whole: two long texts that differ later on stay two different texts."""
    return value if len(value) <= limit else f"{value[:limit - 9]}…{hashlib.sha256(value.encode('utf-8', 'replace')).hexdigest()[:8]}"


def name(value: str) -> str:
    return cut(clean(value).replace("\n", " "), 255)


def _escapes(value: str) -> str:
    def multibyte(match: re.Match[str]) -> str:
        return bytes.fromhex(match[2]).decode(_M_PAGES[match[1]], "replace")

    return _MULTIBYTE.sub(multibyte, _UNICODE.sub(lambda match: chr(int(match[1], 16)), value))


def _percent(value: str) -> str:
    """A code that has no meaning stays as it is written."""
    def sign(match: re.Match[str]) -> str:
        code = match[1].lower()
        plain = code.isdigit() and (32 <= int(code) < 127 or 160 <= int(code) < 256)
        return _SIGNS.get(code, chr(int(code)) if plain else match[0])

    return _PERCENT.sub(sign, value)


def line(value: str) -> str:
    """TEXT and ATTRIB: ``%%c`` is a diameter sign, ``%%u`` an underline that plain text does not show."""
    return clean(_percent(_escapes(value)))


def _stack(written: str) -> str:
    """``1/2`` for a fraction, ``+0.1/-0.2`` for a tolerance, ``^2`` for a raised and ``_2`` for a lowered text."""
    sides = re.fullmatch(r"((?:\\[\s\S]|[^\\^])*)\^([\s\S]*)", written) or re.fullmatch(r"((?:\\[\s\S]|[^\\/#])*)[/#]([\s\S]*)", written)
    upper, lower = (re.sub(r"\\([\s\S])", r"\1", side).strip() for side in (sides.groups() if sides else (written, "")))
    if upper and lower:
        return f"{upper} / {lower}" if "/" in upper + lower else f"{upper}/{lower}"
    if not sides or not upper + lower or (upper + lower)[0] in "+-±":
        return upper + lower
    return f"^{upper}" if upper else f"_{lower}"


def _joins(before: str, stack: str) -> bool:
    """Would the two be read as one word or number? ``3`` and the stack ``1/2`` are not ``31/2``."""
    last = before[-1]
    return stack[0] not in "^_" and last != "Ø" and (last.isalnum() or last in ".,)>%°±")


def paragraph(value: str) -> str:
    """MTEXT and the text of a dimension. A stack stands apart from what is before and after it, whatever formatting
    codes are in between."""
    raw, found, at, stacked = _escapes(value), list[str](), 0, False

    def add(piece: str, stack: bool = False) -> None:
        nonlocal stacked
        if not piece:
            return
        if stack and found and _joins(found[-1], piece) or stacked and not stack and (piece[0].isalnum() or piece[0] in ".,%\\"):
            found.append(" ")
        found.append(piece)
        stacked = stack

    for match in _PART.finditer(raw):
        add(raw[at:match.start()])
        at = match.end()
        if match[2] is not None:
            add(_stack(match[2]), True)
        else:
            add(match[1] or _LINES.get(match[3] or match[4] or "", ""))
    add(raw[at:])
    return clean(_percent("".join(found)))


def frame(value: str) -> str:
    """The text of a geometric tolerance: the letters of the GDT font are symbols, ``%%v`` separates the boxes."""
    shown = _FRAME.sub(lambda match: _GDT.get(match[1].lower(), match[1]), value)
    return paragraph(re.sub(r"%%[vV]", " | ", shown)).strip(" |")
