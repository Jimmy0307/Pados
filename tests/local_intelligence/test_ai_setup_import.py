# SPDX-License-Identifier: AGPL-3.0-only
"""The server and the command line can each be loaded first. The guided setup joins modules of both, so an import in a circle
would stop ``pados serve`` while every test that loaded the command line before still passed."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "src"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@pytest.mark.parametrize("module", ["pados.api.app", "pados.cli.main", "pados.cli.ai_setup.cli", "pados.model_measurements.service"])
def test_a_module_can_be_the_first_one_that_is_loaded(module: str) -> None:
    done = subprocess.run([sys.executable, "-c", f"import {module}"], capture_output=True, text=True, timeout=120, check=False,
                          creationflags=HIDDEN, env={**os.environ, "PYTHONPATH": str(SOURCE)})
    assert done.returncode == 0, done.stderr[-800:]
