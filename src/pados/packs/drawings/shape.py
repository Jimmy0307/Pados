# SPDX-License-Identifier: AGPL-3.0-only
"""What the stored record of a drawing looks like, value for value.

A kind of work reads the record from the store, not from the reader. A record that is damaged, or that another version of
the reader wrote, is refused as a whole before anything is written from it.
"""
from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from typing import Any

from pados.packs.drawings.words import WORDS

Check = Callable[[Any], bool]


def text(value: Any) -> bool:
    return isinstance(value, str)


def flag(value: Any) -> bool:
    return isinstance(value, bool)


def number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and -sys.float_info.max <= value <= sys.float_info.max


def whole(value: Any) -> bool:
    return isinstance(value, int) and number(value)


def count(value: Any) -> bool:
    return whole(value) and value >= 0


def place(value: Any) -> bool:
    return text(value) and (value in {"MODEL", "PAPER"} or value.startswith("BLOCK "))


def one_of(*values: str) -> Check:
    return lambda value: text(value) and value in values


def maybe(check: Check) -> Check:
    return lambda value: value is None or check(value)


def rows(check: Check) -> Check:
    return lambda value: isinstance(value, list) and all(map(check, value))


def row(*checks: Check) -> Check:
    return lambda value: isinstance(value, list) and len(value) == len(checks) and all(check(item) for check, item in zip(checks, value, strict=True))


def record(**checks: Check) -> Check:
    return lambda value: isinstance(value, dict) and value.keys() == checks.keys() and all(check(value[key]) for key, check in checks.items())


_SAID = WORDS["en"]
_NAMES = ("CODE_PAGE_DOUBTFUL", "COORDINATES_NOT_USABLE_AT", "BLOCKS_ENDLESS", "BLOCKS_MISSING", "STYLES_MISSING", "SECTIONS_NOT_READ")
_SET = ("END_MISSING", "CODE_PAGE_UNKNOWN", "ATTRIBUTES_ALL_SHOWN", "ATTRIBUTES_NOT_SHOWN")
_NOTICES: Mapping[str, Check] = {**dict.fromkeys((*_SAID["notice"], "SECTIONS_NOT_READ"), count), **dict.fromkeys(_NAMES, rows(text)), **dict.fromkeys(_SET, flag)}
_REASON, _WHERE = one_of("", "TOO_MUCH", "NOTHING_TO_DRAW"), {"model": count, "paper": count, "blocks": count}
_QUANTITIES = {name: maybe(count) for name in ("model", "paper", "model_hidden", "paper_hidden")}
_ON_LAYERS, _BOX = rows(row(text, count)), maybe(row(number, number, number, number))


def _attribute(value: Any) -> bool:
    return row(text, text)(value) or row(text, text, one_of("OWN", "CONSTANT"))(value)


def _notices(value: Any) -> bool:
    return isinstance(value, dict) and all(key in _NOTICES and _NOTICES[key](item) for key, item in value.items())


_PARTS = rows(record(block=text, place=place, attributes=rows(_attribute), hidden_attributes=rows(text), count=count, handles=rows(text), references=count,
                     layers=_ON_LAYERS, **_QUANTITIES))
_FACTS = record(
    schema=text, format=record(version=text, release=text, binary=flag, code_page=text, encoding=text), units=record(code=maybe(whole), system=maybe(whole)),
    extents=record(stated=_BOX, calculated=_BOX, reason=_REASON),
    layers=rows(record(name=text, **dict.fromkeys(("defined", "shown", "frozen", "locked", "frozen_new", "plotted"), flag), **_WHERE)),
    entities=rows(record(type=text, **_WHERE)),
    blocks=rows(record(name=text, defined=flag, external=flag, path=text, endless=flag, variants=count, placed=count, leaders=count, **_QUANTITIES)),
    parts=_PARTS, leader_blocks=_PARTS,
    dimensions=rows(row(text, text, place, one_of(*_SAID["kinds"]), maybe(number), one_of("STORED", "CALCULATED", "MISSING"), text, text, maybe(number),
                        rows(row(one_of(*_SAID["settings"]), text)), text)),
    hidden=rows(record(type=text, block=text, count=count, layers=_ON_LAYERS, handles=rows(text), places=rows(place))),
    not_read=rows(record(type=text, why=one_of(*_SAID["why"]), count=count, layers=rows(text))), notices=_notices,
    preview=maybe(record(place=one_of("MODEL", "PAPER"), whole=flag, too_deep=flag, size=row(whole, whole), lines=rows(rows(whole)),
                         words=rows(row(whole, whole, whole, number, one_of("start", "middle", "end"), text)))),
    preview_reason=_REASON)
_TEXTS = rows(row(text, text, text, place, text, text, one_of("", "HIDDEN")))


def is_record(sources: list[Any]) -> bool:
    """The sources of all passages of a drawing: each has its texts, and the first one has the facts too."""
    return bool(sources) and record(drawing=_FACTS, texts=_TEXTS)(sources[0]) and all(record(texts=_TEXTS)(source) for source in sources[1:])
