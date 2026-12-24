# SPDX-License-Identifier: AGPL-3.0-only
"""Proof that PADOS works on a computer that has only Windows: which files its processes have loaded, and from where."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import psutil
from native_files import NATIVE, read_native
from processes import long_path, running

# Programs install these into System32; a new Windows has none of them. (msvcp_win.dll and msvcp110_win.dll are parts of Windows.)
REDISTRIBUTABLE = re.compile(r"(?!.*_win\.dll)(msvcp1|vcruntime1|concrt1|vcomp1|vccorlib1|mfc1|python\d)")

# Everything native in the runtime, loaded by the installed Python itself; the server loads most of it only when it needs it.
LOAD_ALL = """
import ctypes, importlib, importlib.util, json, pathlib, sys
import greenlet, sqlalchemy, psycopg, psutil
site = pathlib.Path(sys.base_prefix)
failed = []
for path in sorted([*site.glob("DLLs/*.pyd"), *site.glob("Lib/site-packages/**/*.pyd")]):
    below = path.relative_to(site / ("DLLs" if path.parent.name == "DLLs" else "Lib/site-packages"))
    name = ".".join((*below.parts[:-1], below.name.split(".")[0]))
    try:
        if "tests" in below.parts:  # the package around it needs test tools that are not shipped; the file itself is what counts
            spec = importlib.util.spec_from_file_location(name, path)
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
        else:
            importlib.import_module(name)
    except ImportError as error:
        failed.append(f"{name}: {error}")
for name in ("msvcp140.dll", "msvcp140_1.dll"):
    ctypes.WinDLL(name)
print(json.dumps({"failed": failed, "loaded": sorted({item.path for item in psutil.Process().memory_maps()})}))
"""


class ForeignModule(ValueError):
    pass


def _where(path: str, roots: tuple[Path, ...], windows: Path) -> str:
    item = Path(path)
    if any(item.is_relative_to(root) for root in roots):
        return "pados"
    return "windows" if item.is_relative_to(windows) else "elsewhere"


def virus_scanners() -> frozenset[str]:
    """The files of the virus scanners that Windows itself loads into programs (AMSI). Only an administrator can write this list, and a
    standard account cannot look into the programs of other accounts, so there the list is the only witness."""
    if sys.platform != "win32":
        return frozenset()
    import winreg

    machine, found = winreg.HKEY_LOCAL_MACHINE, set()
    with contextlib.suppress(OSError), winreg.OpenKey(machine, r"SOFTWARE\Microsoft\AMSI\Providers") as providers:
        for index in range(winreg.QueryInfoKey(providers)[0]):
            with contextlib.suppress(OSError):
                name = winreg.EnumKey(providers, index)
                with winreg.OpenKey(machine, rf"SOFTWARE\Classes\CLSID\{name}\InprocServer32") as server:
                    served = str(winreg.QueryValueEx(server, "")[0])
                found.add(os.path.normpath(os.path.expandvars(served.strip('"'))).casefold())
    return frozenset(found)


def _pushed_in(path: str, needed: frozenset[str], roots: tuple[Path, ...]) -> bool:
    """Drivers (sound, screen recorders) and virus scanners load a DLL of their own into every program of the computer. Such a file is
    none that PADOS asks for, and programs that are not PADOS have it, too. It is reported, not hidden."""
    if Path(path).name.lower() in needed:
        return False
    if os.path.normpath(path).casefold() in virus_scanners():
        return True
    for process, _, exe in running():
        if not exe or any(Path(exe).is_relative_to(root) for root in roots):
            continue
        with contextlib.suppress(psutil.Error, OSError):
            if any(item.path.casefold() == path.casefold() for item in process.memory_maps()):
                return True
    return False


def needed_names(program: Path) -> frozenset[str]:
    """Every native file of PADOS and every DLL that one of them names."""
    files = [path for path in program.rglob("*") if path.suffix.lower() in NATIVE and path.is_file()]
    return frozenset({path.name.lower() for path in files} | {name.lower() for path in files for name in read_native(path).imports})


def judge(loaded: list[str], roots: tuple[Path, ...], windows: Path, needed: frozenset[str]) -> dict[str, Any]:
    """Every native file is ours or a part of Windows. Parts of the C++ runtime must be ours even when Windows has them."""
    counts, pushed = {"pados": 0, "windows": 0}, set()
    for path in loaded:
        name = Path(path).name.lower()
        if not name.endswith(NATIVE):
            continue
        where = _where(path, roots, windows)
        if where == "windows" and REDISTRIBUTABLE.match(name):
            raise ForeignModule(f"{path} is loaded")
        if where != "elsewhere":
            counts[where] += 1
        elif _pushed_in(path, needed, roots):
            pushed.add(name)
        else:
            raise ForeignModule(f"{path} is loaded")
    return {**counts, "pushed_in_by_other_software": sorted(pushed)}


def of_running(run: Any, windows: Path) -> dict[str, Any]:
    roots, found, needed = (run.program, run.home), {}, needed_names(run.program)
    for process, program, path in running():
        if run.app_id.casefold() not in path.casefold():
            continue
        try:
            loaded = [long_path(item.path) for item in process.memory_maps()]
        except psutil.Error:
            continue  # it ended in this moment
        found[program] = judge([path, *loaded], roots, windows, needed)
    if not {"python.exe", "postgres.exe"} <= set(found):
        raise ForeignModule(f"not all of PADOS runs: {sorted(found)}")
    return found


def of_everything(run: Any, windows: Path) -> dict[str, Any]:
    python = run.program / "package" / "runtime" / "python" / "python.exe"
    done = run.call([str(python), "-I", "-B", "-c", LOAD_ALL], 300)
    if done.returncode != 0:
        raise ForeignModule(f"a module does not load: {done.stderr[-800:]!r}")
    answer = json.loads(done.stdout)
    if answer["failed"]:
        raise ForeignModule(f"modules do not load: {answer['failed']}")
    return judge(answer["loaded"], (run.program,), windows, needed_names(run.program))
