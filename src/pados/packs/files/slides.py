# SPDX-License-Identifier: AGPL-3.0-only
"""Blocks to PowerPoint slides: a title slide, then one slide for each heading of level 1 or 2.

What does not fit goes on a next slide with the same heading; nothing is dropped or made smaller. The room is counted in
characters, a wide (Chinese) character as two, because no font is measured here.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest

from pados.packs.files.blocks import Block, Code, Grid, Heading, Item, Paragraph, Rule, Run, Runs, words
from pados.packs.files.package import Part, write
from pados.packs.files.slide_frame import LAYOUT_BODY, LAYOUT_TITLE, MASTER, NAMES, THEME
from pados.work_kinds.writing import xml_text

SLIDES_MAX, TABLE_COLUMNS_MAX = 200, 10
_LINES, _LINE_CHARS = 13, 88
_TABLE_LINES, _TABLE_CHARS = 14, 130
_LEFT, _TOP, _WIDTH = 609_600, 1_600_200, 10_972_800
_LINE_HEIGHT = 330_000


@dataclass(frozen=True)
class Slide:
    title: str
    blocks: tuple[Paragraph | Item | Code, ...] = ()
    grid: Grid | None = None


class TooWide(ValueError):
    """A table with more columns than a slide can show."""


def _wide(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(character) in "WF" else 1 for character in text)


def _lines(text: str, room: int) -> int:
    return sum(max(1, -(-_wide(line) // room)) for line in text.split("\n"))


def _pieces(runs: Runs, room: int = _LINES * _LINE_CHARS // 2) -> Iterator[Runs]:
    """Parts of a very long text, each at most ``room`` characters: one slide, unless a table says less."""
    current: list[Run] = []
    left = room
    for run in runs:
        text = run.text
        while len(text) > left:
            cut = max((text.rfind(sign, 0, left) + 1 for sign in " \n。，；.,"), default=0) or left
            yield (*current, _same(run, text[:cut]))
            text, current, left = text[cut:], [], room
        if text:
            current.append(_same(run, text))
            left -= len(text)
    if current:
        yield tuple(current)


def _same(run: Run, text: str) -> Run:
    return Run(text, run.bold, run.italic, run.code, run.strike)


def _parts(block: Block) -> Iterator[Paragraph | Item | Code]:
    if isinstance(block, Code):
        lines = [line[place:place + _LINE_CHARS // 2] for line in block.text.split("\n")
                 for place in range(0, max(1, len(line)), _LINE_CHARS // 2)]
        for start in range(0, len(lines), _LINES):
            yield Code("\n".join(lines[start:start + _LINES]))
    elif isinstance(block, Heading):
        yield Paragraph(tuple(Run(run.text, True, run.italic, run.code, run.strike) for run in block.runs))
    elif isinstance(block, Item):
        for number, runs in enumerate(_pieces(block.runs)):
            yield Item(runs, block.level, block.number, block.group) if not number else Paragraph(runs, block.level + 1)
    elif isinstance(block, Paragraph):
        for runs in _pieces(block.runs):
            yield Paragraph(runs, block.indent, block.quote)


def _size(block: Paragraph | Item | Code) -> int:
    return _lines(block.text if isinstance(block, Code) else words(block.runs), _LINE_CHARS)


def _row_parts(row: tuple[Runs, ...], room: int, lines: int) -> Iterator[tuple[Runs, ...]]:
    """The row, or several rows when it is taller than a slide: each cell goes on where it was cut."""
    if max((_lines(words(cell), room) for cell in row), default=1) <= lines:
        yield row
    else:
        yield from zip_longest(*(_pieces(cell, max(1, room // 2) * lines) for cell in row), fillvalue=())


def _table_slides(title: str, grid: Grid) -> Iterator[Slide]:
    columns = max(map(len, grid.rows))
    if columns > TABLE_COLUMNS_MAX:
        raise TooWide
    head, *body = grid.rows
    room = _TABLE_CHARS // columns
    rows: list[tuple[Runs, ...]] = []
    used = first = max((_lines(words(cell), room) for cell in head), default=1)
    if first > _TABLE_LINES // 2:
        raise TooWide
    for row in (part for row in body for part in _row_parts(row, room, _TABLE_LINES - first)):
        size = max((_lines(words(cell), room) for cell in row), default=1)
        if rows and used + size > _TABLE_LINES:
            yield Slide(title, grid=Grid((head, *rows)))
            rows, used = [], first
        rows.append(row)
        used += size
    yield Slide(title, grid=Grid((head, *rows)))


def slides_of(title: str, blocks: Sequence[Block]) -> list[Slide]:
    made = [Slide(title)]
    heading, used, headed = title, 0, False
    body: list[Paragraph | Item | Code] = []

    def flush() -> None:
        nonlocal body, used
        if body:
            made.append(Slide(heading, tuple(body)))
        body, used = [], 0

    for block in blocks:
        if isinstance(block, Heading) and block.level <= 2:
            flush()
            if headed:  # a heading with nothing below it still gets its slide
                made.append(Slide(heading))
            heading, headed = " ".join(words(block.runs).split()), True
        elif isinstance(block, Rule):
            flush()
        elif isinstance(block, Grid):
            flush()
            made.extend(_table_slides(heading, block))
            headed = False
        else:
            for part in _parts(block):
                if body and used + _size(part) > _LINES:
                    flush()
                body.append(part)
                used += _size(part)
            headed = False
    flush()
    return [*made, Slide(heading)] if headed else made


# --- XML --------------------------------------------------------------------------------------------------------------
def _run(run: Run, size: int) -> str:
    marks = f'{" b=\"1\"" if run.bold else ""}{" i=\"1\"" if run.italic else ""}{" strike=\"sngStrike\"" if run.strike else ""}'
    font = '<a:latin typeface="Consolas"/>' if run.code else ""
    properties = f'<a:rPr lang="zh-TW" altLang="en-US" sz="{size}"{marks} dirty="0">{font}</a:rPr>'
    return "<a:br/>".join(f"<a:r>{properties}<a:t>{xml_text(line)}</a:t></a:r>" if line else "" for line in run.text.split("\n"))


def _paragraph(block: Paragraph | Item) -> str:
    runs = block.runs
    level = block.level if isinstance(block, Item) else block.indent
    left = 342_900 * (level + 1) if isinstance(block, Item) else 342_900 * level + (342_900 if block.quote else 0)
    if isinstance(block, Item):
        mark = '<a:buChar char="•"/>' if block.number is None else f'<a:buAutoNum type="arabicPeriod" startAt="{max(1, block.number)}"/>'
        shape = f'<a:pPr marL="{left}" indent="-342900" lvl="{level}">{mark}</a:pPr>'
    else:
        shape = f'<a:pPr marL="{left}" indent="0"><a:buNone/></a:pPr>'
        runs = tuple(replace(run, italic=run.italic or block.quote) for run in runs)
    return f"<a:p>{shape}{''.join(_run(run, 1800) for run in runs)}</a:p>"


def _body(blocks: Sequence[Paragraph | Item | Code]) -> str:
    parts = []
    for block in blocks:
        if isinstance(block, Code):
            parts += [f'<a:p><a:pPr marL="0" indent="0"><a:buNone/></a:pPr>{_run(Run(line, code=True), 1400)}</a:p>'
                      for line in block.text.split("\n")]
        else:
            parts.append(_paragraph(block))
    return "".join(parts) or "<a:p/>"


def _shape(number: int, name: str, kind: str, paragraphs: str) -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="{name}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr>'
            f'<p:ph {kind}/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>{paragraphs}</p:txBody></p:sp>')


def _table(grid: Grid) -> str:
    columns = max(map(len, grid.rows))
    width = _WIDTH // columns
    line = "".join(f'<a:{side} w="9525"><a:solidFill><a:srgbClr val="AAAAAA"/></a:solidFill></a:{side}>'
                   for side in ("lnL", "lnR", "lnT", "lnB"))
    rows = ""
    for number, row in enumerate(grid.rows):
        fill = '<a:solidFill><a:srgbClr val="EDEDED"/></a:solidFill>' if not number else "<a:noFill/>"
        cells = "".join(
            f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>{"".join(_run(Run(run.text, run.bold or not number, run.italic, run.code), 1200) for run in cell)}'
            f'</a:p></a:txBody><a:tcPr>{line}{fill}</a:tcPr></a:tc>' for cell in (*row, *[()] * (columns - len(row))))
        rows += f'<a:tr h="{_LINE_HEIGHT}">{cells}</a:tr>'
    grid_columns = f'<a:gridCol w="{width}"/>' * columns
    return ('<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="3" name="Table"/><p:cNvGraphicFramePr><a:graphicFrameLocks '
            f'noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{_LEFT}" y="{_TOP}"/><a:ext '
            f'cx="{width * columns}" cy="{_LINE_HEIGHT * len(grid.rows)}"/></p:xfrm><a:graphic><a:graphicData '
            'uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/><a:tblGrid>'
            f"{grid_columns}</a:tblGrid>{rows}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>")


def _slide(slide: Slide, first: bool) -> str:
    title = f'<a:p><a:r><a:rPr lang="zh-TW" altLang="en-US" dirty="0"/><a:t>{xml_text(slide.title)}</a:t></a:r></a:p>'
    shapes = _shape(2, "Title", 'type="ctrTitle"' if first else 'type="title"', title)
    if slide.grid is not None:
        shapes += _table(slide.grid)
    elif not first:
        shapes += _shape(3, "Content", 'idx="1"', _body(slide.blocks))
    return (f'<p:sld {NAMES}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            f"<p:grpSpPr/>{shapes}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>")


def pptx(title: str, slides: Sequence[Slide]) -> bytes:
    kind = "presentationml."
    numbers = range(1, len(slides) + 1)
    listed = "".join(f'<p:sldId id="{255 + number}" r:id="rId{number + 1}"/>' for number in numbers)
    presentation = (f'<p:presentation {NAMES}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                    f'<p:sldIdLst>{listed}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" '
                    'cy="9144000"/></p:presentation>')
    parts = [Part("ppt/presentation.xml", f"{kind}presentation.main", presentation),
             Part("ppt/slideMasters/slideMaster1.xml", f"{kind}slideMaster", MASTER),
             Part("ppt/slideLayouts/slideLayout1.xml", f"{kind}slideLayout", LAYOUT_TITLE),
             Part("ppt/slideLayouts/slideLayout2.xml", f"{kind}slideLayout", LAYOUT_BODY),
             Part("ppt/theme/theme1.xml", "theme", THEME),
             *(Part(f"ppt/slides/slide{number}.xml", f"{kind}slide", _slide(slide, number == 1))
               for number, slide in zip(numbers, slides, strict=True))]
    master = [("slideMaster", "../slideMasters/slideMaster1.xml")]
    return write(title, "ppt/presentation.xml", parts, {
        "ppt/presentation.xml": [("slideMaster", "slideMasters/slideMaster1.xml"),
                                 *(("slide", f"slides/slide{number}.xml") for number in numbers), ("theme", "theme/theme1.xml")],
        "ppt/slideMasters/slideMaster1.xml": [("slideLayout", "../slideLayouts/slideLayout1.xml"),
                                              ("slideLayout", "../slideLayouts/slideLayout2.xml"),
                                              ("theme", "../theme/theme1.xml")],
        "ppt/slideLayouts/slideLayout1.xml": master, "ppt/slideLayouts/slideLayout2.xml": master,
        **{f"ppt/slides/slide{number}.xml": [("slideLayout", f"../slideLayouts/slideLayout{1 if number == 1 else 2}.xml")]
           for number in numbers}})


__all__ = ["SLIDES_MAX", "Slide", "TooWide", "pptx", "slides_of"]
