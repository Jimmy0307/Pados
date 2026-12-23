# SPDX-License-Identifier: AGPL-3.0-only
"""These tests have no database. Unless a test says otherwise, no project is registered for its repository."""
from __future__ import annotations

import pytest

from pados.dev_factory import project_level


@pytest.fixture(autouse=True)
def no_registered_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_level, "read_projects", lambda _settings: ())
