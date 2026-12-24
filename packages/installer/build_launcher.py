# SPDX-License-Identifier: AGPL-3.0-only
"""Compile the start programs ``PADOS.exe`` and ``pados-run.exe`` (launcher/) with Microsoft Visual C++. They need nothing but
Windows: the C runtime is inside, and their own DLLs are looked for in System32 only.

    python packages/installer/build_launcher.py
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build_postgres import compiler_environment, visual_studio
from components import sha256_file
from icon import write_icon
from native_files import check_native_files

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "launcher"
OUTPUT = HERE / "build" / "launcher"
RECORD = "component.json"
PROGRAMS = {"PADOS.exe": ("WINDOWS", ()), "pados-run.exe": ("CONSOLE", ("/DCONSOLE_DOOR",))}
COMPILE = ("/nologo", "/utf-8", "/O2", "/W4", "/WX", "/MT", "/GS", "/guard:cf", "/sdl", "/DUNICODE", "/D_UNICODE", "/DWINVER=0x0A00",
           "/D_WIN32_WINNT=0x0A00")
LINK = ("/NOLOGO", "/WX", "/DYNAMICBASE", "/HIGHENTROPYVA", "/NXCOMPAT", "/GUARD:CF", "/CETCOMPAT", "/DEPENDENTLOADFLAG:0x800",
        "/MANIFEST:EMBED", "/MANIFESTUAC:level='asInvoker' uiAccess='false'")
LIBRARIES = ("kernel32.lib", "user32.lib", "shell32.lib", "bcrypt.lib", "advapi32.lib", "ntdll.lib")
RESOURCE = '1 ICON "pados.ico"\n'


def source_digest() -> str:
    index = hashlib.sha256()
    for path in (*sorted(SOURCE.iterdir()), Path(__file__).resolve(), HERE / "icon.py"):
        index.update(f"{path.name}\0".encode() + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return index.hexdigest()


def _run(command: list[str], work: Path, environment: dict[str, str]) -> None:
    program = shutil.which(command[0], path=environment["Path" if "Path" in environment else "PATH"])
    if program is None:
        raise SystemExit(f"LAUNCHER_NOT_BUILT: {command[0]} not found")
    done = subprocess.run([program, *command[1:]], cwd=work, env=environment, capture_output=True, text=True, errors="replace", check=False)
    if done.returncode != 0:
        raise SystemExit(f"LAUNCHER_NOT_BUILT {command[0]}\n{done.stdout[-3000:]}\n{done.stderr[-1000:]}")


def build(output: Path = OUTPUT) -> Path:
    environment = compiler_environment(visual_studio())
    with tempfile.TemporaryDirectory(prefix="pados-launcher-") as folder:
        work = Path(folder) / "source"  # the same relative names on every computer
        shutil.copytree(SOURCE, work)
        write_icon(work / "pados.ico")
        (work / "pados.rc").write_text(RESOURCE, encoding="ascii")
        _run(["rc.exe", "/nologo", "/fo", "pados.res", "pados.rc"], work, environment)
        made = Path(folder) / "made"
        made.mkdir()
        for name, (subsystem, defines) in PROGRAMS.items():
            _run(["cl.exe", *COMPILE, *defines, *sorted(path.name for path in SOURCE.glob("*.c")), "pados.res", f"/Fe:{name}", "/link", *LINK,
                  f"/SUBSYSTEM:{subsystem}", *LIBRARIES], work, environment)
            shutil.copyfile(work / name, made / name)
        shutil.rmtree(output, ignore_errors=True)
        output.mkdir(parents=True)
        for name in PROGRAMS:
            shutil.copyfile(made / name, output / name)
    record = {"schema": "pados.installer.launcher.v1", "source_sha256": source_digest(),
              "windows": sorted(check_native_files(output, ("",))), "files": {name: sha256_file(output / name) for name in PROGRAMS}}
    (output / RECORD).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return output


def current() -> Path:
    """The programs of this checkout; compiled when there are none or other ones."""
    try:
        record = json.loads((OUTPUT / RECORD).read_text(encoding="utf-8"))
        same = record["source_sha256"] == source_digest() and all(
            sha256_file(OUTPUT / name) == record["files"][name] for name in PROGRAMS)
    except (OSError, ValueError, KeyError):
        same = False
    return OUTPUT if same else build()


def windows_parts() -> set[str]:
    return set(json.loads((current() / RECORD).read_text(encoding="utf-8"))["windows"])


if __name__ == "__main__":
    sys.stdout.write(f"{build()}\n")
