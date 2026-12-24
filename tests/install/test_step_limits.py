# SPDX-License-Identifier: AGPL-3.0-only
"""A step that never ends is ended with everything it started, and the person gets an answer."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from pados.install import desktop

# A child that has a child of its own, which keeps the output open.
FAMILY = ("import subprocess, sys, time, pathlib; "
          "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); "
          "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); time.sleep(120)")


def _ends(pid: int) -> bool:
    """A process that was told to end can disappear between two looks at it, or be left for its new parent to collect."""
    deadline = time.monotonic() + 5  # it would live for two minutes
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.05)
    return False


def test_a_command_without_an_end_is_ended_with_its_children(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "_COMMAND_SECONDS", 5)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        desktop._output([sys.executable, "-c", FAMILY, str(tmp_path / "pid")], tmp_path, dict(os.environ))
    assert time.monotonic() - started < 60
    child = int((tmp_path / "pid").read_text())
    assert _ends(child)
