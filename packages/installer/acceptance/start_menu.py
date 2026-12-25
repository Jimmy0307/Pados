# SPDX-License-Identifier: AGPL-3.0-only
"""An undamaged PADOS through ``PADOS.exe``, as a person starts it: a click on its entry in the Start menu, the entry for the start of
Windows, and "Stop". And setup and uninstaller while PADOS is at work. ``run`` is the ``Run`` of run.py."""
from __future__ import annotations

import json
import sys
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from damage_cases import WINDOWS, check

REFUSED = 2
# Stands for the browser of the person: Python opens the program that BROWSER names. It looks at the start page until PADOS runs.
BROWSER = """
import json, pathlib, sys, time, urllib.request
address, answer = sys.argv[2], {}
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
end = time.monotonic() + 1700
while answer.get("state") not in ("READY", "FAILED") and time.monotonic() < end:
    try:
        answer = json.loads(opener.open(address + "/state", timeout=10).read())
    except OSError:
        pass
    time.sleep(0.3)
pathlib.Path(sys.argv[1]).write_text(json.dumps(answer), encoding="utf-8")
"""


def _click(run: Any, entry: Path) -> dict[str, Any]:
    """Windows opens the shortcut itself, with the program and the words that the setup wrote into it."""
    script, seen = run.work / "browser.py", run.work / "browser.json"
    script.write_text(BROWSER, encoding="utf-8")
    seen.unlink(missing_ok=True)
    browser = f'"{Path(sys.executable).as_posix()}" -I "{script.as_posix()}" "{seen.as_posix()}" %s &'
    done = run.call(f'"{WINDOWS / "System32" / "cmd.exe"}" /d /c start "" /wait "{entry}"', 1800, BROWSER=browser)
    check(done.returncode == 0 and seen.is_file(), f"the entry of the Start menu opens PADOS and the browser: {done.returncode} {done.stderr[-300:]!r}")
    answer: dict[str, Any] = json.loads(seen.read_text(encoding="utf-8"))
    check(answer.get("state") == "READY" and not answer.get("problem"), f"the start page leads to PADOS: {answer.get('state')} {answer.get('code')}")
    return answer


def of_a_sound_program(run: Any, menu: Path) -> dict[str, Any]:
    """Only here does ``PADOS.exe`` do its whole work: the other steps use ``pados-run.exe``, which gives an answer to read."""
    def said(*words: str) -> int:
        return int(run.call([str(run.program / "PADOS.exe"), *words], 1800).returncode)

    projects = run.browser.projects()
    check(said("stop", "--quiet") == 0 and run.desktop("status")["status"] == "STOPPED", "PADOS.exe stops it")
    check(said("start", "--quiet") == 0 and run.desktop("status")["status"] == "RUNNING", "the entry for the start of Windows starts it")
    run.desktop("stop")
    run.browser.pair(_click(run, menu / "PADOS.lnk")["address"])
    check(run.desktop("status")["status"] == "RUNNING" and run.browser.projects() == projects, "after the click PADOS runs, with all data")
    return {"PADOS.exe": ["stop --quiet", "start --quiet", "open, by the entry of the Start menu"], "browser": "a stand-in"}


def _refused(run: Any, held: AbstractContextManager[None], text: str) -> None:
    with held:
        check(run.install("current") == REFUSED, f"the setup refuses during {text}")
        check(run.uninstall() == REFUSED and run.registered(), f"the uninstaller refuses during {text}")
    run.browser.follow(run.open()["address"])


def while_at_work(run: Any) -> dict[str, Any]:
    """An update, a backup and a restore hold two locks: that of the commands and that of the data. This holds each of them alone."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
    from pados.install import data_work, lifecycle_lock

    projects, version = run.browser.projects(), run.desktop("status")["version"]
    _refused(run, lifecycle_lock.lifecycle(run.home), "a command")
    _refused(run, data_work.changing(run.home), "work on the data")
    check(run.browser.projects() == projects and run.desktop("status")["version"] == version, "PADOS and its data are as before")
    return {"refused": ["setup", "uninstaller"], "during": ["a command that starts, stops, updates, saves or restores", "work on the data"]}
