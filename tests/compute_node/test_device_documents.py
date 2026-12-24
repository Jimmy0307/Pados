# SPDX-License-Identifier: AGPL-3.0-only
"""The text of a document leaves this computer only at the strictest level that holds when it is sent."""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from device_support import PROJECT_A, home_settings

import pados.db
from pados.enterprise.classification import DataClassification
from pados.worker import device_jobs

DOCUMENT = "00000000-0000-4000-8000-00000000000d"


class Reader:
    def __init__(self, levels: dict[str, DataClassification]) -> None:
        self._levels = levels

    def levels(self, _project_id: str, *, document_ids: Any, hashes: Any) -> dict[str, DataClassification]:
        return {key: value for key, value in self._levels.items() if key in document_ids}


def _level(patch: pytest.MonkeyPatch, folder: Path, found: dict[str, DataClassification]) -> DataClassification:
    @contextmanager
    def opened(_settings: object) -> Iterator[Any]:
        yield Reader(found)

    patch.setattr(pados.db, "session_scope", opened)
    patch.setattr(device_jobs, "project_classification", lambda _session, _project: DataClassification.INTERNAL)
    patch.setattr(device_jobs, "knowledge_reader", opened)
    return device_jobs._level(home_settings(folder), PROJECT_A, folder)


def test_a_document_made_stricter_after_the_step_was_prepared_counts(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    assert _level(monkeypatch, tmp_path, {}) is DataClassification.INTERNAL
    (tmp_path / "inputs.json").write_text(json.dumps(
        {"documents": {"documents": [{"document_id": DOCUMENT, "version": 1}]}}), encoding="utf-8")
    assert _level(monkeypatch, tmp_path, {DOCUMENT: DataClassification.PUBLIC}) is DataClassification.INTERNAL
    assert _level(monkeypatch, tmp_path, {DOCUMENT: DataClassification.CONFIDENTIAL}) is DataClassification.CONFIDENTIAL
    with pytest.raises(device_jobs.DeviceInputRefused, match="WORK_DOCUMENT_NOT_FOUND"):
        _level(monkeypatch, tmp_path, {})
