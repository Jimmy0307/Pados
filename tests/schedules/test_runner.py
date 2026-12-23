# SPDX-License-Identifier: AGPL-3.0-only
"""The runner without a database: it says that it is in trouble at once, and writes one line about it, not one a look."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, NoReturn

import pytest
from sqlalchemy.exc import OperationalError

from pados.schedules import runner as module
from pados.schedules.runner import ScheduleRunner


def _away(settings: Any) -> NoReturn:
    raise OperationalError("SELECT 1", {}, Exception("away"))


def test_a_lasting_trouble_is_one_line_in_the_log(monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[tuple[str, dict[str, Any]]] = []
    log = SimpleNamespace(warning=lambda event, **values: lines.append((event, values)),
                          info=lambda event, **values: lines.append((event, values)))
    monkeypatch.setattr(module, "_LOG", log)
    runner = ScheduleRunner(SimpleNamespace(schedules_enabled=True), _away)
    runner.look_once()
    assert runner.view()["error"] == "DATABASE_UNAVAILABLE" and lines == []
    for _ in range(4):
        runner.look_once()
    assert [event for event, _ in lines] == ["schedules.look_failed"]
    monkeypatch.setattr(module, "look", lambda *args, **kwargs: [])
    runner.look_once()
    assert runner.view()["error"] is None
    assert lines[-1] == ("schedules.look_recovered", {"failed_looks": 5})


def test_switched_off_it_never_starts() -> None:
    runner = ScheduleRunner(SimpleNamespace(schedules_enabled=False), _away)
    runner.start()
    assert runner.view() == {"state": "OFF", "error": None}
