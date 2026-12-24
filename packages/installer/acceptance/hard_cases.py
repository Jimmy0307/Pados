# SPDX-License-Identifier: AGPL-3.0-only
"""The bad days, on the throwaway installation of the acceptance run: an update killed at every stage, a damaged program,
and two installations that share their data. ``run`` is the ``Run`` of run.py; only processes it started are killed."""
from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

BEFORE = ["Before the upgrade"]
_PATIENCE = 600.0


class HardCaseFailed(ValueError):
    pass


def check(condition: object, text: str) -> None:
    if not condition:
        raise HardCaseFailed(text)


def _command(run: Any, *arguments: str) -> subprocess.Popen[bytes]:
    """Without ``pados.cmd``: the process that is killed is the command itself."""
    from run import _clean_environment

    line = [str(run.program / "node" / "node.exe"), str(run.program / "cli" / "bin" / "pados.js"), *arguments, "--json"]
    with _answer(run).open("wb") as answer:
        return subprocess.Popen(line, cwd=run.root, env={**_clean_environment(), "PADOS_HOME": str(run.home)},
                                stdin=subprocess.DEVNULL, stdout=answer, stderr=subprocess.STDOUT)


def _answer(run: Any) -> Path:
    """What the command said, for the message of a failed check."""
    path: Path = run.work / "last-command.txt"
    return path


def _wait_and_kill(process: subprocess.Popen[bytes], reached: Callable[[], bool], *, children: bool) -> bool:
    """Kill the command when ``reached``; with ``children`` everything that it started, too, as a power failure does."""
    deadline = time.monotonic() + _PATIENCE
    while process.poll() is None and time.monotonic() < deadline:
        if reached():
            family = psutil.Process(process.pid).children(recursive=True) if children else []
            process.kill()
            for child in family:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    continue
            psutil.wait_procs(family, timeout=30)
            process.wait()
            return True
        time.sleep(0.002)
    process.wait()
    return False


def _record(run: Any) -> dict[str, Any]:
    document: dict[str, Any] = json.loads((run.home / "runtime" / "current.json").read_text(encoding="utf-8"))
    return document


def _pending(run: Any) -> bool:
    try:
        return "pending" in _record(run)
    except (OSError, ValueError):
        return False


def _migrates(process: subprocess.Popen[bytes]) -> bool:
    try:
        return any("pados.install.data_work" in child.cmdline() for child in psutil.Process(process.pid).children(recursive=True))
    except psutil.Error:
        return False


def _old_data_is_complete(run: Any, version: str, stage: str) -> dict[str, Any]:
    backup = Path(_record(run).get("pending", {}).get("backup", ""))
    check(backup.is_dir(), f"{stage}: the record names the backup")
    answer = run.pados("up")
    check(answer["recovered"] and answer["runtime_version"] == version, f"{stage}: the version before runs again {answer}")
    run.browser.follow(answer["endpoint"])
    check(run.browser.projects() == BEFORE, f"{stage}: the data from before is complete")
    check("pending" not in _record(run), f"{stage}: the interrupted update is settled")
    run.pados("down")
    run.pados("backup", "--verify", str(backup))
    return {"stage": stage, "runs": version, "data": "complete, as before the update", "backup": "verified"}


def killed_updates(run: Any) -> dict[str, Any]:
    version = run.desktop("status")["version"]
    check(run.install("current") == 0, "the setup of the new version")
    results = []
    stages: tuple[tuple[str, bool, Callable[[Any], bool]], ...] = (
        ("backup made, everything killed", True, lambda _: _pending(run)),
        ("during the migration, everything killed", True, _migrates),
        ("during the migration, only the command killed", False, _migrates),
        ("migrated, first start runs, only the command killed", False, lambda _: (run.home / "state" / "services.json").exists()),
    )
    for stage, children, reached in stages:
        process = _command(run, "update", "--migrate")
        check(_wait_and_kill(process, lambda process=process, reached=reached: reached(process), children=children),
              f"{stage}: the moment was not reached: {_answer(run).read_bytes()[-800:]!r}")
        results.append(_old_data_is_complete(run, version, stage))
    results.append(_killed_exchange(run, version))
    return {"stages": results}


def _killed_exchange(run: Any, version: str) -> dict[str, Any]:
    """The way back of a killed update is itself killed, in the middle of renaming the databases."""
    journal = run.home / "state" / "database-exchange.json"
    process = _command(run, "update", "--migrate")
    check(_wait_and_kill(process, lambda: _migrates(process), children=True), "exchange: the update was killed")
    for _ in range(12):  # the renames take a fraction of a second
        process = _command(run, "up")
        _wait_and_kill(process, journal.exists, children=True)
        if journal.exists():
            return _old_data_is_complete(run, version, "during the exchange of the databases, everything killed")
        run.pados("up")
        run.pados("down")
        process = _command(run, "update", "--migrate")
        check(_wait_and_kill(process, lambda process=process: _migrates(process), children=True), "exchange: again")
    raise HardCaseFailed("exchange: the moment was never reached")


def _truncate(path: Path, size: int = 1000) -> None:
    path.write_bytes(path.read_bytes()[:size])


def _shut_down_in_order(run: Any, text: str) -> None:
    """Nothing runs any more, and the database took leave: a clean end leaves no lock file and no work for the next start."""
    running = [process.info["name"] for process in psutil.process_iter(["exe", "name"])
               if (process.info["exe"] or "").casefold().startswith((str(run.program).casefold(), str(run.home).casefold()))]
    check(running == [], f"{text}: nothing runs any more: {running}")
    check(not list((run.home / "data" / "postgres").glob("*/postmaster.pid")), f"{text}: the database was shut down in order")


def _stopped_while_damaged(run: Any, library: Path) -> None:
    """By a person, from the Start menu and in the terminal. The file stays damaged all the time."""
    menu = run.call([str(run.program / "PADOS.exe"), "stop", "--quiet"], 900)
    check(menu.returncode == 40 and library.stat().st_size == 1000, f"the Start menu entry stops a damaged PADOS: {menu.returncode}")
    _shut_down_in_order(run, "Start menu")
    check(run.install("current") == 0, "the setup repairs it")
    run.browser.follow(run.open()["address"])
    _truncate(library)
    terminal = run.call([str(run.program / "pados.cmd"), "down", "--json"], 900)
    check(terminal.returncode == 40 and json.loads(terminal.stdout)["code"] == "FILE_WRONG_SIZE", f"pados down: {terminal.stdout[-300:]!r}")
    _shut_down_in_order(run, "terminal")


def _stopped_without_its_runtime(run: Any) -> None:
    """The copy of the runtime in the data folder is gone and cannot be made again: ``pados down`` still stops the database."""
    run.browser.follow(run.open()["address"])
    record, manifest = run.home / "runtime" / "current.json", _record(run)
    record.write_text("{}", encoding="utf-8")
    try:
        answer = run.pados("down")
        check(answer["status"] == "STOPPED" and answer["database"] == "STOPPED", f"pados down without a runtime: {answer}")
        _shut_down_in_order(run, "without a runtime")
    finally:
        record.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def damaged(run: Any) -> dict[str, Any]:
    """The program files are cut off: python312.dll, so that nothing starts, and the command. PADOS runs, and stays damaged until the
    setup repairs it: an earlier version of this test wrote the file back before it stopped PADOS, and so hid that nobody could."""
    library = run.program / "package" / "runtime" / "python" / "python312.dll"
    projects = run.browser.projects()
    _truncate(library)
    _truncate(run.program / "cli" / "bin" / "pados.js", 10)
    check(run.install("current") == 0, "the setup stops and repairs a damaged program that runs")
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects, "all data is there")
    _truncate(library)
    _stopped_while_damaged(run, library)
    check(run.install("current") == 0, "and it is repaired again")
    _stopped_without_its_runtime(run)
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects, "all data is there")
    _truncate(library)
    check(run.uninstall("/DELETEDATA=yes") == 3 and not run.registered(), "a damaged program is removed and the data is kept")
    check((run.home / "config" / "pados.env").is_file(), "the data is kept")
    check(run.install("current", f"/HOME={run.home}", f"/D={run.program}") == 0, "it is installed again")
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects, "and uses the data")
    return {"stopped_while_damaged": ["setup", "Start menu", "terminal", "uninstaller"], "repaired": True, "uninstalled_with_data_kept": True}


def shared_data(run: Any) -> dict[str, Any]:
    first, name = run.program, run.app_id
    run.program, run.app_id = run.root / "Second program", f"{name}-2"
    try:
        run.desktop("stop", program=first)
        check(run.install("current", f"/HOME={run.home}", f"/D={run.program}") == 0, "a second installation")
        run.browser.follow(run.open()["address"])
        projects = run.browser.projects()
        check(run.uninstall("/DELETEDATA=yes") == 3 and not run.registered(), "its uninstaller keeps the data and says so")
    finally:
        run.program, run.app_id = first, name
    run.browser.follow(run.open()["address"])
    check(run.browser.projects() == projects, "the first installation still has all data")
    return {"data_kept": True}
