# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import functools

import pytest

from pados.execution.bounded_process import run_bounded
from pados.packs.ocr import engines


@pytest.fixture
def limits_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stand-in for Tesseract is a script that writes marks to a folder of the test. The Linux boundary refuses both, so the
    tests of the limits run it without; the boundary has tests of its own (``tests/security/test_linux_boundary.py``)."""
    def run(*args: object, **options: object) -> object:
        return run_bounded(*args, **{**options, "confined": False})  # type: ignore[arg-type]

    monkeypatch.setattr(engines, "run_bounded", functools.wraps(run_bounded)(run))
