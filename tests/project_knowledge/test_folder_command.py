# SPDX-License-Identifier: AGPL-3.0-only
"""Which files ``pados knowledge import-folder`` takes on Windows, where a junction needs no privilege to be made."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from pados.cli.knowledge import found_files


@pytest.mark.skipif(os.name != "nt", reason="junctions exist on Windows only")
def test_junctions_are_not_followed(tmp_path: Path) -> None:
    import _winapi  # noqa: PLC0415 - Windows only

    root, outside = tmp_path / "Papers", tmp_path / "private"
    (root / "sub").mkdir(parents=True)
    outside.mkdir()
    (outside / "secret.md").write_text("secret", encoding="utf-8")
    (root / "sub" / "a.md").write_text("a", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(root / "sub" / "junction"))
    _winapi.CreateJunction(str(root), str(root / "loop"))
    assert (root / "sub" / "junction" / "secret.md").is_file() and (root / "loop" / "sub" / "a.md").is_file()
    assert set(found_files(root)) == {"sub/a.md"}
