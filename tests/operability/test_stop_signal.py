# SPDX-License-Identifier: AGPL-3.0-only
"""Running work ends when its owner says so, and only then."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from pados.operability.stop_signal import RUN_CANCELLED, StepStopped, raise_if_stopped, stop_reason, watching
from pados.worker import command
from pados.worker.schemas import CommandInvocation


def _command(monkeypatch: pytest.MonkeyPatch, program: str) -> None:
    monkeypatch.setitem(command.COMMANDS, "probe", command.CommandSpec(
        command_id="probe", executable="python", arguments=["-I", "-c", program], allowed_args=set(), timeout=30,
        risk_level="LOW"))


def _invoke(root: Path, seconds: int = 20) -> dict[str, object]:
    return command.run_registered_command(
        CommandInvocation(command_id="probe", working_directory=root, timeout_seconds=seconds), project_root=root)


def test_without_a_check_nothing_stops() -> None:
    assert stop_reason() is None
    raise_if_stopped()
    with watching(lambda: RUN_CANCELLED), pytest.raises(StepStopped, match=RUN_CANCELLED):
        raise_if_stopped()
    assert stop_reason() is None


def test_a_watched_command_gives_all_its_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _command(monkeypatch, "import sys,time; print('a', flush=True); time.sleep(.7); print('b'); sys.exit(3)")
    with watching(lambda: None):
        result = _invoke(tmp_path)
    assert (str(result["stdout"]).split(), result["exit_code"], result["status"]) == (["a", "b"], 3, "FAILED")


def test_a_watched_command_keeps_its_time_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _command(monkeypatch, "import time; time.sleep(60)")
    with watching(lambda: None):
        assert _invoke(tmp_path, 1)["status"] == "TIMED_OUT"


def test_a_cancelled_command_ends_at_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _command(monkeypatch, "import time; time.sleep(60)")
    began = time.monotonic()
    with watching(lambda: RUN_CANCELLED if time.monotonic() - began > 0.5 else None), pytest.raises(StepStopped):
        _invoke(tmp_path)
    assert time.monotonic() - began < 8
