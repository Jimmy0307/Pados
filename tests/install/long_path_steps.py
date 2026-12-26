# SPDX-License-Identifier: AGPL-3.0-only
"""The steps of ``test_carried_long_paths``, run by a Python that has no long paths, as on a computer with the default of Windows."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pados.identity import private_folders
from pados.install import carried_data, desktop_data, moved_home
from tests.install.memory_keys import use_memory

_FOLDER, _FILE = "f" * 120, "g" * 120


def _raw(path: Path) -> str:
    return f"\\\\?\\{path}"  # written here once more, so that the product does not check itself


def _make(home: Path, outside: Path) -> tuple[list[Path], list[Path]]:
    """Files that stay and files that go aside. In each place one folder of over 247 and one file of over 259 characters."""
    stay = [home / "data" / "workspace" / "p" / _FOLDER / _FOLDER / _FILE, home / "data" / "artifacts" / _FOLDER / _FILE]
    go = [home / "cache" / _FOLDER / _FOLDER / _FILE]
    for path in (*stay, *go):
        os.makedirs(_raw(path.parent))
        with open(_raw(path), "wb") as file:
            file.write(b"mine")
    subprocess.run(["icacls", _raw(stay[0]), "/grant", "*S-1-1-0:F"], check=True, capture_output=True)
    short = home / "link"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(short), str(outside)], check=True, capture_output=True)
    os.rename(_raw(short), _raw(stay[0].parent / "link"))
    return stay, go


def _ends_at_259(path: Path) -> bool:
    try:
        path.read_bytes()
    except FileNotFoundError:
        return os.path.exists(_raw(path))
    return False


def _read(path: Path) -> bool:
    with open(_raw(path), "rb") as file:
        return file.read() == b"mine"


def _every(home: Path) -> list[Path]:
    return [Path(folder.removeprefix("\\\\?\\")) / name for folder, folders, names in os.walk(_raw(home)) for name in (*folders, *names)
            if not os.path.isjunction(os.path.join(folder, name))]


def main(root: Path, outside: Path) -> dict[str, object]:
    home = root / moved_home.FOLDER
    stay, go = _make(home, outside)
    subprocess.run(["icacls", str(home), "/grant", "*S-1-1-0:(OI)(CI)R"], check=True, capture_output=True)  # as a copy at an open place
    assert all(";;;WD)" in private_folders.access_list(path) for path in (*stay, *go))
    said: dict[str, object] = {"plain_paths_end_at_259": all(_ends_at_259(path) for path in (*stay, *go))}
    carried_data.take_over(root, home)
    (aside,) = home.glob("before-*")
    link = stay[0].parent.relative_to(home) / "link"
    said["looked_at"] = (moved_home.notice(home) or {}).get("projects") == ["p"]
    said["stayed"] = all(_read(path) for path in stay)
    said["put_aside"] = all(_read(aside / path.relative_to(home)) for path in go) and os.path.isjunction(_raw(aside / link)) \
        and not os.path.lexists(_raw(home / link))
    own = [path for path in _every(home) if re.search(r";;;WD\)|\((?:A|D);(?![^;]*ID)", private_folders.access_list(path))]
    said["rights"] = [path.name for path in own]
    there = root.rename(root.with_name("again"))
    home = there / moved_home.FOLDER
    carried_data.take_over(there, home)
    said["second_move"] = all(_read(home / path.relative_to(root / moved_home.FOLDER)) for path in stay)
    said["left"] = desktop_data.delete(home)
    said["outside"] = (outside / "file.txt").read_text(encoding="utf-8")
    return said


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        use_memory(patch)
        result = main(Path(sys.argv[1]), Path(sys.argv[2]))
    sys.stdout.write(json.dumps(result))
