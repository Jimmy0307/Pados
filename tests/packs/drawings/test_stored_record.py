# SPDX-License-Identifier: AGPL-3.0-only
"""The stored record of a drawing: another or a damaged one is refused with a closed code, and importing the file again stores
a new one."""
from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any

import pytest

from pados.packs.drawings import report
from pados.packs.drawings.facts import SCHEMA
from pados.packs.drawings.record import SCHEMA as READ
from pados.project_knowledge.extraction import DRAWING_PARSER_VERSION, PARSER_VERSION, parser_version
from pados.project_knowledge.formats import FORMATS
from pados.work_kinds.contract import Document, ToolRefused
from tests.packs.drawings import drawing_files as dxf
from tests.packs.drawings.test_compare_fields import BASE, _made, _walk, _with, rich


def _both(document: Document) -> tuple[Any, Any]:
    return (_made("DRAWING_REPORT", {"drawing": (document,)}), _made("DRAWING_COMPARE", {"before": (document,), "after": (_with(rich()),)}))


def _with_source(source: Any) -> Document:
    return replace(BASE, passages=(replace(BASE.passages[0], source=source),))


def test_every_record_has_its_own_parser_version_and_no_other_format_shares_it() -> None:
    """Only a new version makes PADOS read the same bytes again: the record and the version have the same number. The other
    formats keep theirs, because their reading did not change."""
    assert SCHEMA == READ and SCHEMA.rpartition("/v")[2] == DRAWING_PARSER_VERSION.rpartition("-")[2]
    versions = {item.kind: parser_version(item.media_type) for item in FORMATS}
    assert versions.pop("dxf") == DRAWING_PARSER_VERSION and set(versions.values()) == {PARSER_VERSION} and PARSER_VERSION == "pados-knowledge-3"


@pytest.mark.parametrize("change", [
    {"schema": "pados.drawing/v2"}, {"schema": "pados.drawing/v4"}, {"schema": None}, {"dimensions": [["x"]]}, {"parts": None}, {"blocks": [{}]}, {"notices": {"NEW": 1}},
    {"notices": {"BLOCKS_ENDLESS": 3}}, {"units": {"code": "4", "system": None}}, {"extents": {"stated": [0, 0, 1], "calculated": None, "reason": ""}},
    {"extents": {"stated": [0, 0, 1, 10**400], "calculated": None, "reason": ""}}, {"preview": {"lines": [["<script>", 1]]}}, {"more": 1}])
def test_a_record_that_is_not_the_one_of_this_reader_is_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ToolRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
        _both(_with({**rich(), **change}))


@pytest.mark.parametrize("source", [None, [], {}, {"texts": []}, {"drawing": [1], "texts": []}, {"drawing": {}, "texts": []}, {"drawing": None, "texts": None}])
def test_a_source_that_is_no_record_is_refused(source: Any) -> None:
    with pytest.raises(ToolRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
        _both(_with_source(source))


def test_a_text_that_is_too_short_or_a_second_passage_without_texts_is_refused() -> None:
    good = _with(rich())
    for passages in ((replace(good.passages[0], source={**good.passages[0].source, "texts": [["a"]]}),), (*good.passages, replace(good.passages[0], source={"cells": []}))):
        with pytest.raises(ToolRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
            _both(replace(good, passages=passages))


def test_no_damage_of_one_value_leaves_as_another_error() -> None:
    record, refused = rich(), 0
    paths = [path for path, _ in _walk({key: value for key, value in record.items() if key != "preview"}) if path != ("texts",)]
    for path in paths:
        for value in (None, "x", -1, [], {}, KeyError):
            other: Any = copy.deepcopy(record)
            parent = other
            for key in path[:-1]:
                parent = parent[key]
            if value is KeyError:
                del parent[path[-1]]
            else:
                parent[path[-1]] = value
            try:
                _made("DRAWING_COMPARE", {"before": (_with(other),), "after": (_with(record),)})
                _made("DRAWING_REPORT", {"drawing": (_with(other),)})
            except ToolRefused as exc:
                assert exc.code == "WORK_DOCUMENT_IMPORT_AGAIN"
                refused += 1
    assert refused > 3 * len(paths)


def test_the_states_of_the_layers_are_looked_up_once_and_not_for_every_part(monkeypatch: pytest.MonkeyPatch) -> None:
    calls, real = [], report._off
    monkeypatch.setattr(report, "_off", lambda *given: calls.append(1) or real(*given))

    def lookups(parts: int) -> int:
        calls.clear()
        from tests.packs.drawings.test_drawing_kinds import _report

        _report(dxf.drawing([dxf.insert(f"{n:X}", "BOLT", attributes=[("NO", str(n))]) for n in range(parts)], [dxf.block("BOLT")]))
        return len(calls)

    assert lookups(40) == lookups(2)
