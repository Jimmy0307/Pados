# SPDX-License-Identifier: AGPL-3.0-only
"""C12: the learning loop's health reads its real files, names what is wrong, and changes nothing."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pados.capability_loop.store import STORE_SCHEMA
from pados.operations import learning_health as health
from pados.learning.anchor import FileAnchor
from pados.learning.store import OutcomeStore
from pados.operability.health import CheckStatus
from tests.learning.learning_support import file_log, sha
from tests.learning.test_advisor import AUTH, scanned_zh_history
from tests.learning.learning_support import NOW
from tests.learning.test_advisor_issued import _advise
from tests.learning.test_cr11_learning import enabled


class _At(datetime):
    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        return NOW.astimezone(UTC)


@pytest.fixture(autouse=True)
def _same_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "datetime", _At)
    monkeypatch.setattr(health, "_results", {})


def _config(tmp_path: Path, **places: Path) -> str:
    path = tmp_path / "learning.json"
    path.write_text(json.dumps({"schema_version": "pados.learning.paths.v1"} | {k: str(v) for k, v in places.items()}),
                    encoding="utf-8")
    return str(path)


def _states(config: str) -> dict[str, tuple[CheckStatus, str | None]]:
    return {check.name: (check.status, check.reason) for check in health.learning_checks(config)}


def _all(tmp_path: Path) -> str:
    return _config(tmp_path, outcome_store=tmp_path / "learning" / "outcomes.jsonl",
                   advice_log=tmp_path / "learning" / "advice.jsonl", advice_anchor=tmp_path / "anchor",
                   loop_store=tmp_path / "learning" / "loop.json")


def _learn(tmp_path: Path) -> None:
    store = OutcomeStore(tmp_path / "learning" / "outcomes.jsonl", authenticator=AUTH, clock=lambda: NOW)
    for record in scanned_zh_history()[:3]:
        store.append(record)
    _advise(enabled(log=file_log(tmp_path)), sha("plan-1"))
    (tmp_path / "learning" / "loop.json").write_text(
        json.dumps({"schema_version": STORE_SCHEMA, "receipts": [], "candidates": {}, "progress": {}}), encoding="utf-8")


def test_nothing_configured_is_not_a_failure() -> None:
    assert set(_states("").values()) == {(CheckStatus.NOT_CONFIGURED, "LEARNING_LOOP_NOT_CONFIGURED")}


def test_intact_files_are_ok_and_looking_changes_nothing(tmp_path: Path) -> None:
    _learn(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    config = _all(tmp_path)
    assert set(_states(config).values()) == {(CheckStatus.OK, None)}
    after = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert {k: v for k, v in after.items() if k.name != "learning.json"} == before


@pytest.mark.parametrize(("damage", "check", "code"), [
    ("outcome", "learning_outcome_store", "LEARNING_STORE_CORRUPT"),
    ("advice", "learning_advice_log", "ADVICE_LOG_TRUNCATED"),
    ("anchor", "learning_advice_log", "ANCHOR_HEAD_LOST"),
    ("loop", "capability_loop_store", "LOOP_STORE_CORRUPT"),
])
def test_damage_is_named(tmp_path: Path, damage: str, check: str, code: str) -> None:
    _learn(tmp_path)
    config = _all(tmp_path)
    assert _states(config)[check] == (CheckStatus.OK, None)  # the cached result must not hide the damage
    if damage == "outcome":
        with (tmp_path / "learning" / "outcomes.jsonl").open("a", encoding="utf-8") as file:
            file.write("{ cut off\n")
    elif damage == "advice":
        (tmp_path / "learning" / "advice.jsonl").write_text("", encoding="utf-8")
    elif damage == "anchor":
        (tmp_path / "anchor" / FileAnchor.HEAD).unlink()
    else:
        (tmp_path / "learning" / "loop.json").write_text("{}", encoding="utf-8")
    states = _states(config)
    assert states.pop(check) == (CheckStatus.DEGRADED, code)
    assert set(states.values()) == {(CheckStatus.OK, None)}


def test_a_broken_configuration_and_a_missing_folder_are_degraded(tmp_path: Path) -> None:
    assert {reason for _, reason in _states(str(tmp_path / "missing.json")).values()} == {"LEARNING_CONFIG_INVALID"}
    assert {reason for _, reason in _states(_config(tmp_path, loop_store=Path("relative.json"))).values()} == {
        "LEARNING_CONFIG_INVALID"}
    states = _states(_config(tmp_path, outcome_store=tmp_path / "unplugged" / "outcomes.jsonl"))
    assert states["learning_outcome_store"] == (CheckStatus.DEGRADED, "LEARNING_STORE_UNREACHABLE")
    assert states["learning_advice_log"][0] is CheckStatus.NOT_CONFIGURED
