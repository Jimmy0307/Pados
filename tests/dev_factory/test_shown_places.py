# SPDX-License-Identifier: AGPL-3.0-only
"""Folders of this computer in text of a program, also in the spelling of a URI."""
from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath

import pytest

from pados.dev_factory.shown import without_places

HOME = PureWindowsPath("C:/People/J Doe 王")


@pytest.mark.parametrize("text", [
    HOME.as_uri(), HOME.as_uri().replace("C:", "C%3A"), HOME.as_uri().replace("C:", "c%3a").lower(), HOME.as_uri().upper(), str(HOME), HOME.as_posix(),
    str(HOME).replace("\\", "\\\\"), "C%3A%5CPeople%5CJ%20Doe%20%E7%8E%8B", "file:///c%3A/People/J Doe %e7%8e%8b"])
def test_every_spelling_of_a_folder_is_hidden(text: str) -> None:
    shown = without_places(f"see {text}/x.py", {HOME: "<home>"})
    assert "<home>/x.py" in shown and "Doe" not in shown and "DOE" not in shown and "%E7" not in shown.upper()


def test_a_folder_of_linux_and_text_that_is_no_folder() -> None:
    home = PurePosixPath("/people/j doe")
    assert without_places("file:///people/j%20doe/a.py", {home: "<home>"}) == "file://<home>/a.py"
    assert without_places("100% of /people/other", {home: "<home>"}) == "100% of /people/other"
