# SPDX-License-Identifier: AGPL-3.0-only
"""Two versions of a drawing side by side: layers, texts, dimensions, blocks and types. Shapes are not compared.

What is the same in both is taken away first. Of the rest, two rows with the same handle are one row that was changed. A
program that gives new handles when it saves shows such a change as one row removed and one added, and the report says so.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from pados.packs.drawings.record import Read, data_file, drawing, shown
from pados.packs.drawings.report import ROWS, count, not_read, notices, place, unit, version
from pados.packs.drawings.words import WORDS
from pados.work_kinds.contract import (
    OUTPUT_MAX_BYTES,
    Outcome,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from pados.work_kinds.writing import csv_file, markdown_table, plain

Row = tuple[str, ...]
Change = tuple[str, str, str, str, str]  # ADDED, REMOVED or CHANGED; what; where; before; after
_TEXT: Mapping[str, Mapping[str, Any]] = {
    "zh": {
        "title": "圖面版本比較", "before": "之前", "after": "之後", "source": "{side}：{title} ({file})，版本 {version}，SHA-256 `{sha}`",
        "method": "比較圖層、文字、尺寸標註、圖塊數量與物件類型數量；**沒有比較圖形的形狀與位置**，因此「沒有差異」不代表兩張圖相同。相同處理碼（handle）的項目視為「變更」；若 CAD 軟體存檔時更換了處理碼，變更會顯示為一項移除加一項新增。",
        "same_file": "兩個檔案的內容完全相同（SHA-256 相同）。", "summary": "摘要", "summary_head": ("比較項目", "新增", "移除", "變更"),
        "changes": {"ADDED": "新增", "REMOVED": "移除", "CHANGED": "變更"}, "head": ("變化", "項目", "位置", "之前", "之後"), "nothing": "沒有差異。",
        "more": "還有 {n} 列，請見 `changes.csv`。", "parts": {"file": "檔案", "layers": "圖層", "texts": "文字", "dimensions": "尺寸標註", "blocks": "圖塊", "types": "物件類型"},
        "file": {"version": "DXF 版本", "unit": "圖面單位"}, "blind": "兩個版本中沒有讀取的內容", "blind_note": "這些內容的差異不會出現在本比較中。"},
    "en": {
        "title": "Comparison of two versions of a drawing", "before": "Before", "after": "After",
        "source": "{side}: {title} ({file}), version {version}, SHA-256 `{sha}`",
        "method": "Layers, texts, dimensions, counts of blocks and counts of types are compared. **The shapes and their positions are not compared**, so \"no "
                  "difference\" does not mean that the two drawings are the same. Items with the same handle count as changed. A CAD program that gives new "
                  "handles when it saves makes a change show as one item removed and one added.",
        "same_file": "The two files have exactly the same content (the same SHA-256).", "summary": "Summary", "summary_head": ("Compared", "Added", "Removed", "Changed"),
        "changes": {"ADDED": "added", "REMOVED": "removed", "CHANGED": "changed"}, "head": ("Change", "Item", "Place", "Before", "After"), "nothing": "No difference.",
        "more": "{n} more rows are in `changes.csv`.",
        "parts": {"file": "File", "layers": "Layers", "texts": "Texts", "dimensions": "Dimensions", "blocks": "Blocks", "types": "Types of objects"},
        "file": {"version": "DXF version", "unit": "Drawing unit"}, "blind": "What was not read in the two versions", "blind_note": "Differences in these do not show in this comparison."}}


def _named(before: Mapping[str, tuple[str, str]], after: Mapping[str, tuple[str, str]]) -> list[Change]:
    """Things with a name: name in capitals -> (name, what is said about it)."""
    found: list[Change] = []
    for key in dict.fromkeys([*before, *after]):
        old, new = before.get(key), after.get(key)
        if old is None and new is not None:
            found.append(("ADDED", new[0], "", "", new[1]))
        elif new is None and old is not None:
            found.append(("REMOVED", old[0], "", old[1], ""))
        elif old is not None and new is not None and old[1] != new[1]:
            found.append(("CHANGED", new[0], "", old[1], new[1]))
    return found


def _rows(before: Iterable[Row], after: Iterable[Row], line: Callable[[Row], tuple[str, str, str]]) -> list[Change]:
    """Rows whose first cell is the handle. ``line`` gives what it is, where it is, and what it says."""
    old, new = list(before), defaultdict[Row, list[Row]](list)
    for row in after:
        new[row[1:]].append(row)
    left = []
    for row in old:
        same = new.get(row[1:])
        if same:
            same.pop()
        else:
            left.append(row)
    rest = [row for rows in new.values() for row in rows]
    by_handle = {row[0]: row for row in rest if row[0]}
    found: list[Change] = []
    changed = set()
    for row in left:
        what, where, said = line(row)
        other = by_handle.get(row[0])
        if other is not None and row[0] not in changed and line(other)[0] == what:
            changed.add(row[0])
            there = line(other)[1]
            found.append(("CHANGED", what, there if there == where else f"{where} → {there}", said, line(other)[2]))
        else:
            found.append(("REMOVED", what, where, said, ""))
    for row in rest:
        if not (row[0] in changed and by_handle.get(row[0]) is row):
            what, where, said = line(row)
            found.append(("ADDED", what, where, "", said))
    return found


def _layer_facts(read: Read, words: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    wrong = {"defined": False, "shown": False, "frozen": True, "locked": True, "plotted": False}
    return {layer["name"].upper(): (layer["name"], "; ".join([
        f"{layer['model']} / {layer['paper']} / {layer['blocks']}", *(words["states"][key] for key, value in wrong.items() if layer[key] is value)]))
        for layer in read.facts["layers"]}


def _changes(before: Read, after: Read, language: str) -> dict[str, list[Change]]:
    words, own = WORDS[language], _TEXT[language]

    def text_line(row: Row) -> tuple[str, str, str]:
        _, layer, kind, where, tag, text = row
        return f"{kind} {tag}".strip(), f"{place(words, where)}, {layer}{f', {row[0]}' if row[0] else ''}", text

    def size_line(row: Row) -> tuple[str, str, str]:
        _, layer, where, kind, measured, override = row
        said = f"{measured or words['missing']}{f' [{words["blank"] if override == " " else override}]' if override else ''}"
        return str(words["kinds"][kind]), f"{place(words, where)}, {layer}{f', {row[0]}' if row[0] else ''}", said

    def sizes(read: Read) -> list[Row]:
        return [(row[0], row[1], row[2], row[3], shown(row[4]), row[6]) for row in read.facts["dimensions"]]

    def blocks(read: Read) -> dict[str, tuple[str, str]]:
        return {item["name"].upper(): (item["name"], f"{count(words, item['model'])} / {count(words, item['paper'])}") for item in read.facts["blocks"]}

    def types(read: Read) -> dict[str, tuple[str, str]]:
        return {item["type"]: (item["type"], f"{item['model']} / {item['paper']} / {item['blocks']}") for item in read.facts["entities"]}

    def file(read: Read) -> dict[str, tuple[str, str]]:
        return {"version": (own["file"]["version"], version(words, read.facts)), "unit": (own["file"]["unit"], unit(words, read.facts["units"]["code"]))}

    return {"file": _named(file(before), file(after)), "layers": _named(_layer_facts(before, words), _layer_facts(after, words)),
            "texts": _rows(before.texts, after.texts, text_line), "dimensions": _rows(sizes(before), sizes(after), size_line),
            "blocks": _named(blocks(before), blocks(after)), "types": _named(types(before), types(after))}


def _tally(changes: Sequence[Change]) -> dict[str, int]:
    return {kind: sum(1 for change in changes if change[0] == kind) for kind in ("ADDED", "REMOVED", "CHANGED")}


def _markdown(title: str, sides: Mapping[str, Read], changes: Mapping[str, list[Change]], language: str) -> str:
    own, words = _TEXT[language], WORDS[language]
    lines = [f"# {own['title']}: {plain(title)}", ""]
    for side, read in sides.items():
        item = read.document
        lines += [own["source"].format(side=own[side], title=plain(item.title), file=plain(item.file_name), version=item.version, sha=item.sha256), ""]
    lines += [own["same_file"], ""] if sides["before"].document.sha256 == sides["after"].document.sha256 else []
    lines += [own["method"], "", f"## {own['summary']}", "",
              *markdown_table(own["summary_head"], [(own["parts"][part], *_tally(found).values()) for part, found in changes.items()])]
    heads = {"layers": words["layer_head"][1:4], "types": words["entity_head"][1:4], "blocks": words["block_head"][2:4]}
    for part, found in changes.items():
        lines += [f"## {own['parts'][part]}", "", *([" / ".join(heads[part]), ""] if part in heads and found else [])]
        lines += markdown_table(own["head"], [(own["changes"][change[0]], *change[1:]) for change in found[:ROWS]]) if found else [own["nothing"], ""]
        lines += [own["more"].format(n=len(found) - ROWS), ""] if len(found) > ROWS else []
    lines += [f"## {own['blind']}", "", own["blind_note"], ""]
    for side, read in sides.items():
        lines += [f"### {own[side]}", "", *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                                          for line in (*notices(words, read.facts), *not_read(words, read.facts)))]
    return "\n".join(lines)


def drawing_compare(given: ToolInput) -> ToolResult:
    language = str(given.values.get("language") or "zh")
    sides = {name: drawing(given, name) for name in ("before", "after")}
    changes = _changes(sides["before"], sides["after"], language)
    tally = {part: _tally(found) for part, found in changes.items()}
    before, after = sides["before"].document.sha256, sides["after"].document.sha256
    rows = [("part", "change", "item", "place", "before", "after", "before_sha256", "after_sha256"),
            *((part, *change, before, after) for part, found in changes.items() for change in found)]
    record = {"schema": "pados.drawing-comparison.v1", **{name: read.source for name, read in sides.items()}, "summary": tally,
              "changes": changes, "not_read": {name: read.facts["not_read"] for name, read in sides.items()},
              "notices": {name: read.facts["notices"] for name, read in sides.items()}, "shapes_compared": False}
    files = {"comparison.md": _markdown(given.title, sides, changes, language).encode("utf-8"), "changes.csv": csv_file(rows),
             "result.json": data_file(record)}
    if sum(map(len, files.values())) > OUTPUT_MAX_BYTES:
        raise ToolRefused("OUTPUT_TOO_LARGE")
    partial = any(read.incomplete for read in sides.values())
    return ToolResult(Outcome.PARTIAL if partial else Outcome.COMPLETE, files, {
        "before_sha256": before, "after_sha256": after, **{part: sum(found.values()) for part, found in tally.items()}, "shapes_compared": False})
