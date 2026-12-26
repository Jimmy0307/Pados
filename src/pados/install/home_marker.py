# SPDX-License-Identifier: AGPL-3.0-only
"""``PADOS_HOME/pados-home.json``: PADOS made this data folder, in a place where nothing was before.

Only such a folder may be deleted by the uninstaller. ``packages/cli/lib/home.js`` writes the same file. It also names the
program folders that use the data, so that removing one of two installations does not take the data of the other.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from pados.install.config_edit import write_text
from pados.install.home import config_file

MARKER = "pados-home.json"
SCHEMA = "pados.home.v1"
UNFINISHED = Path("state") / "setup-unfinished"  # until PADOS ran once (packages/cli/lib/commands/lifecycle.js)

MODELS = "models"  # local models may lie here before PADOS is installed (default_model_root); they are never deleted
_TRIES = 8


class HomeNotEmpty(ValueError):
    code = "HOME_NOT_EMPTY"


def _text(path: Path) -> str:
    """Windows can refuse a file for a moment while another start of PADOS puts a new one in its place."""
    for attempt in range(_TRIES):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == _TRIES - 1:
                raise
            time.sleep(0.02 * (attempt + 1))
    raise AssertionError


def read(home: Path) -> dict[str, Any] | None:
    try:
        document = json.loads(_text(home / MARKER))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) and document.get("schema") == SCHEMA else None


def claim(home: Path) -> None:
    """For the first setup: take an empty or a new folder. A folder with files of somebody is refused."""
    if read(home) is not None or config_file(home).is_file():
        return
    if home.is_dir() and any(path.name.casefold() != MODELS for path in home.iterdir()):
        raise HomeNotEmpty(HomeNotEmpty.code)
    (home / "state").mkdir(parents=True)
    (home / UNFINISHED).write_text("", encoding="ascii")
    write_text(home / MARKER, json.dumps({"schema": SCHEMA, "programs": []}) + "\n")


def setup_unfinished(home: Path) -> bool:
    return (home / UNFINISHED).is_file()


def _same(first: str | Path, second: str | Path) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def programs(home: Path) -> list[str]:
    return [str(item) for item in (read(home) or {}).get("programs") or []]


def register(home: Path, program: Path) -> None:
    marker, known = read(home), programs(home)
    if marker is not None and not any(_same(item, program) for item in known):
        write_text(home / MARKER, json.dumps({**marker, "programs": [*known, str(program)]}) + "\n")


def others(home: Path, program: Path) -> list[Path]:
    """The other program folders that ever used this data."""
    return [Path(item) for item in programs(home) if not _same(item, program)]
