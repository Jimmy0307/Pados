# SPDX-License-Identifier: AGPL-3.0-only
"""A start that is ended at its limit, and what the check of the program files costs. ``run`` is the ``Run`` of run.py."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import psutil
from damage_cases import check
from exclusive_file import forget

TIMED_OUT = 42


def _running_from(run: Any) -> list[str]:
    places = (str(run.program).casefold(), str(run.home).casefold())
    return sorted(process.info["name"] for process in psutil.process_iter(["exe", "name"])
                  if (process.info["exe"] or "").casefold().startswith(places))


def _end_a_start(run: Any, seconds: int) -> dict[str, Any] | None:
    """``None`` when PADOS had started before the limit."""
    done = run.call([str(run.program / "pados-run.exe"), "--limit", str(seconds), "start", "--json"], 300)
    if done.returncode != TIMED_OUT:
        check(done.returncode == 0, f"a start with {seconds} s: {done.returncode} {done.stdout[-300:]!r}")
        return None
    check(json.loads(done.stdout)["code"] == "PROGRAM_TIMED_OUT", f"the reason after {seconds} s: {done.stdout[-300:]!r}")
    had_started = any((run.home / "data" / "postgres").glob("*/postmaster.pid"))
    return {"seconds": seconds, "database_had_started": had_started, "still_running": _running_from(run)}


def ended_at_the_limit(run: Any) -> dict[str, Any]:
    """The limit ends a start with all that it started, also a database that is just starting. The next start works."""
    projects, ends = run.browser.projects(), []
    for seconds in (1, 3, 5, 7, 9, 12, 16):
        run.desktop("stop")
        end = _end_a_start(run, seconds)
        run.browser.follow(run.open()["address"])
        check(run.browser.projects() == projects, f"all data is there after an end at {seconds} s")
        if end is None:
            break
        check(end["still_running"] == [], f"everything was ended: {end}")
        ends.append(end)
    check(any(end["database_had_started"] for end in ends), f"one of the ends came when the database ran: {ends}")
    return {"ends": ends, "next_start": "worked each time, with all data"}


def cost_of_the_check(run: Any) -> dict[str, Any]:
    """What the check adds to each command: with the files in the memory of Windows, and read from the disk."""
    files = [path for path in Path(run.program).rglob("*") if path.is_file()]

    def measure() -> float:
        started = time.perf_counter()
        check(run.call([str(run.program / "pados-run.exe"), "check"], 300).returncode == 0, "the program is whole")
        return round(time.perf_counter() - started, 2)

    measure()
    warm, cold = [measure() for _ in range(3)], []
    for _ in range(3):
        for path in files:
            forget(path)
        cold.append(measure())
    return {"files": len(files), "seconds_warm": warm, "seconds_from_the_disk": cold}
