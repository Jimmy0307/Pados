# SPDX-License-Identifier: AGPL-3.0-only
"""What the launcher and the uninstaller do with ``PADOS_HOME`` itself."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from pados.install import credentials
from pados.install.home import LAYOUT, config_file
from pados.install.update_safety import FOLDER as BACKUPS

_OURS = (*LAYOUT, BACKUPS)


class NotAPadosHome(ValueError):
    code = "NOT_A_PADOS_HOME"


def stop_file(home: Path) -> Path:
    return home / "state" / "desktop.stop"


def ask_pages_to_end(home: Path) -> None:
    """A launcher that still shows its page would keep files of the program folder open."""
    if (home / "state").is_dir():
        stop_file(home).write_text("stop", encoding="ascii")


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def delete(home: Path) -> list[str]:
    """Delete the data of this installation and its entries in the credential store. Only folders that PADOS makes, and
    only where a PADOS configuration is; a link is removed, never what it points to. Returns what stayed."""
    if not home.exists():
        return []
    if _is_link(home) or not (config_file(home).is_file() or (home / "data" / "postgres").is_dir()):
        raise NotAPadosHome(NotAPadosHome.code)
    store = credentials.store_for(home)
    for name in store.names():
        store.remove(name)
    for name in _OURS:
        folder = home / name
        if _is_link(folder):
            os.rmdir(folder) if folder.is_junction() else folder.unlink()
        elif folder.is_dir():
            shutil.rmtree(folder)
    left = sorted(path.name for path in home.iterdir())
    if not left:
        home.rmdir()
    return left
