# SPDX-License-Identifier: AGPL-3.0-only
"""A small program folder with the real start programs and stand-ins for Python and Node, for tests on Windows."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "packages" / "installer"
SOURCE = Path(__file__).parent / "stand_in"
WINDOWS = Path(os.environ.get("SystemRoot", "C:/Windows"))
FOLDERS = ("node", "cli", "package", "postgres")
PYTHON = "package/runtime/python"
CLEAN = {"SystemRoot": str(WINDOWS), "PATH": str(WINDOWS / "System32"), "TEMP": os.environ.get("TEMP", ""), "TMP": os.environ.get("TMP", "")}


def module(name: str) -> ModuleType:
    folders = [str(INSTALLER), str(INSTALLER / "acceptance")]
    sys.path[:0] = folders
    try:
        return __import__(name)
    finally:
        for folder in folders:
            sys.path.remove(folder)


def can_build() -> bool:
    return sys.platform == "win32" and module("build_postgres").VSWHERE.is_file()


# In a window that a test makes on purpose, this name tells whoever sits there that nothing is wrong.
HARMLESS = "PADOS-TEST-harmless-this-window-closes-by-itself.dll"


def compile_stand_in(target: Path, library: str = "part.dll") -> Path:
    """``program.exe`` and the DLL that it needs."""
    builder, postgres = module("build_launcher"), module("build_postgres")
    shutil.copytree(SOURCE, target)
    environment = postgres.compiler_environment(postgres.visual_studio())
    builder._run(["cl.exe", "/nologo", "/MT", "/O2", "/LD", "part.c", f"/Fe:{library}"], target, environment)
    builder._run(["cl.exe", "/nologo", "/MT", "/O2", "/D_CRT_SECURE_NO_WARNINGS", "program.c",
                  Path(library).with_suffix(".lib").name], target, environment)
    return target


def make_stage(stage: Path, stand_in: Path, version: str = "1.0.0") -> Path:
    for name in FOLDERS:
        (stage / name).mkdir(parents=True)
        (stage / name / "version.txt").write_text(version, encoding="ascii")
    python = stage / PYTHON
    python.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe"):
        shutil.copyfile(stand_in / "program.exe", python / name)
    shutil.copyfile(stand_in / "program.exe", stage / "node" / "node.exe")
    for folder in (python, stage / "node"):
        shutil.copyfile(stand_in / "part.dll", folder / "part.dll")
    (stage / "cli" / "bin").mkdir()
    (stage / "cli" / "bin" / "pados.js").write_text("//", encoding="ascii")
    (stage / "LICENSE").write_text("x", encoding="ascii")
    module("build_installer").write_icon(stage / "pados.ico")
    module("build_installer").seal(stage)
    return stage


def run(program: Path, *arguments: str, seconds: float = 60, **more: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([str(program), *arguments], env={**CLEAN, **more}, stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=seconds, check=False)


def run_past_limit(program: Path, command: str, lines: int, **more: str) -> tuple[subprocess.CompletedProcess[bytes], int]:
    """Runs into ``--limit``, but only after the stand-in has said everything: a machine that was too slow for that gets twice the time.
    Returns the limit, too."""
    for limit in (2, 4, 8, 16, 32, 64):
        done = run(program, "--limit", str(limit), command, seconds=limit + 60, **more)
        if len(done.stdout.splitlines()) >= lines:
            return done, limit
        for pid in done.stdout.split()[:1]:  # it was not ended when the server was up already
            subprocess.run([str(WINDOWS / "System32" / "taskkill.exe"), "/F", "/PID", pid.decode()], capture_output=True, check=False)
    raise AssertionError(f"the stand-in said {done.stdout!r} in {limit} s")
