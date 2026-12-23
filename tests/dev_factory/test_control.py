# SPDX-License-Identifier: AGPL-3.0-only
"""Stopping and discarding a run: what a person wishes reaches the process that works, and nothing more than that."""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from factory_support import Agents, edit, factory, git, make_repository, plan, task

from pados.dev_factory import control
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.process import bounded
from pados.operability.stop_signal import watching


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path / "repo")


class StoppedDuring(Agents):
    """A person presses stop while the worker answers."""

    directory: Path

    def __call__(self, agent: str, prompt: str, *, timeout: int) -> Any:
        if len(self.calls) == 0:
            control.want(self.directory, control.STOP)
            time.sleep(control._LOOK_SECONDS + 0.05)
        return super().__call__(agent, prompt, timeout=timeout)


def test_a_stop_ends_the_attempt_without_counting_it_and_the_run_goes_on_later(tmp_path: Path, repository: Path) -> None:
    agents = StoppedDuring([edit("a.py", "A = 5\n"), edit("a.py", "A = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py")), agents)
    agents.directory = made.journal.directory
    result = made.advance()
    assert (result["status"], result["tasks"], result["agent_calls"]) == ("STOPPED", {"one": "PENDING"}, 1)
    assert made.journal.state()["tasks"]["one"]["attempts"] == 0
    assert "RUN_STOPPED" in [item["event"] for item in made.journal.events()]
    assert git(repository, "show", f"{result['branch']}:a.py") == "A = 0"  # the cut-off answer is not used
    assert made.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"  # an old stop does not end a later start


def test_the_starting_program_can_end_a_run_too(tmp_path: Path, repository: Path) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py")), Agents([]))
    assert made.advance(also=lambda: "SERVER_STOPPING")["tasks"] == {"one": "PENDING"}


def test_a_discarded_run_is_final(tmp_path: Path, repository: Path) -> None:
    made = factory(tmp_path, plan(repository, task("risky", "a.py", risk="HIGH")), Agents([edit("a.py", "A = 1\n")]))
    [request] = made.advance()["decisions"]
    control.want(made.journal.directory, control.DISCARDED)
    assert made.summary()["status"] == "DISCARDED"
    for refused in (made.advance, lambda: made.decide(request["decision_id"], "ACCEPT", decided_by="p", reason=""),
                    lambda: control.want(made.journal.directory, control.RUN)):
        with pytest.raises(FactoryError, match="^RUN_DISCARDED$"):
            refused()
    assert control.want(made.journal.directory, control.DISCARDED).revision == 1  # asked twice, done once


def test_a_later_wish_is_not_overwritten(tmp_path: Path) -> None:
    first = control.want(tmp_path, control.RUN)
    control.want(tmp_path, control.STOP)
    assert control.want(tmp_path, control.NONE, only_if=first.revision).wanted == control.STOP


def test_a_damaged_wish_stops_the_run(tmp_path: Path) -> None:
    (tmp_path / "control.json").write_text('{"schema": "x"}', encoding="utf-8")
    with pytest.raises(FactoryError, match="^RUN_CONTROL_UNREADABLE$"):
        control.read(tmp_path)


def test_a_reason_once_given_stays(tmp_path: Path) -> None:
    check = control.stop_check(tmp_path)
    assert check() is None
    control.want(tmp_path, control.STOP)
    time.sleep(control._LOOK_SECONDS + 0.05)
    assert check() == control.STOP_REQUESTED
    control.want(tmp_path, control.RUN)
    assert check() == control.STOP_REQUESTED


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="only there an agent's processes can be contained")
def test_a_running_program_ends_soon_after_the_stop(tmp_path: Path) -> None:
    asked = threading.Event()
    threading.Timer(0.5, asked.set).start()
    begun = time.monotonic()
    with watching(lambda: "STOP_REQUESTED" if asked.is_set() else None):
        done = bounded([sys.executable, "-c", "import time; time.sleep(60)"], cwd=tmp_path, env=dict(os.environ),
                       data=b"", timeout=50, logs=tmp_path)
    assert (done.exit_code, done.stopped) == (None, "STOPPED") and time.monotonic() - begun < 20


def test_a_stop_before_the_process_was_ready_counts_for_work_that_the_page_asked_for(tmp_path: Path) -> None:
    control.want(tmp_path, control.RUN)
    control.want(tmp_path, control.STOP)
    assert control.stop_check(tmp_path, earlier=True)() == control.STOP_REQUESTED
    assert control.stop_check(tmp_path)() is None  # a person who types 'factory run' goes on after an old stop
