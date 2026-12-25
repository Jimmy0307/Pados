# SPDX-License-Identifier: AGPL-3.0-only
"""A PDF whose page names a font and does not bring it."""
from __future__ import annotations


def one_page(font: bytes, text: bytes) -> bytes:
    """One page that names a font and does not bring it, as many programs write them."""
    body = b"BT /F 40 Tf 20 60 Td " + text + b" Tj ET"
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 140]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(body), body), font,
             b"<</Type/Font/Subtype/CIDFontType0/BaseFont/MSung-Light/CIDSystemInfo<</Registry(Adobe)/Ordering(CNS1)/Supplement 0>>"
             b"/FontDescriptor 7 0 R/DW 1000>>",
             b"<</Type/FontDescriptor/FontName/MSung-Light/Flags 6/FontBBox[0 -200 1000 900]/ItalicAngle 0/Ascent 880/Descent -120"
             b"/CapHeight 700/StemV 80>>"]
    out, places = b"%PDF-1.4\n", []
    for index, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (index, part)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"xref\n0 8\n0000000000 65535 f \n" + table + b"trailer<</Size 8/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % len(out)
