# SPDX-License-Identifier: AGPL-3.0-only
"""Markdown as a flat list of blocks for the Word and slide writers. CommonMark with tables (``markdown-it-py``).

HTML in the text is not interpreted: it stays visible as text. A link is written out as words and address, so a file
never holds a live link. A picture is counted in ``pictures`` and named in the text, never fetched.

The parser leaves some things out without a word: cells beyond the header of a table, lists deeper than its limit and link
addresses that no text uses. The first two are refused with their line, the last are written at the end.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token

from pados.work_kinds.contract import ToolRefused

LEVELS_MAX = 5
NESTING_MAX = 100  # of the parser; one level of a list counts twice
_NUMBER_MAX = 32_767  # the highest number a list can start with in Word and PowerPoint
_CELL_END = re.compile(r"(?<!\\)\|")
_QUOTE_MARKS = re.compile(r"^(?:[ \t]*>)*[ \t]*")


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    strike: bool = False


Runs = tuple[Run, ...]


@dataclass(frozen=True)
class Heading:
    level: int
    runs: Runs


@dataclass(frozen=True)
class Paragraph:
    runs: Runs
    indent: int = 0  # inside a list
    quote: bool = False


@dataclass(frozen=True)
class Item:
    runs: Runs
    level: int  # from 0
    number: int | None  # None for a bullet
    group: int  # items of one list have the same group


@dataclass(frozen=True)
class Code:
    text: str


@dataclass(frozen=True)
class Grid:
    rows: tuple[tuple[Runs, ...], ...]  # the first row is the header


@dataclass(frozen=True)
class Rule:
    pass


Block = Heading | Paragraph | Item | Code | Grid | Rule


@dataclass(frozen=True)
class Parsed:
    blocks: tuple[Block, ...]
    pictures: int


@dataclass
class _List:
    group: int
    next_number: int | None


@dataclass
class _State:
    lists: list[_List] = field(default_factory=list)
    groups: int = 0
    quotes: int = 0
    fresh: bool = False  # the next paragraph is the first of a list item
    pictures: int = 0
    addresses: set[str] = field(default_factory=set)


def words(runs: Sequence[Run]) -> str:
    return "".join(run.text for run in runs)


def _inline(part: Token, state: _State) -> Runs:
    style = Run("")
    runs: list[Run] = []
    links: list[tuple[str, str, int]] = []
    for item in part.children or ():
        name, _, side = item.type.rpartition("_")
        if name == "strong":
            style = replace(style, bold=side == "open")
        elif name == "em":
            style = replace(style, italic=side == "open")
        elif name == "s":
            style = replace(style, strike=side == "open")
        elif item.type == "link_open":
            address, title = str(item.attrGet("href") or ""), str(item.attrGet("title") or "")
            state.addresses.add(address)
            links.append((address, f', "{title}"' if title else "", len(runs)))
        elif item.type == "link_close":
            address, title, first = links.pop()
            if address and (title or address.removeprefix("mailto:") != words(runs[first:])):
                runs.append(replace(style, text=f" ({address}{title})"))
        elif item.type == "image":
            state.pictures += 1
            state.addresses.add(str(item.attrGet("src") or ""))
            runs.append(replace(style, text=f"[{item.content or 'image'}]"))
        elif item.type == "code_inline":
            runs.append(replace(style, text=item.content, code=True))
        else:
            runs.append(replace(style, text={"softbreak": " ", "hardbreak": "\n"}.get(item.type, item.content)))
    return tuple(run for run in runs if run.text)


def _text(state: _State, runs: Runs) -> Block:
    if not state.lists:
        return Paragraph(runs, quote=state.quotes > 0)
    level, current = min(len(state.lists), LEVELS_MAX) - 1, state.lists[-1]
    if not state.fresh:
        return Paragraph(runs, indent=level + 1)
    state.fresh = False
    number = current.next_number
    if number is not None:
        current.next_number = number + 1
        if number > _NUMBER_MAX:  # as text, because the programs would change it
            return Paragraph((Run(f"{number}. "), *runs), indent=level + 1)
    return Item(runs, level, number, current.group)


def _open(part: Token, state: _State) -> None:
    if part.type in {"bullet_list_open", "ordered_list_open"}:
        state.groups += 1
        start = part.attrGet("start")
        state.lists.append(_List(state.groups, None if part.type.startswith("bullet") else int(1 if start is None else start)))
    elif part.type in {"bullet_list_close", "ordered_list_close"}:
        state.lists.pop()
    elif part.type == "list_item_open":
        state.fresh = True
    elif part.type in {"blockquote_open", "blockquote_close"}:
        state.quotes += part.nesting


def _cells(line: str) -> int:
    """How many cells a line of a table has, without empty ones at its end."""
    cells = _CELL_END.split(_QUOTE_MARKS.sub("", line).strip())
    cells = cells[1:] if not cells[0] else cells
    while cells and not cells[-1].strip():
        cells.pop()
    return len(cells)


def _grid(stream: Iterator[Token], state: _State, lines: Sequence[str]) -> Grid:
    rows: list[list[Runs]] = []
    for part in stream:
        if part.type == "table_close":
            break
        if part.type == "tr_open":
            line = part.map[0] if part.map else 0
            if len(rows) and _cells(lines[line]) > len(rows[0]):
                raise ToolRefused("MARKDOWN_ROW_TOO_LONG", str(line + 1))
            rows.append([])
        elif part.type == "inline":
            rows[-1].append(_inline(part, state))
    return Grid(tuple(tuple(row) for row in rows))


def _tokens(source: str, found: dict[str, Any]) -> list[Token]:
    parser = MarkdownIt("commonmark", {"html": False, "maxNesting": NESTING_MAX}).enable(["table", "strikethrough"])
    tokens = parser.parse(source, found)
    if deep := next((item for item in tokens if item.nesting == 1 and item.level >= NESTING_MAX - 1), None):
        raise ToolRefused("MARKDOWN_TOO_DEEP", str(deep.map[0] + 1 if deep.map else ""))
    return tokens


def _not_used(found: Mapping[str, Any], state: _State, lines: Sequence[str]) -> list[Block]:
    """The lines of link addresses that no text refers to."""
    kept = [item for item in found.get("references", {}).values() if item["href"] not in state.addresses]
    places = sorted(item["map"] for item in [*kept, *found.get("duplicate_refs", [])])
    return [Paragraph((Run(" ".join(" ".join(lines[start:end]).split())),)) for start, end in places]


def parse(source: str) -> Parsed:
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    state, lines, found = _State(), source.split("\n"), dict[str, Any]()
    blocks: list[Block] = []
    stream = iter(_tokens(source, found))
    heading = 0
    for part in stream:
        if part.type == "table_open":
            blocks.append(_grid(stream, state, lines))
        elif part.type == "heading_open":
            heading = int(part.tag[1])
        elif part.type == "inline":
            runs = _inline(part, state)
            blocks.append(Heading(heading, runs) if heading else _text(state, runs))
            heading = 0
        elif part.type in {"fence", "code_block"}:
            blocks.append(Code(part.content.rstrip("\n")))
        elif part.type == "hr":
            blocks.append(Rule())
        else:
            _open(part, state)
    return Parsed((*blocks, *_not_used(found, state, lines)), state.pictures)


def plain_text(source: str) -> Parsed:
    """A text without markup: one paragraph for each line that is not empty."""
    return Parsed(tuple(Paragraph((Run(line),)) for line in source.split("\n") if line.strip()), 0)
