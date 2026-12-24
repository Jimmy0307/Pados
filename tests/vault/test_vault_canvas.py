# SPDX-License-Identifier: AGPL-3.0-only
"""The project map, read back by a parser written from the JSON Canvas 1.0 specification (jsoncanvas.org/spec/1.0)."""
from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.vault import archive, canvas, folder
from pados.vault.notes import NoteLink, Record
from pados.vault.snapshot import Snapshot

PROJECT = "11111111-2222-4333-8444-555555555555"
FOLDER = "Demo 11111111"
SIDES = {"top", "right", "bottom", "left"}
NODE_KEYS = {"id", "type", "x", "y", "width", "height", "color"}
OWN_KEYS = {"text": ({"text"}, set()), "file": ({"file"}, {"subpath"}), "link": ({"url"}, set()),
            "group": (set(), {"label", "background", "backgroundStyle"})}
EDGE_KEYS = {"id", "fromNode", "fromSide", "fromEnd", "toNode", "toSide", "toEnd", "color", "label"}


@dataclass(frozen=True)
class Canvas:
    nodes: dict[str, dict[str, Any]]
    edges: list[dict[str, Any]]


def _colour(value: Any) -> None:
    assert value is None or re.fullmatch(r"[1-6]|#[0-9A-Fa-f]{6}", value), value


def parse(content: str) -> Canvas:
    data = json.loads(content)
    assert set(data) <= {"nodes", "edges"}
    nodes: dict[str, dict[str, Any]] = {}
    for node in data.get("nodes", []):
        needed, allowed = OWN_KEYS[node["type"]]
        assert NODE_KEYS - {"color"} | needed <= set(node) <= NODE_KEYS | needed | allowed
        assert all(type(node[key]) is int for key in ("x", "y", "width", "height"))
        assert isinstance(node["id"], str) and node["id"] not in nodes
        _colour(node.get("color"))
        nodes[node["id"]] = node
    seen: set[str] = set()
    for edge in data.get("edges", []):
        assert {"id", "fromNode", "toNode"} <= set(edge) <= EDGE_KEYS and edge["id"] not in seen
        assert edge["fromNode"] in nodes and edge["toNode"] in nodes
        assert edge.get("fromSide", "top") in SIDES and edge.get("toSide", "top") in SIDES
        assert edge.get("fromEnd", "none") in {"none", "arrow"} and edge.get("toEnd", "none") in {"none", "arrow"}
        _colour(edge.get("color"))
        seen.add(edge["id"])
    return Canvas(nodes, data.get("edges", []))


def _key(kind: str, number: int) -> str:
    return f"{kind}:{number:08d}-0000-4000-8000-000000000000"


def _snapshot(tasks: int = 30) -> Snapshot:
    goal = Record(key=_key("goal", 1), kind="goal", folder="Goals", title='Goal "one" [x]',
                  links=tuple(NoteLink("Task", _key("task", number)) for number in range(tasks)))
    made = [Record(key=_key("task", number), kind="task", folder="Tasks", title=f"工作 {number}",
                   links=(NoteLink("Goal", goal.key), *((NoteLink("Depends on", _key("task", 0)),) if number else ()),
                          NoteLink("gone", _key("task", 999)))) for number in range(tasks)]
    home = Record(key=f"project:{PROJECT}", kind="project", folder="", title="Demo",
                  links=(NoteLink("goal", goal.key), NoteLink("memory", _key("memory", 1))))
    memory = Record(key=_key("memory", 1), kind="memory", folder="Memory", title="Rule")
    return Snapshot(PROJECT, FOLDER, (home, goal, *made, memory), {})


def test_every_note_is_a_card_and_every_link_one_line(tmp_path: Path) -> None:
    snapshot = _snapshot()
    report = folder.export(tmp_path, snapshot)
    assert report.map == "WRITTEN" and report.written == len(snapshot.records)
    drawn = parse((tmp_path / report.folder / canvas.NAME).read_text(encoding="utf-8"))
    files = [node["file"] for node in drawn.nodes.values() if node["type"] == "file"]
    assert len(files) == len(set(files)) == len(snapshot.records)
    assert all((tmp_path / name).is_file() for name in files), "a card opens a note that exists"
    assert len(drawn.edges) == 1 + 30 + 29, "project to goal, goal to each task, and each task to the one it needs"
    boxes = [node for node in drawn.nodes.values() if node["type"] == "group"]
    cards = [node for node in drawn.nodes.values() if node["type"] == "file"]
    for one in cards:
        assert sum(box["x"] <= one["x"] and one["x"] + one["width"] <= box["x"] + box["width"]
                   and one["y"] + one["height"] <= box["y"] + box["height"] for box in boxes) == 1
        assert not any(one is not two and abs(one["x"] - two["x"]) < one["width"]
                       and abs(one["y"] - two["y"]) < one["height"] for two in cards), "no card covers another"


def test_a_second_export_leaves_the_same_map_and_a_moved_card_alone(tmp_path: Path) -> None:
    first = folder.export(tmp_path, _snapshot())
    target = tmp_path / first.folder / canvas.NAME
    assert folder.export(tmp_path, _snapshot()).map == "UNCHANGED"
    assert folder.export(tmp_path, _snapshot(3)).map == "WRITTEN"
    moved = target.read_text(encoding="utf-8").replace('"y": 60', '"y": 61', 1)
    target.write_text(moved, encoding="utf-8", newline="\n")
    report = folder.export(tmp_path, _snapshot(4))
    assert report.map == "LEFT_ALONE" and target.read_text(encoding="utf-8") == moved
    assert [(item.path.rsplit("/", 1)[-1], item.reason) for item in report.skipped] == [(canvas.NAME, "EDITED")]
    target.unlink()
    assert folder.export(tmp_path, _snapshot(4)).map == "WRITTEN"


def test_a_file_of_the_person_with_that_name_is_never_replaced(tmp_path: Path) -> None:
    own = tmp_path / "PADOS" / FOLDER / canvas.NAME
    own.parent.mkdir(parents=True)
    own.write_text("{}", encoding="utf-8")
    report = folder.export(tmp_path, _snapshot())
    assert report.map == "LEFT_ALONE" and own.read_text(encoding="utf-8") == "{}"
    assert report.skipped[-1].reason == "NOT_WRITTEN_BY_PADOS"


def test_the_archive_has_the_same_map(tmp_path: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(archive.build(_snapshot()))) as made:
        content = made.read(f"PADOS/{FOLDER}/{canvas.NAME}").decode()
        made.extractall(tmp_path)
    assert parse(content).nodes
    assert folder.export(tmp_path, _snapshot()).map == "UNCHANGED", "unpacked into a vault it is what an export writes"
