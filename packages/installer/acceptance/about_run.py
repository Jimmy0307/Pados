# SPDX-License-Identifier: AGPL-3.0-only
"""What a run was, so that the evidence alone shows it: when it began, and what its folders are like. The path itself is not written,
because it can name a person."""
from __future__ import annotations

import datetime as dt
import json
import os
import tarfile
import unicodedata
from pathlib import Path
from typing import Any

import build_installer
import psutil


def kinds_of_letters(text: str) -> list[str]:
    """Such as ``["CJK", "LATIN", "blank"]``: the first word of the Unicode name of every letter."""
    found = {"blank" if letter.isspace() else unicodedata.name(letter, "UNKNOWN").split()[0] for letter in text if letter.isalpha() or letter.isspace()}
    return sorted(found)


def folder(path: Path) -> dict[str, Any]:
    return {"characters": len(str(path)), "letters": kinds_of_letters(str(path))}


def longest_home(packages: Path) -> int:
    """How long the setup lets the data folder be, from the names in the package of the runtime."""
    top, inner, version = "package/runtime/", 0, ""
    with tarfile.open(next(packages.glob("pados-ai-runtime-win32-x64-[0-9]*.tgz"))) as archive:
        for member in archive:
            if member.name == "package/package.json" and (file := archive.extractfile(member)) is not None:
                version = json.load(file)["version"]
            elif member.isfile() and member.name.startswith(top):
                inner = max(inner, len(member.name) - len(top))
    return build_installer.longest_home(version, inner)


def refuse_too_long(home: Path, packages: Path) -> None:
    """At the start: the setup would refuse this folder, and rightly, only some steps later."""
    most = longest_home(packages)
    if len(str(home)) > most:
        raise SystemExit(f"WORK_FOLDER_TOO_LONG: the data folder would have {len(str(home))} characters, and the setup allows {most}")


def end_of_the_setup_log(folder: Path | None = None, lines: int = 8) -> str:
    """Why the last setups refused. They write it without a window, too."""
    log = (folder or Path(os.environ["TEMP"])) / "PADOS-setup.log"
    try:
        return "\n".join(log.read_text(encoding="utf-16", errors="replace").splitlines()[-lines:])
    except (OSError, UnicodeError) as error:
        return f"no log: {type(error).__name__}"


def began() -> str:
    """When Windows started this program, in UTC with milliseconds: three runs can be compared by it."""
    return dt.datetime.fromtimestamp(psutil.Process().create_time(), dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
