# SPDX-License-Identifier: AGPL-3.0-only
"""The copy of Python that the checks run with is compared with its own record before every run (Windows)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox import toolchain
from pados.dev_factory.sandbox.interpreter import Interpreter

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="only Windows makes a copy")


@pytest.fixture
def copies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    base, made = tmp_path / "base", []
    base.mkdir()
    (base / "python.exe").write_bytes(b"program")

    def copy(_base: Path, _prefix: Path, _packages: tuple[Path, ...], target: Path) -> None:
        (target / "DLLs").mkdir(parents=True)
        (target / "python.exe").write_bytes(b"program")
        (target / "DLLs" / "_ssl.pyd").write_bytes(b"library")
        made.append(target)

    monkeypatch.setattr(toolchain, "locate", lambda *_: Interpreter(base, base / "python.exe", base, ()))
    monkeypatch.setattr(toolchain, "_copy", copy)
    return made


@pytest.mark.parametrize("damage", [lambda path: path.write_bytes(b"lib"), lambda path: path.write_bytes(b""), lambda path: path.unlink(),
                                    lambda path: path.write_bytes(b"librarz")])
def test_a_damaged_copy_is_made_again(copies: list[Path], tmp_path: Path, damage: object) -> None:
    first = toolchain.prepare("python", tmp_path / "cache", project=())
    assert toolchain.prepare("python", tmp_path / "cache", project=()) == first and len(copies) == 1
    library = first.roots[0] / "DLLs" / "_ssl.pyd"
    damage(library)  # type: ignore[operator]
    assert toolchain.prepare("python", tmp_path / "cache", project=()) == first and len(copies) == 2
    assert library.read_bytes() == b"library"
    assert not list((tmp_path / "cache").glob("*.damaged"))


def test_a_damaged_copy_that_is_in_use_starts_nothing(copies: list[Path], tmp_path: Path) -> None:
    root = toolchain.prepare("python", tmp_path / "cache", project=()).roots[0]
    (root / "DLLs" / "planted.dll").write_bytes(b"other")
    with (root / "python.exe").open("rb"), pytest.raises(FactoryError, match="^TOOLCHAIN_DAMAGED$"):
        toolchain.prepare("python", tmp_path / "cache", project=())
