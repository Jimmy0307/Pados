# SPDX-License-Identifier: AGPL-3.0-only
"""The fixed parts every PowerPoint file needs: one theme, one master and two layouts, plain black on white."""
from __future__ import annotations

NAMES = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
         'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')


def _place(number: int, name: str, kind: str, box: tuple[int, int, int, int], body: str, prompt: str) -> str:
    x, y, wide, tall = box
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="{name}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr>'
            f'<p:ph {kind}/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{wide}" cy="{tall}"/>'
            f'</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody>{body}<a:lstStyle/><a:p><a:r>'
            f'<a:rPr lang="en-US"/><a:t>{prompt}</a:t></a:r></a:p></p:txBody></p:sp>')


def _tree(shapes: str) -> str:
    return ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            f"{shapes}</p:spTree>")


_TITLE_BOX, _BODY_BOX = (609_600, 365_125, 10_972_800, 1_000_000), (609_600, 1_600_200, 10_972_800, 4_700_000)
_TITLE = _place(2, "Title", 'type="title"', _TITLE_BOX, '<a:bodyPr anchor="ctr"><a:normAutofit/></a:bodyPr>', "Title")
_BODY = _place(3, "Text", 'type="body" idx="1"', _BODY_BOX, "<a:bodyPr><a:normAutofit/></a:bodyPr>", "Text")
_CONTENT = _place(3, "Content", 'idx="1"', _BODY_BOX, "<a:bodyPr><a:normAutofit/></a:bodyPr>", "Text")
_CENTRE = _place(2, "Title", 'type="ctrTitle"', (1_219_200, 2_130_425, 9_753_600, 2_200_000),
                 '<a:bodyPr anchor="ctr"><a:normAutofit/></a:bodyPr>', "Title")
_INK = '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/>'
_LEVELS = "".join(f'<a:lvl{level}pPr marL="{342_900 * level}" indent="-342900" algn="l"><a:spcBef><a:spcPts val="600"/></a:spcBef>'
                  f'<a:buFont typeface="Arial"/><a:buChar char="•"/><a:defRPr sz="1800">{_INK}</a:defRPr></a:lvl{level}pPr>'
                  for level in range(1, 10))
MASTER = (
    f'<p:sldMaster {NAMES}><p:cSld><p:bg><p:bgPr><a:solidFill><a:schemeClr val="bg1"/></a:solidFill><a:effectLst/></p:bgPr>'
    f'</p:bg>{_tree(_TITLE + _BODY)}</p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
    'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
    'folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/><p:sldLayoutId id="2147483650" '
    'r:id="rId2"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle><a:lvl1pPr algn="l"><a:buNone/><a:defRPr sz="3200" b="1">'
    f"{_INK}</a:defRPr></a:lvl1pPr></p:titleStyle><p:bodyStyle>{_LEVELS}</p:bodyStyle><p:otherStyle/></p:txStyles>"
    "</p:sldMaster>")


def _layout(kind: str, name: str, shapes: str) -> str:
    return (f'<p:sldLayout {NAMES} type="{kind}" preserve="1"><p:cSld name="{name}">{_tree(shapes)}</p:cSld><p:clrMapOvr>'
            "<a:masterClrMapping/></p:clrMapOvr></p:sldLayout>")


LAYOUT_TITLE = _layout("titleOnly", "Title Slide", _CENTRE)
LAYOUT_BODY = _layout("obj", "Title and Content", _TITLE + _CONTENT)

_COLOURS = {"dk2": "444444", "lt2": "EEEEEE", "accent1": "257DE0", "accent2": "F47230", "accent3": "5B8C5A",
            "accent4": "8A63D2", "accent5": "C2A300", "accent6": "666666", "hlink": "257DE0", "folHlink": "8A63D2"}
_FILL = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
_LINE = f'<a:ln w="9525">{_FILL}</a:ln>'
_EFFECT = "<a:effectStyle><a:effectLst/></a:effectStyle>"
_FONT = '<a:latin typeface="Calibri"/><a:ea typeface="Microsoft JhengHei"/><a:cs typeface=""/>'
THEME = (
    '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="PADOS"><a:themeElements><a:clrScheme '
    'name="PADOS"><a:dk1><a:srgbClr val="191919"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
    + "".join(f'<a:{name}><a:srgbClr val="{value}"/></a:{name}>' for name, value in _COLOURS.items())
    + f'</a:clrScheme><a:fontScheme name="PADOS"><a:majorFont>{_FONT}</a:majorFont><a:minorFont>{_FONT}</a:minorFont>'
      f'</a:fontScheme><a:fmtScheme name="PADOS"><a:fillStyleLst>{_FILL * 3}</a:fillStyleLst><a:lnStyleLst>{_LINE * 3}'
      f"</a:lnStyleLst><a:effectStyleLst>{_EFFECT * 3}</a:effectStyleLst><a:bgFillStyleLst>{_FILL * 3}</a:bgFillStyleLst>"
      "</a:fmtScheme></a:themeElements></a:theme>")
