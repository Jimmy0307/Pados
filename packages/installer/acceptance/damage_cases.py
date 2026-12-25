# SPDX-License-Identifier: AGPL-3.0-only
"""Damaged files at every moment and through every door, on the throwaway installation of the acceptance run. The guard for error
windows (error_windows.py) runs all the time. ``run`` is the ``Run`` of run.py."""
from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import digest_chain
from held_files import change

WINDOWS = Path(os.environ.get("SystemRoot", "C:/Windows"))
PYTHON = "package/runtime/python"
FILES = (f"{PYTHON}/python312.dll", f"{PYTHON}/python.exe", f"{PYTHON}/DLLs/_ssl.pyd", f"{PYTHON}/vcruntime140.dll", "node/node.exe")
DAMAGED = 40


class DamageCaseFailed(ValueError):
    pass


def check(condition: object, text: str) -> None:
    if not condition:
        raise DamageCaseFailed(text)


def cut(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:1000])


def empty(path: Path) -> None:
    path.write_bytes(b"")


def flip_one_byte(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)


def other_machine(path: Path) -> None:
    shutil.copyfile(WINDOWS / "SysWOW64" / ("version.dll" if path.suffix != ".exe" else "whoami.exe"), path)


def missing(path: Path) -> None:
    path.unlink()


KINDS: dict[str, tuple[Callable[[Path], None], str]] = {
    "cut": (cut, "FILE_WRONG_SIZE"), "empty": (empty, "FILE_WRONG_SIZE"), "one byte changed": (flip_one_byte, "FILE_CHANGED"),
    "32-bit": (other_machine, "FILE_NOT_64_BIT"), "missing": (missing, "FILE_MISSING")}


def _sound(run: Any) -> bool:
    return bool(run.launcher("check").returncode == 0)


def refused(run: Any, name: str, code: str) -> None:
    """The sign-in entry, the PADOS terminal and the Start menu entry, all without a window."""
    entry = run.call([str(run.program / "PADOS.exe"), "start", "--quiet"], 120)
    check(entry.returncode == DAMAGED, f"{name} {code}: PADOS.exe gives {entry.returncode}")
    for done in (run.call([str(run.program / "pados.cmd"), "status", "--json"], 120), run.launcher("stop", "--json")):
        check(done.returncode == DAMAGED, f"{name} {code}: exit {done.returncode}")
        answer = json.loads(done.stdout)
        check(answer["code"] == code and answer["file"] == name.replace("/", "\\"), f"{name} {code}: {answer}")


def _each_kind_in_each_file(run: Any) -> dict[str, Any]:
    for name in FILES:
        path = run.program / name
        whole = change(run, path, Path.read_bytes)
        for damage, code in KINDS.values():
            change(run, path, damage)
            refused(run, name, code)
            change(run, path, lambda file, content=whole: file.write_bytes(content))
    check(_sound(run), "the installation is as before")
    return {"files": list(FILES), "kinds": list(KINDS), "doors": ["PADOS.exe", "pados.cmd", "pados-run.exe"]}


def every_kind(run: Any) -> dict[str, Any]:
    """Five files, five kinds of damage, three doors: nothing starts, the file is named, no window appears."""
    projects = run.browser.projects()
    run.desktop("stop")
    facts = _each_kind_in_each_file(run)
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects, "all data is there")
    return facts


def before_first_start(run: Any) -> dict[str, Any]:
    """The same 25 cases for a program that was just installed: nothing is set up."""
    facts = _each_kind_in_each_file(run)
    check(not run.home.exists(), "nothing was set up")
    return facts


def _damage_all(run: Any) -> None:
    for name, (damage, _) in zip(FILES, KINDS.values(), strict=True):
        change(run, run.program / name, damage)


def at_upgrade_and_uninstall(run: Any) -> dict[str, Any]:
    """All five files are damaged at once, each in another way."""
    projects = run.browser.projects()
    run.desktop("stop")
    _damage_all(run)
    (run.program / PYTHON / "version.dll").write_bytes(b"")  # Windows would load it before its own
    check(run.install("current") == 0 and _sound(run), "the setup repairs all of them and removes the foreign library")
    _damage_all(run)
    check(run.uninstall() == 0 and not run.registered(), "the uninstaller removes the damaged program")
    shutil.rmtree(run.program, ignore_errors=True)
    check(run.install("current", f"/HOME={run.home}", f"/D={run.program}") == 0 and _sound(run), "it is installed again")
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects, "all data is there")
    return {"repaired": len(FILES), "uninstalled": True}


def in_the_home(run: Any) -> dict[str, Any]:
    """The copy of the runtime in PADOS_HOME that the server runs from: a command that needs it repairs it, and so does a start."""
    projects = run.browser.projects()
    run.desktop("stop")
    record = json.loads((run.home / "runtime" / "current.json").read_text(encoding="utf-8"))
    runtime = run.home / "runtime" / (record.get("directory") or record["version"])
    names = ("python/python312.dll", "python/python.exe", "python/DLLs/_ssl.pyd", "python/vcruntime140.dll", "app/src/pados/config.py")
    for name, (damage, _) in zip(names, KINDS.values(), strict=True):
        path = runtime / name
        whole = path.read_bytes()
        change(run, path, damage)
        done = run.call([str(run.program / "pados.cmd"), "key", "list"], 300)
        check(done.returncode == 0 and name.encode() in done.stderr, f"{name}: {done.stdout[-400:]!r} {done.stderr[-400:]!r}")
        check(path.read_bytes() == whole, f"{name}: the copy is whole again")
    library = runtime / names[0]
    whole = library.read_bytes()
    change(run, library, cut)
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects and library.read_bytes() == whole, "the start repaired it, and all data is there")
    return {"repaired": list(names)}


def same_as_built(run: Any) -> dict[str, Any]:
    """The last part of the digest chain: every installed file is the one of the build, and there is no other."""
    report = json.loads((run.setups["current"].parent / "installer-report.json").read_text(encoding="utf-8"))
    return {**digest_chain.compare_installed(report["digests"]["files"], run.program), "earlier_steps": report["digest_chain"]}
