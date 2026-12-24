# SPDX-License-Identifier: AGPL-3.0-only
"""Small synthetic files of each format, and hostile ones."""
from __future__ import annotations

import io
import zipfile

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"


def package(parts: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in parts.items():
            target.writestr(name, content)
    return buffer.getvalue()


def docx(body: str, **extra: str | bytes) -> bytes:
    return package({"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
                    **{key.replace("__", "/").replace("_dot_", "."): value for key, value in extra.items()}})


def paragraph(text: str, style: str = "") -> str:
    mark = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{mark}<w:r><w:t>{text}</w:t></w:r></w:p>"


def xlsx(cells: str, *, sheet: str = "Data", state: str = "visible", **extra: str | bytes) -> bytes:
    """``xl__styles_dot_xml``: the part xl/styles.xml with the styles of the cells."""
    more = {key.replace("__", "/").replace("_dot_", "."): value for key, value in extra.items()}
    styles = '<Relationship Id="rId2" Type="t" Target="styles.xml"/>' if "xl/styles.xml" in more else ""
    return package({**more,
        "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="{sheet}" sheetId="1" state="{state}" r:id="rId1"/>'
                           "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="t" '
                                      f'Target="worksheets/sheet1.xml"/>{styles}</Relationships>',
        "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>{cells}</sheetData></worksheet>"})


P = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
     'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"')


def shape(text: str, kind: str = "") -> str:
    holder = f'<p:ph type="{kind}"/>' if kind else ""
    return (f"<p:sp><p:nvSpPr><p:nvPr>{holder}</p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
            "</p:txBody></p:sp>")


def pptx(*slides: tuple[str, str], hidden: int = 0, **extra: str | bytes) -> bytes:
    """(shapes of the slide, shapes of its notes page or "") for each slide; ``hidden`` is the number of a hidden one."""
    def rels(*items: str) -> str:
        rows = "".join(f'<Relationship Id="rId{n}" Type="t" Target="{item}"/>' for n, item in enumerate(items, start=1))
        return f'<Relationships xmlns="{RELS}">{rows}</Relationships>'

    numbers = range(1, len(slides) + 1)
    parts: dict[str, str | bytes] = {
        "ppt/presentation.xml": f"<p:presentation {P} {R}><p:sldIdLst>"
                                + "".join(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>' for n in numbers)
                                + "</p:sldIdLst></p:presentation>",
        "ppt/_rels/presentation.xml.rels": rels(*(f"slides/slide{n}.xml" for n in numbers))}
    for n, (body, notes) in zip(numbers, slides, strict=True):
        mark = ' show="0"' if n == hidden else ""
        parts[f"ppt/slides/slide{n}.xml"] = f"<p:sld {P}{mark}><p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>"
        if notes:
            parts[f"ppt/slides/_rels/slide{n}.xml.rels"] = rels(f"../notesSlides/notesSlide{n}.xml")
            parts[f"ppt/notesSlides/notesSlide{n}.xml"] = f"<p:notes {P}><p:cSld><p:spTree>{notes}</p:spTree></p:cSld></p:notes>"
    return package({**parts, **{key.replace("__", "/").replace("_dot_", "."): value for key, value in extra.items()}})


def cell(at: str, value: str, formula: str = "") -> str:
    inner = f"<f>{formula}</f>" if formula else ""
    return f'<c r="{at}" t="str">{inner}<v>{value}</v></c>'
