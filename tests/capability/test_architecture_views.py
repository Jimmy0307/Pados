# SPDX-License-Identifier: AGPL-3.0-only
"""The architecture views stay true to the tree: named files exist, each picture is of its source, nothing is loaded."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[2]
MAX_BOXES = 15


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_architecture_views", ROOT / "scripts/release/render_architecture_views.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _tool()
VIEWS = tool.VIEWS


def _picture(name: str) -> str:
    return str((VIEWS / f"{name}.svg").read_text(encoding="utf-8"))


def test_there_is_one_source_and_one_picture_for_each_view() -> None:
    for suffix in ("json", "svg"):
        assert {path.stem for path in VIEWS.glob(f"*.{suffix}")} == set(tool.ORDER)


@pytest.mark.parametrize("name", tool.ORDER)
def test_every_box_names_files_that_exist(name: str) -> None:
    view = tool.load(name)
    boxes = view["components"]
    assert 0 < len(boxes) <= MAX_BOXES
    assert all(box["files"] for box in boxes)
    named = [path for box in boxes for path in box["files"]]
    named += re.findall(r"\b(?:src|docs|deploy|packages|web)/[\w./-]+\w", " ".join(view["notes"]))
    assert [path for path in named if not (ROOT / path).exists()] == []


@pytest.mark.parametrize("name", tool.ORDER)
def test_arrows_and_regions_name_boxes_of_the_view(name: str) -> None:
    view = tool.load(name)
    ids = [box["id"] for box in view["components"]]
    ends = {arrow[end] for arrow in view["connections"] for end in ("from", "to")}
    inside = {box for region in view.get("boundaries", ()) for box in region["wraps"]}
    assert len(ids) == len(set(ids)) and ends | inside <= set(ids)


@pytest.mark.parametrize("name", tool.ORDER)
def test_the_picture_was_drawn_from_this_source(name: str) -> None:
    picture = _picture(name)
    assert f"source-sha256: {tool.source_digest(name)}" in picture, "draw the view again: scripts/release/render_architecture_views.py"
    words = " ".join(" ".join(ElementTree.fromstring(picture).itertext()).split())
    boxes = tool.load(name)["components"]
    assert [box["label"] for box in boxes if box["label"] not in words] == []
    assert picture.count('optional" ') >= sum("tag" in box for box in boxes)


@pytest.mark.parametrize("name", tool.ORDER)
def test_the_picture_loads_and_runs_nothing(name: str) -> None:
    picture = _picture(name).replace('xmlns="http://www.w3.org/2000/svg"', "")
    assert not re.search(r"<script|<foreignObject|<image|\bon\w+=|href=|https?:|data:|@import|@font-face|url\((?!#)", picture)


def test_the_index_is_current_and_linked() -> None:
    index = (VIEWS / "README.md").read_text(encoding="utf-8")
    assert index == tool.index(), "write it again: scripts/release/render_architecture_views.py --index"
    assert all(f"]({name}.svg)" in index and f'"{name}.json"' in index for name in tool.ORDER)
    for page in ("README.md", "ARCHITECTURE.md"):
        assert "docs/architecture/public/views/README.md" in (ROOT / page).read_text(encoding="utf-8")
