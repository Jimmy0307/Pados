# SPDX-License-Identifier: AGPL-3.0-only
"""Draw the architecture views: ``docs/architecture/public/views/*.json`` to one SVG each, and their index page.

Usage: python scripts/release/render_architecture_views.py ARCHIFY_DIR [VIEW ...]

ARCHIFY_DIR is the unpacked ``archify/`` folder of a release of https://github.com/tt-a1i/archify (Apache-2.0; made with
v3.4.0). It is a tool of the author of a picture: PADOS neither contains nor installs it. It gets an empty home folder and
no check for updates. Of its picture only the shapes are kept; its fonts, scripts, styles and brand data are not.

Without ARCHIFY_DIR the index can be written alone: ``--index``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
VIEWS = ROOT / "docs" / "architecture" / "public" / "views"
ORDER = ("system", "component", "data-flow", "agent-execution", "model-routing", "governance", "distributed-execution",
         "context-management", "deployment", "installation", "capability-dependency")
LEGEND = {"frontend": "What a person uses", "backend": "Part of PADOS", "database": "Kept data", "security": "Check or decision",
          "messagebus": "Separate limited process", "external": "Other program", "cloud": "Outside this computer"}
OPTIONAL = "Dashed: optional, off, or not tried live"
TEXT_SCALE = 1.17  # the system font is narrower than the font that the tool measures with
_LIGHT = {"paper": "#ffffff", "ink": "#0f172a", "soft": "#475569", "line": "#475569", "region": "#94a3b8",
          "frontend": "#0e7490", "backend": "#047857", "database": "#6d28d9", "cloud": "#b45309", "security": "#be123c",
          "messagebus": "#c2410c", "external": "#475569"}
_DARK = {"paper": "#0f172a", "ink": "#f1f5f9", "soft": "#cbd5e1", "line": "#94a3b8", "region": "#64748b",
         "frontend": "#22d3ee", "backend": "#34d399", "database": "#a78bfa", "cloud": "#fbbf24", "security": "#fb7185",
         "messagebus": "#fb923c", "external": "#94a3b8"}
_KINDS = tuple(LEGEND)
_HEAD = """<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- Made by scripts/release/render_architecture_views.py. Change the JSON files, not this page. -->
# PADOS architecture in eleven views

Each view answers one question. The pictures show what the code does; where an older document says something else, the
code and these views count. Each picture follows the light or dark setting of your system and prints in light colours.

What is true in every view:

- PostgreSQL holds the authoritative state. The web page, Markdown and Obsidian show it.
- What a model answers is not a fact.
- A finished run is not an accepted result.
- Installed is not authorized.
- A cloud model needs its own approval for each question.

A dashed border marks a part that is optional, off by default or not tried live. The words in the box say which.

To change a view, edit its JSON file, also when a file that it names moves. Then draw it again:
`python scripts/release/render_architecture_views.py ARCHIFY_DIR VIEW`. ARCHIFY_DIR is an unpacked release of
[Archify](https://github.com/tt-a1i/archify) 3.4.0, which PADOS does not contain. Its licence: [ARCHIFY_LICENSE.txt](ARCHIFY_LICENSE.txt)."""


def load(name: str) -> dict[str, Any]:
    return dict(json.loads((VIEWS / f"{name}.json").read_text(encoding="utf-8")))


def source_digest(name: str) -> str:
    """Of the content, so that line ends of a checkout do not matter."""
    return hashlib.sha256(json.dumps(load(name), sort_keys=True).encode()).hexdigest()


def tool_input(view: dict[str, Any]) -> dict[str, Any]:
    """The source without what only PADOS adds to it."""
    boxes = [{key: value for key, value in box.items() if key != "files"} for box in view["components"]]
    entries = {kind: {"label": label} for kind, label in LEGEND.items()}
    regions = {"boundaries": view["boundaries"]} if "boundaries" in view else {}
    return {"schema_version": 1, "diagram_type": "architecture", "components": boxes, "connections": view["connections"], **regions,
            "meta": {"title": view["title"], "output": "view.html", "quality_profile": "standard", "locale": "en",
                     "feedback_links": False, "legend": {"entries": entries}}}


def _variables(colours: dict[str, str]) -> str:
    return "".join(f"--{name}:{value};" for name, value in colours.items())


def style() -> str:
    kinds = "".join(f".c-{kind}{{fill:var(--{kind});fill-opacity:.1;stroke:var(--{kind})}}.t-{kind}{{fill:var(--{kind})}}"
                    f".s-{kind}{{stroke:var(--{kind});color:var(--{kind})}}" for kind in _KINDS)
    lines = "".join(f".a-{name}{{stroke:var(--{colour})}}.m-{name}{{fill:var(--{colour})}}.t-edge-{name}{{fill:var(--{colour})}}"
                    for name, colour in (("default", "line"), ("emphasis", "backend"), ("security", "security"), ("dashed", "database")))
    return (f"svg{{{_variables(_LIGHT)}font-family:'Segoe UI',system-ui,Roboto,'Helvetica Neue',Arial,sans-serif}}"
            f"@media screen and (prefers-color-scheme:dark){{svg{{{_variables(_DARK)}}}}}"
            ".paper,.c-mask{fill:var(--paper)}.halo{stroke:var(--paper)}.c-pill{stroke:none}"
            f"{kinds}{lines}[class^='a-']{{fill:none}}.a-dashed{{stroke-dasharray:5 4}}.optional{{stroke-dasharray:6 4}}"
            ".t-primary{fill:var(--ink)}.t-muted,.t-dim{fill:var(--soft)}"
            ".c-region,.c-security-group{fill:none;stroke:var(--region);stroke-dasharray:2 4}"
            ".semantic-sigil *{fill:none;stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round}"
            ".semantic-sigil .sigil-badge{stroke:none}.semantic-sigil .sigil-fill{fill:currentColor;stroke:none}")


def _mark_optional(svg: str, view: dict[str, Any]) -> str:
    for box in view["components"]:
        if "tag" in box:
            svg = re.sub(rf'(<g id="node-{re.escape(box["id"])}".*?class="c-{box["type"]})"', r'\1 optional"', svg, count=1, flags=re.DOTALL)
    return svg


def _legend_of_borders(svg: str) -> str:
    """One more entry behind the last one of the legend."""
    found = re.findall(r'data-legend-x="([\d.]+)" data-legend-baseline="([\d.]+)" data-legend-width="([\d.]+)"', svg)
    if not found:
        raise SystemExit("LEGEND_NOT_FOUND")
    left, base, width = (float(item) for item in found[-1])
    x = left + width + 22
    entry = (f'<rect x="{x:g}" y="{base - 9:g}" width="16" height="10" rx="2.5" class="c-external optional" stroke-width="1"/>'
             f'<text x="{x + 22:g}" y="{base:g}" class="t-muted" font-size="10" font-weight="500">{escape(OPTIONAL)}</text>')
    end = svg.rindex("</g>")
    return svg[:end] + entry + svg[end:]


def clean(raw: str, name: str) -> str:
    """The shapes of the drawing in the colours and the fonts of this file, without anything that is not needed."""
    view = load(name)
    svg = _mark_optional(raw, view)
    if any("tag" in box for box in view["components"]):
        svg = _legend_of_borders(svg)
    for whole in (r"<style\b.*?</style>", r"<style\s*/>", r"<metadata\b.*?</metadata>", r"<!--.*?-->", r"<pattern\b.*?</pattern>",
                  r"<title\b.*?</title>", r"<desc\b.*?</desc>", r'<rect class="archify-bake-background"[^>]*/>',
                  r'<rect[^>]*fill="url\(#grid\)"[^>]*/>', r"<\?xml.*?\?>"):
        svg = re.sub(whole, "", svg, flags=re.DOTALL)
    svg = re.sub(r'(data-graph-role="automatic-crossover-underlay"[^>]*?) stroke="#[0-9a-fA-F]+"', r'\1 class="halo"', svg)
    body = svg[svg.index(">", svg.index("<svg")) + 1:svg.rindex("</svg>")]
    body = re.sub(r'\s(?:data-[\w-]+|tabindex|role|aria-label|aria-pressed|style)="[^"]*"', "", body)
    body = re.sub(r'font-size="([\d.]+)"', lambda size: f'font-size="{float(size[1]) * TEXT_SCALE:g}"', body)
    body = "\n".join(line.strip() for line in body.splitlines() if line.strip())
    box = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', raw)
    if box is None:
        raise SystemExit("VIEWBOX_NOT_FOUND")
    width, height = box.groups()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
            f'aria-labelledby="title question" lang="en">\n'
            f"<!-- SPDX-License-Identifier: AGPL-3.0-only AND Apache-2.0. Drawn with Archify; see THIRD_PARTY_NOTICES.md. -->\n"
            f"<!-- Made by scripts/release/render_architecture_views.py. source-sha256: {source_digest(name)} -->\n"
            f'<title id="title">PADOS: {escape(view["title"])}</title>\n<desc id="question">{escape(view["question"])}</desc>\n'
            f'<style>{style()}</style>\n<rect class="paper" width="100%" height="100%"/>\n{body}\n</svg>\n')


def draw(archify: Path, name: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "home").mkdir()
        (work / "in.json").write_text(json.dumps(tool_input(load(name))), encoding="utf-8")
        environment = {**os.environ, "HOME": str(work / "home"), "USERPROFILE": str(work / "home"), "ARCHIFY_UPDATE_CHECK_DISABLED": "1"}
        done = subprocess.run(["node", str(archify / "bin" / "archify.mjs"), "export-svg", "architecture", str(work / "in.json"),
                               str(work / "out.svg"), "--theme", "light"], cwd=work, env=environment, capture_output=True, text=True,
                              encoding="utf-8", timeout=120, check=False)
        if done.returncode:
            raise SystemExit(f"DRAWING_FAILED {name}\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
        picture = clean((work / "out.svg").read_text(encoding="utf-8"), name)
    (VIEWS / f"{name}.svg").write_text(picture, encoding="utf-8", newline="\n")


def _section(name: str) -> str:
    view = load(name)
    notes = "\n".join(f"- {note}" for note in view["notes"])
    rows = "\n".join(f"| {box['label']} | {'; '.join(filter(None, [box['sublabel'], box.get('tag')]))} | "
                     f"{', '.join(f'`{path}`' for path in box['files'])} |" for box in view["components"])
    return (f"## {view['title']}\n\n{view['question']}\n\n[![{view['title']}]({name}.svg)]({name}.svg)\n\n{notes}\n\n"
            f"<details><summary>Boxes and their files (source: <a href=\"{name}.json\">{name}.json</a>)</summary>\n\n"
            f"| Box | What it is | Files |\n| --- | --- | --- |\n{rows}\n\n</details>\n")


def index() -> str:
    links = "\n".join(f"{number}. [{load(name)['title']}](#{name}): {load(name)['question']}" for number, name in enumerate(ORDER, 1))
    return f"{_HEAD}\n\n{links}\n\n" + "\n".join(_section(name) for name in ORDER)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draw the architecture views.")
    parser.add_argument("archify", type=Path, nargs="?")
    parser.add_argument("views", nargs="*", metavar="VIEW", help=", ".join(ORDER))
    parser.add_argument("--index", action="store_true", help="write only the index page")
    args = parser.parse_args(argv)
    if args.archify is None and not args.index:
        parser.error("ARCHIFY_DIR or --index is needed")
    for name in args.views or ORDER if args.archify else ():
        draw(args.archify.resolve(), name)
        print(f"DRAWN {name}")
    (VIEWS / "README.md").write_text(index(), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
