# SPDX-License-Identifier: AGPL-3.0-only
"""Blocks to a Word document: real headings, lists, tables and code, on A4."""
from __future__ import annotations

from collections.abc import Sequence

from pados.packs.files.blocks import LEVELS_MAX, Block, Code, Grid, Heading, Item, Rule, Run
from pados.packs.files.package import OFFICE, Part, write
from pados.work_kinds.writing import xml_text

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_SIZES = (32, 28, 26, 24, 22, 22)  # half points, headings 1 to 6
_TEXT_WIDTH = 9026  # twentieths of a point between the margins of A4
_INDENT = 425


def _run(run: Run) -> str:
    style = "".join(tag for on, tag in ((run.code, '<w:rStyle w:val="CodeText"/>'), (run.bold, "<w:b/>"),
                                        (run.italic, "<w:i/>"), (run.strike, "<w:strike/>")) if on)
    parts = []
    for number, line in enumerate(run.text.split("\n")):
        parts += ["<w:br/>"] if number else []
        for place, piece in enumerate(line.split("\t")):
            parts += ["<w:tab/>"] if place else []
            parts += [f'<w:t xml:space="preserve">{xml_text(piece)}</w:t>'] if piece else []
    return f"<w:r>{f'<w:rPr>{style}</w:rPr>' if style else ''}{''.join(parts)}</w:r>"


def _paragraph(runs: Sequence[Run], properties: str = "") -> str:
    return f"<w:p>{f'<w:pPr>{properties}</w:pPr>' if properties else ''}{''.join(map(_run, runs))}</w:p>"


def _grid(grid: Grid) -> str:
    columns = max(map(len, grid.rows))
    width = _TEXT_WIDTH // columns
    rows = []
    for number, row in enumerate(grid.rows):
        cells = "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>'
            f'{"<w:shd w:val=\"clear\" w:color=\"auto\" w:fill=\"EDEDED\"/>" if not number else ""}</w:tcPr>'
            + _paragraph([Run(run.text, True, run.italic, run.code, run.strike) for run in cell] if not number else cell,
                         '<w:pStyle w:val="TableText"/>') + "</w:tc>"
            for cell in (*row, *[()] * (columns - len(row))))
        rows.append(f"<w:tr>{'<w:trPr><w:tblHeader/></w:trPr>' if not number else ''}{cells}</w:tr>")
    # Word joins two tables that touch, so a paragraph always follows.
    return (f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="{width * columns}" w:type="dxa"/></w:tblPr><w:tblGrid>'
            f'{f"<w:gridCol w:w=\"{width}\"/>" * columns}</w:tblGrid>{"".join(rows)}</w:tbl><w:p/>')


def _block(block: Block, lists: dict[int, int]) -> str:
    if isinstance(block, Heading):
        return _paragraph(block.runs, f'<w:pStyle w:val="Heading{block.level}"/>')
    if isinstance(block, Item):
        number = 1 if block.number is None else lists.setdefault(block.group, len(lists) + 2)
        return _paragraph(block.runs, f'<w:pStyle w:val="ListParagraph"/><w:numPr><w:ilvl w:val="{block.level}"/>'
                                      f'<w:numId w:val="{number}"/></w:numPr>')
    if isinstance(block, Code):
        return _paragraph((Run(block.text),), '<w:pStyle w:val="Code"/>')
    if isinstance(block, Grid):
        return _grid(block)
    if isinstance(block, Rule):
        return '<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="AAAAAA"/></w:pBdr></w:pPr></w:p>'
    indent = f'<w:ind w:left="{_INDENT * block.indent}"/>' if block.indent else ""
    return _paragraph(block.runs, ('<w:pStyle w:val="Quote"/>' if block.quote else "") + indent)


def _numbering(blocks: Sequence[Block], lists: dict[int, int]) -> str:
    def levels(ordered: bool) -> str:
        return "".join(
            f'<w:lvl w:ilvl="{level}"><w:start w:val="1"/><w:numFmt w:val="{"decimal" if ordered else "bullet"}"/>'
            f'<w:lvlText w:val="{f"%{level + 1}." if ordered else "•"}"/><w:lvlJc w:val="left"/><w:pPr>'
            f'<w:ind w:left="{_INDENT * (level + 1)}" w:hanging="{_INDENT}"/></w:pPr></w:lvl>' for level in range(LEVELS_MAX))

    first: dict[int, Item] = {}
    for block in blocks:
        if isinstance(block, Item) and block.number is not None:
            first.setdefault(block.group, block)
    numbers = "".join(
        f'<w:num w:numId="{lists[group]}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="{item.level}">'
        f'<w:startOverride w:val="{item.number}"/></w:lvlOverride></w:num>' for group, item in first.items())
    return (f'<w:numbering {_W}><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>'
            f'{levels(False)}</w:abstractNum><w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>'
            f'{levels(True)}</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>{numbers}</w:numbering>')


def _style(name: str, label: str, paragraph: str = "", run: str = "", *, kind: str = "paragraph", based: str = "Normal") -> str:
    return (f'<w:style w:type="{kind}" w:styleId="{name}"><w:name w:val="{label}"/>'
            f'{f"<w:basedOn w:val=\"{based}\"/>" if based else ""}<w:qFormat/>'
            f'{f"<w:pPr>{paragraph}</w:pPr>" if paragraph else ""}{f"<w:rPr>{run}</w:rPr>" if run else ""}</w:style>')


def _styles() -> str:
    mono = '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:eastAsia="Microsoft JhengHei" w:cs="Consolas"/>'
    headings = "".join(_style(
        f"Heading{level}", f"heading {level}", f'<w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="{level - 1}"/>',
        f'<w:b/><w:sz w:val="{size}"/>') for level, size in enumerate(_SIZES, start=1))
    border = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="AAAAAA"/>'
                     for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return (f'<w:styles {_W}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" '
            'w:eastAsia="Microsoft JhengHei" w:cs="Calibri"/><w:sz w:val="22"/><w:lang w:val="en-US" w:eastAsia="zh-TW"/>'
            '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr>'
            '</w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name '
            'w:val="Normal"/><w:qFormat/></w:style><w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name '
            'w:val="Normal Table"/><w:tblPr><w:tblCellMar><w:left w:w="108" w:type="dxa"/><w:right w:w="108" w:type="dxa"/>'
            f'</w:tblCellMar></w:tblPr></w:style>{headings}'
            + _style("Title", "Title", '<w:spacing w:after="240"/>', '<w:b/><w:sz w:val="40"/>')
            + _style("ListParagraph", "List Paragraph", '<w:spacing w:after="60"/>')
            + _style("Quote", "Quote", f'<w:ind w:left="{_INDENT}"/>', '<w:i/><w:color w:val="555555"/>')
            + _style("TableText", "Table Text", '<w:spacing w:before="40" w:after="40" w:line="240" w:lineRule="auto"/>')
            + _style("Code", "Code", '<w:shd w:val="clear" w:color="auto" w:fill="F3F3F3"/><w:spacing w:line="240" '
                     'w:lineRule="auto"/>', f'{mono}<w:sz w:val="19"/>')
            + _style("CodeText", "Code Text", "", mono, kind="character", based="")
            + f'<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:basedOn w:val="TableNormal"/>'
              f'<w:tblPr><w:tblBorders>{border}</w:tblBorders></w:tblPr></w:style></w:styles>')


def docx(title: str, blocks: Sequence[Block]) -> bytes:
    lists: dict[int, int] = {}
    body = _paragraph((Run(title),), '<w:pStyle w:val="Title"/>') + "".join(_block(block, lists) for block in blocks)
    document = (f'<w:document {_W} xmlns:r="{OFFICE}/relationships"><w:body>{body}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" '
                'w:gutter="0"/></w:sectPr></w:body></w:document>')
    kind = "wordprocessingml."
    return write(title, "word/document.xml", [
        Part("word/document.xml", f"{kind}document.main", document), Part("word/styles.xml", f"{kind}styles", _styles()),
        Part("word/numbering.xml", f"{kind}numbering", _numbering(blocks, lists))],
        {"word/document.xml": [("styles", "styles.xml"), ("numbering", "numbering.xml")]})
