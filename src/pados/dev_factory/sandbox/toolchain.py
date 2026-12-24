# SPDX-License-Identifier: AGPL-3.0-only
"""The Python the checks run with.

On Windows the container cannot open an interpreter in the user's profile, and changing the access list of the user's
own installation is out of the question. The factory therefore keeps a merged, read-only copy: the base installation
plus the environment's packages. ``.pth`` files are left out: an editable install would point back at the real
repository. On Linux the original directories are mounted read-only at the same paths.

Neither the interpreter nor anything else of the project is started for this (``interpreter.py``).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox.base import Toolchain
from pados.dev_factory.sandbox.interpreter import leads_to_another_computer, locate

_ALL_CONTAINERS = "S-1-15-2-1"
# Since Python 3.12.4, mkdir(mode=0o700) on Windows writes an access list naming only the user account, which would lock
# the container out of its own temporary directories. Inside the container the directory is private anyway.
_SITE = """import os
_mkdir = os.mkdir
def mkdir(path, mode=0o777, *, dir_fd=None):
    return _mkdir(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)
os.mkdir = mkdir
"""
_FORMAT = "2"  # of the copy itself
_SKIP_BASE = ("site-packages", "__pycache__", "test", "tests", "idlelib", "turtledemo")
_REPARSE_POINT = 0x400  # symbolic links, junctions and the like


def readable_inside(directory: Path) -> None:
    """Let every sandbox read, and never write, an empty directory PADOS just created. On Linux a mount does that."""
    if sys.platform == "win32":
        from pados.dev_factory.sandbox.windows import admit

        admit(directory, _ALL_CONTAINERS, write=False)


def _facts(path: Path) -> os.stat_result:
    """Of the file behind a link, but never of one on another computer."""
    if leads_to_another_computer(path):
        raise FactoryError("PLAN_PYTHON_LINKS_OUTSIDE")
    return os.stat(path)


def _key(base: Path, prefix: Path, packages: tuple[Path, ...]) -> str:
    """Changes when the interpreter, the environment or any installed file or tool changes."""
    digest = hashlib.sha256(f"{_FORMAT}|{base}|{prefix}|{(base / 'python.exe').stat().st_mtime_ns}".encode())
    for root in (*packages, prefix / "Scripts"):
        if leads_to_another_computer(root):
            raise FactoryError("PLAN_PYTHON_LINKS_OUTSIDE")
        for folder, names, files in os.walk(root):
            names[:] = sorted(name for name in names if name != "__pycache__")
            for name in sorted(files):
                facts = _facts(Path(folder) / name)
                digest.update(f"{folder}|{name}|{facts.st_size}|{facts.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:24]


def _inside(roots: tuple[Path, ...], *patterns: str) -> Callable[[str, list[str]], set[str]]:
    """The names a copy leaves out. A link that leads out of the approved directories ends the copy: following it would
    put a file of the user where the checks can read it. (Hard links are how some installers store packages.)"""
    skip, allowed = shutil.ignore_patterns(*patterns), tuple(root.resolve() for root in roots)

    def ignore(folder: str, names: list[str]) -> set[str]:
        left_out = skip(folder, names)
        for name in names:
            if name not in left_out:
                _refuse_way_out(Path(folder) / name, allowed)
        return left_out

    return ignore


def _refuse_way_out(path: Path, allowed: tuple[Path, ...]) -> None:
    facts = os.lstat(path)
    if stat.S_ISLNK(facts.st_mode) or getattr(facts, "st_file_attributes", 0) & _REPARSE_POINT:
        if leads_to_another_computer(path):
            raise FactoryError("PLAN_PYTHON_LINKS_OUTSIDE")
        target = path.resolve()
        if not any(target.is_relative_to(root) for root in allowed):
            raise FactoryError("PLAN_PYTHON_LINKS_OUTSIDE")


def _copy(base: Path, prefix: Path, packages: tuple[Path, ...], target: Path) -> None:
    roots = (base, prefix)
    allowed = tuple(root.resolve() for root in roots)
    if not all(any(item.resolve().is_relative_to(root) for root in allowed) for item in packages):
        raise FactoryError("PLAN_PYTHON_LINKS_OUTSIDE")
    target.mkdir(parents=True)
    readable_inside(target)
    for item in base.iterdir():
        if item.is_file() and item.suffix.lower() in (".exe", ".dll"):
            _refuse_way_out(item, allowed)
            shutil.copyfile(item, target / item.name)
    for folder in ("DLLs", "Lib"):
        _refuse_way_out(base / folder, allowed)
        shutil.copytree(base / folder, target / folder, ignore=_inside(roots, *_SKIP_BASE), copy_function=shutil.copyfile)
    for root in packages:
        shutil.copytree(root, target / "Lib" / "site-packages", dirs_exist_ok=True, copy_function=shutil.copyfile,
                        ignore=_inside(roots, "__pycache__", "*.pth", "__editable__*"))
    if os.path.lexists(prefix / "Scripts"):  # native tools; launchers that name the original interpreter do not work inside
        _refuse_way_out(prefix / "Scripts", allowed)
        shutil.copytree(prefix / "Scripts", target / "Scripts", ignore=_inside(roots), copy_function=shutil.copyfile)
    (target / "Lib" / "sitecustomize.py").write_text(_SITE, encoding="utf-8")


def prepare(python: str, cache: Path, *, project: Sequence[Path]) -> Toolchain:
    """``project``: the folders whose content the project controls. An interpreter from there is refused."""
    found = locate(python, project)
    base, prefix, packages = found.base, found.prefix, found.packages
    if any(Path.home().resolve().is_relative_to(root.resolve()) for root in (prefix, base)):
        raise FactoryError("PLAN_PYTHON_EXPOSES_USER_FILES")  # its whole directory is mounted into the sandbox
    if sys.platform != "win32":
        return Toolchain(python, tuple(dict.fromkeys((prefix, base, base.resolve()))), str(found.program))
    target = cache / _key(base, prefix, packages)
    if not target.is_dir():
        building = target.with_name(f"{target.name}.{os.getpid()}.building")
        shutil.rmtree(building, ignore_errors=True)
        _copy(base, prefix, packages, building)
        try:
            building.rename(target)
        except OSError:
            if not target.is_dir():
                raise FactoryError("TOOLCHAIN_NOT_PREPARED") from None
    return Toolchain(str(target / "python.exe"), (target,), str(target / "python.exe"))
