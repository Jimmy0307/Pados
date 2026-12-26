# SPDX-License-Identifier: AGPL-3.0-only
"""A person opens the setup two or three times at once: one installs, the others are refused; in different folders all of them install."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import about_run

ROUNDS = 2
PROGRAM_FOLDERS = ("node", "cli", "package", "postgres")


def _start(run: Any, environment: dict[str, str], folder: Path, app: str) -> subprocess.Popen[bytes]:
    line = f'"{run.setups["current"]}" /S /APPID={app} /HOME={run.home} /D={folder}'
    return subprocess.Popen(line, cwd=run.root, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _together(run: Any, places: list[tuple[Path, str]]) -> list[int]:
    from run import LIMITS, _clean_environment

    environment = _clean_environment()
    started = [_start(run, environment, folder, app) for folder, app in places]
    try:
        return [process.wait(LIMITS["setup"]) for process in started]
    finally:
        for process in started:
            process.kill()  # does nothing to one that has ended


def _whole_and_gone(run: Any, folder: Path, app: str) -> None:
    from run import check

    first, name = run.program, run.app_id
    run.program, run.app_id = folder, app
    try:
        check(run.launcher("check").returncode == 0, "every file of the program is there")
        left = sorted(path.name for path in folder.iterdir() if path.name.startswith("new-") or path.name.endswith(".old"))
        check(not left, f"nothing half-made is left: {left}")
        check(run.uninstall("/DELETEDATA=yes") == 0 and not run.registered(), "and it can be uninstalled; PADOS never ran, so no data is \"kept\"")
        check(not any((folder / part).exists() for part in PROGRAM_FOLDERS), "completely")
        (folder / "uninstall.exe").unlink()  # started with _?= it cannot delete itself
    finally:
        run.program, run.app_id = first, name


def several_setups(run: Any) -> dict[str, Any]:
    from run import check

    try:
        codes = _rounds(run)
    finally:
        for uninstaller in run.root.glob("* ??/uninstall.exe"):  # only after a failure
            run.call(f'"{uninstaller}" /S _?={uninstaller.parent}', 600)
    check(not run.home.exists(), "no data is made")
    return {"answers": codes}


def _why(good: bool) -> str:
    return "" if good else f"; the end of PADOS-setup.log:\n{about_run.end_of_the_setup_log()}"


def _rounds(run: Any) -> dict[str, list[list[int]]]:
    from run import check

    codes: dict[str, list[list[int]]] = {"same folder": [], "different folders": []}
    for number in range(ROUNDS):
        for count in (2, 3):
            folder, app = run.root / f"Same {number}{count}", f"{run.app_id}-s{number}{count}"
            answers = _together(run, [(folder, app)] * count)
            codes["same folder"].append(answers)
            good = 0 in answers and set(answers) <= {0, 2}
            check(good, f"one installs, the others are refused: {answers}{_why(good)}")
            _whole_and_gone(run, folder, app)
        places = [(run.root / f"Own {number}{place}", f"{run.app_id}-o{number}{place}") for place in range(2)]
        answers = _together(run, places)
        codes["different folders"].append(answers)
        check(answers == [0, 0], f"both install: {answers}{_why(answers == [0, 0])}")
        for folder, app in places:
            _whole_and_gone(run, folder, app)
    return codes
