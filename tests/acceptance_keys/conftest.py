# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from pados.acceptance_keys import origins
from tests.acceptance_keys.key_support import Desk, open_desk
from tests.identity.conftest import make_harness  # noqa: F401
from tests.identity.identity_support import Harness


@pytest.fixture
def desk(make_harness: Callable[..., Harness], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:  # noqa: F811
    monkeypatch.setattr(origins, "_OURS", {8088: True})  # whatever runs on this computer's port 8088 is not part of the test
    return open_desk(make_harness(), tmp_path)
