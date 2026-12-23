# SPDX-License-Identifier: AGPL-3.0-only
"""Markdown as a flat list of blocks for the Word and slide writers. CommonMark with tables (``markdown-it-py``).

HTML in the text is not interpreted: it stays visible as text. A link is written out as words and address, so a file
never holds a live link. A picture is counted in ``pictures`` and named in the text, never fetched.
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace

from markdown_it import MarkdownIt
from markdown_it.token import Token

LEVELS_MAX = 5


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


def words(runs: Sequence[Run]) -> str:
    return "".join(run.text for run in runs)


def _inline(token: Token, state: _State) -> Runs:
    style = Run("")
    runs: list[Run] = []
    links: list[tuple[str, int]] = []
    for item in token.children or ():
        name, _, side = item.type.rpartition("_")
        if name == "strong":
            style = replace(style, bold=side == "open")
        elif name == "em":
            style = replace(style, italic=side == "open")
        elif name == "s":
            style = replace(style, strike=side == "open")
        elif item.type == "link_open":
            links.append((str(item.attrGet("href") or ""), len(runs)))
        elif item.type == "link_close":
            address, first = links.pop()
            if address and address.removeprefix("mailto:") != words(runs[first:]):
                runs.append(replace(style, text=f" ({address})"))
        elif item.type == "image":
            state.pictures += 1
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
    return Item(runs, level, number, current.group)


def _open(token: Token, state: _State) -> None:
    if token.type in {"bullet_list_open", "ordered_list_open"}:
        state.groups += 1
        start = token.attrGet("start")
        state.lists.append(_List(state.groups, None if token.type.startswith("bullet") else int(1 if start is None else start)))
    elif token.type in {"bullet_list_close", "ordered_list_close"}:
        state.lists.pop()
    elif token.type == "list_item_open":
        state.fresh = True
    elif token.type in {"blockquote_open", "blockquote_close"}:
        state.quotes += token.nesting


def _grid(tokens: Iterator[Token], state: _State) -> Grid:
    rows: list[list[Runs]] = []
    for token in tokens:
        if token.type == "table_close":
            break
        if token.type == "tr_open":
            rows.append([])
        elif token.type == "inline":
            rows[-1].append(_inline(token, state))
    return Grid(tuple(tuple(row) for row in rows))


def parse(source: str) -> Parsed:
    state = _State()
    blocks: list[Block] = []
    tokens = iter(MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"]).parse(source))
    heading = 0
    for token in tokens:
        if token.type == "table_open":
            blocks.append(_grid(tokens, state))
        elif token.type == "heading_open":
            heading = int(token.tag[1])
        elif token.type == "inline":
            runs = _inline(token, state)
            blocks.append(Heading(heading, runs) if heading else _text(state, runs))
            heading = 0
        elif token.type in {"fence", "code_block"}:
            blocks.append(Code(token.content.rstrip("\n")))
        elif token.type == "hr":
            blocks.append(Rule())
        else:
            _open(token, state)
    return Parsed(tuple(blocks), state.pictures)


def plain_text(source: str) -> Parsed:
    """A text without markup: one paragraph for each line that is not empty."""
    return Parsed(tuple(Paragraph((Run(line),)) for line in source.split("\n") if line.strip()), 0)
