# SPDX-License-Identifier: AGPL-3.0-only
"""Where a Python installation and an environment are, read from their files.

The interpreter is never asked. Starting it, even isolated (``-I``), runs ``site``, and with it every ``.pth`` file and
``sitecustomize.py`` of the environment: code of the project, outside the sandbox. ``pyvenv.cfg`` belongs to the project as
well, so what it says is only a claim: ``home`` counts when it is an installation of Python that does not lie in the project.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pados.dev_factory.plan import FactoryError
from pados.operability.host_program import lies_in

_CONFIG_MAX = 64 * 1024
_VERSION = re.compile(r"3\.\d{1,2}(?=\D|$)")
_SHARE = re.compile(r"[\\/]{2}")  # a share, or a device path whose target cannot be compared with the project's folders
_DRIVE = re.compile(r"[\\/]{2}\?[\\/][a-z]:[\\/]", re.IGNORECASE)  # how Windows itself writes the target of a local link
_STORE = "windowsapps"  # what is in this folder are packages of the Microsoft Store: neither to be read nor to be copied


class NoInstallation(FactoryError):
    def __init__(self) -> None:
        super().__init__("PLAN_PYTHON_UNUSABLE")


class FromTheStore(FactoryError):
    def __init__(self) -> None:
        super().__init__("PLAN_PYTHON_FROM_THE_STORE")


@dataclass(frozen=True)
class Interpreter:
    base: Path  # the installation
    program: Path  # its own interpreter
    prefix: Path  # the environment, or the installation
    packages: tuple[Path, ...]


def leads_to_another_computer(path: Path) -> bool:
    """Whether a link names a share or a device. Following it could sign this account in there."""
    try:
        target = os.readlink(path)
        return bool(_SHARE.match(target)) and not _DRIVE.match(target)
    except OSError:  # no link
        return False


def _local(text: str) -> Path:
    path = Path(text)
    if not text or "\0" in text or _SHARE.match(text) or not path.is_absolute():
        raise NoInstallation
    if any(leads_to_another_computer(item) for item in (*reversed(path.parents), path)):
        raise NoInstallation
    if sys.platform == "win32" and _STORE in (part.lower() for part in path.parts):
        raise FromTheStore
    return path


def _is_file(path: Path) -> bool:
    """Its links are looked at first."""
    return _local(str(path)).is_file()


def _config(python: Path) -> tuple[Path, dict[str, str]] | None:
    """The environment a program belongs to, by the two places Python itself looks at."""
    for folder in (python.parent, python.parent.parent):
        place = folder / "pyvenv.cfg"
        if _is_file(place):
            if place.stat().st_size > _CONFIG_MAX:
                raise NoInstallation
            pairs = (line.partition("=") for line in place.read_text(encoding="utf-8").splitlines())
            return folder, {key.strip().lower(): value.strip() for key, found, value in pairs if found}
    return None


def _installation(home: Path, version: str) -> tuple[Path, Path]:
    """The installation whose programs are in ``home``, and its interpreter."""
    if sys.platform == "win32":
        base, names, libraries = home, ["python.exe"], [home / "Lib"]
    else:
        base = home.parent
        found = _VERSION.match(version)
        names = [*([f"python{found[0]}"] if found else []), "python3", "python"]
        libraries = [base / "lib" / f"python{found[0]}"] if found else sorted(base.glob("lib/python3.*"))
    program = next((home / name for name in names if _is_file(home / name)), None)
    if program is None or not any(_is_file(library / "os.py") for library in libraries):
        raise NoInstallation
    return base, program


def _packages(prefix: Path) -> tuple[Path, ...]:
    if sys.platform == "win32":
        _local(str(prefix / "Lib" / "site-packages"))
    patterns = ("Lib/site-packages",) if sys.platform == "win32" else ("lib/python3.*/site-packages", "lib64/python3.*/site-packages")
    return tuple(place for pattern in patterns for place in sorted(prefix.glob(pattern)))


def locate(python: str, project: Sequence[Path]) -> Interpreter:
    """``project``: the folders whose content the project controls. Refused when the interpreter itself comes from there."""
    try:
        asked = _local(python)
        if not asked.is_file():
            raise NoInstallation
        environment = _config(asked)
        if environment is None:
            real = asked if sys.platform == "win32" else asked.resolve()
            prefix, home, version = None, real.parent, real.name.removeprefix("python")
        else:
            prefix, values = environment
            home, version = _local(values.get("home", "")), values.get("version", values.get("version_info", ""))
        base, program = _installation(home, version)
        if _config(program) is not None:
            raise NoInstallation  # an environment of an environment: its own claim would decide
        if any(lies_in(place, project) for place in (home, base, program)) or any(
                lies_in(item, (prefix or base, base)) for item in project):
            raise FactoryError("PLAN_PYTHON_IN_THE_PROJECT")
        return Interpreter(base, program, prefix or base, _packages(prefix or base))
    except (OSError, ValueError):
        raise NoInstallation from None
