# SPDX-License-Identifier: AGPL-3.0-only
"""The container of a new Office file (ISO/IEC 29500): parts, content types and relationships, written from nothing.

The same parts give the same bytes: no clock, no computer name, fixed order. Parts are stored without compression, so
the check for keys that every output file passes can read their text. No writer here makes a macro, an external
relationship or an embedded object; ``write`` refuses them all the same.
"""
from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pados.packs.files.errors import ReadError
from pados.work_kinds.writing import xml_text

HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_TYPES = "application/vnd.openxmlformats-officedocument."
_DATE = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class Part:
    name: str
    content_type: str  # after ``application/vnd.openxmlformats-officedocument.``
    xml: str


def relationships(items: Sequence[tuple[str, str]]) -> str:
    """``rId1`` ... for (type, target) in order."""
    rows = "".join(f'<Relationship Id="rId{number}" Type="{OFFICE}/relationships/{kind}" Target="{target}"/>'
                   for number, (kind, target) in enumerate(items, start=1))
    return f'{HEAD}<Relationships xmlns="{_PACKAGE}/relationships">{rows}</Relationships>'


def _core(title: str) -> str:
    return (f'{HEAD}<cp:coreProperties xmlns:cp="{_PACKAGE}/metadata/core-properties" '
            f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{xml_text(title)}</dc:title>'
            "<dc:creator>PADOS</dc:creator></cp:coreProperties>")


def write(title: str, main: str, parts: Sequence[Part], links: Mapping[str, Sequence[tuple[str, str]]]) -> bytes:
    """``main`` is the name of the main part; ``links`` holds the relationships of a part, by its name."""
    if any("External" in target or "://" in target for items in links.values() for _, target in items):
        raise ReadError("OFFICE_FORMAT_UNSUPPORTED")
    types = "".join(f'<Override PartName="/{part.name}" ContentType="{_TYPES}{part.content_type}+xml"/>' for part in parts)
    root = (f'{HEAD}<Relationships xmlns="{_PACKAGE}/relationships"><Relationship Id="rId1" '
            f'Type="{OFFICE}/relationships/officeDocument" Target="{main}"/><Relationship Id="rId2" '
            f'Type="{_PACKAGE}/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
    files = [("[Content_Types].xml", f'{HEAD}<Types xmlns="{_PACKAGE}/content-types"><Default Extension="rels" '
              'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
              f'ContentType="application/xml"/>{types}<Override PartName="/docProps/core.xml" '
              'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'),
             ("_rels/.rels", root), ("docProps/core.xml", _core(title)), *((part.name, HEAD + part.xml) for part in parts)]
    for name, items in links.items():
        folder, _, base = name.rpartition("/")
        files.append((f"{folder}/_rels/{base}.rels", relationships(items)))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as target:
        for name, text in files:
            info = zipfile.ZipInfo(name, _DATE)
            info.create_system, info.external_attr = 0, 0
            target.writestr(info, text.encode("utf-8"))
    return out.getvalue()
