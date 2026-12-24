# SPDX-License-Identifier: AGPL-3.0-only
"""Container profiles of interrupted runs. Real profiles under the pattern of PADOS; none of another name is touched."""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from uuid import uuid4

import pytest

from pados.dev_factory.sandbox import leftover

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows container profiles")
FOREIGN = "pados.other.0123456789ab"


@pytest.fixture
def name() -> Iterator[str]:
    from pados.dev_factory.sandbox import windows

    made = f"pados.test.{uuid4().hex[:12]}"
    windows.register(made)
    yield made
    windows.unregister(made)


def _clear(only: str, min_age: float) -> tuple[str, ...]:
    """Another run of these tests may be active, so only the profile of this test is ever deleted here."""
    from pados.dev_factory.sandbox import windows

    asked: list[str] = []

    def _mine(found: str) -> None:
        asked.append(found)
        if found == only:
            windows.unregister(found)

    leftover.clear(_mine, min_age=min_age)
    return tuple(asked)


def test_a_profile_that_nobody_holds_goes_after_a_day(name: str) -> None:
    assert name in leftover.registered()
    assert name not in _clear(name, leftover.MIN_AGE) and name in leftover.registered()
    assert name in _clear(name, -1) and name not in leftover.registered()


def test_a_held_profile_stays_and_a_killed_holder_does_not_hold_it(name: str) -> None:
    code = ("import sys\nfrom pados.dev_factory.sandbox import leftover\n"
            "with leftover.held(sys.argv[1]):\n    print('held', flush=True); sys.stdin.read()")
    with subprocess.Popen([sys.executable, "-c", code, name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as other:
        assert other.stdout is not None and other.stdout.readline().strip() == "held"
        assert leftover.in_use(name) and name not in _clear(name, -1)
        other.kill()
    assert not leftover.in_use(name) and name in _clear(name, -1)


@pytest.mark.parametrize("other", [FOREIGN, "pados.check.short", "pados.check." + "a" * 17, "xpados.test.0123456789ab", "Microsoft.App_8wekyb"])
def test_only_the_exact_pattern_of_pados_is_its_own(other: str) -> None:
    assert leftover.OWN.fullmatch(other) is None
    assert leftover.OWN.fullmatch("pados.factory.20261224-0123abcd") is not None
