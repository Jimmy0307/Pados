# SPDX-License-Identifier: AGPL-3.0-only
"""The same process keeps its start, whatever the clock of the computer does."""
from __future__ import annotations

import itertools
import os
import subprocess
import sys
from collections.abc import Iterator

import psutil
import pytest

from pados.runtime_plane import process_start as subject


@pytest.fixture
def child() -> Iterator[psutil.Process]:
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        yield psutil.Process(process.pid)
    finally:
        process.kill()
        process.wait(10)


def test_a_process_is_known_again_and_another_start_is_another_program(child: psutil.Process) -> None:
    started = subject.process_start(child)
    found = subject.same_process(child.pid, started)
    assert found is not None and found.pid == child.pid
    assert subject.same_process(child.pid, started - 60) is None


def test_a_process_that_ended_is_gone_and_one_that_cannot_be_read_is_not(
        child: psutil.Process, monkeypatch: pytest.MonkeyPatch) -> None:
    started = subject.process_start(child)

    def refused(_process: psutil.Process) -> float:
        raise psutil.AccessDenied(child.pid)

    with monkeypatch.context() as patch:
        patch.setattr(subject, "process_start", refused)
        with pytest.raises(psutil.AccessDenied):
            subject.same_process(child.pid, started)
        assert subject.start_or_none(child) is None
    child.kill()
    child.wait(10)
    assert subject.same_process(child.pid, started) is None


def test_the_name_of_a_program_cannot_move_its_start() -> None:
    after = b" ".join(str(number).encode() for number in range(4, 53))
    assert subject.ticks_in(b"77 (odd) 1 2 (name) S " + after) == 22


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux works the creation time out from the clock")
def test_a_corrected_clock_does_not_make_a_program_another_one(child: psutil.Process, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = itertools.count(1_798_000_000, 2)
    monkeypatch.setattr("psutil._pslinux.boot_time", lambda: float(next(clock)))
    assert psutil.Process(child.pid).create_time() != psutil.Process(child.pid).create_time()  # what PADOS relied on
    started = subject.process_start(child)
    assert subject.same_process(child.pid, started) is not None
    assert abs(subject.process_start(psutil.Process(os.getpid())) - started) < 3600  # both of the same boot
