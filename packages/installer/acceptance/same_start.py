# SPDX-License-Identifier: AGPL-3.0-only
"""Several PADOS that start at the same moment, as two accounts of one computer do after a restart: each looks for a free port, all of
them find the same one, and seconds later only one can have it. The others must take another port and start, too."""
from __future__ import annotations

import contextlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

COUNT = 3
ROUNDS = 4
_TAKEN = re.compile(r"winerror 10048|could not create any TCP/IP sockets", re.IGNORECASE)


def _one(run: Any, program: Path, home: Path, *arguments: str) -> dict[str, Any]:
    from run import LIMITS, _clean_environment, check, run_limited

    command = [str(program / "pados-run.exe"), *arguments, "--json"]
    code, out, err = run_limited(command, LIMITS.get(arguments[0], 600), cwd=run.root, env={**_clean_environment(), "PADOS_HOME": str(home)},
                                 output=run.work / f"output of {home.name}")
    check(code == 0, f"{arguments[0]} of {home.name}: {out[-600:]!r} {err[-1000:]!r}")
    answer: dict[str, Any] = json.loads(out)
    return answer


def _all(run: Any, program: Path, homes: list[Path], *arguments: str) -> list[dict[str, Any]]:
    with ThreadPoolExecutor(len(homes)) as together:
        answers = list(together.map(lambda home: _one(run, program, home, *arguments), homes))
    run.guard.check()
    return answers


def _ports(home: Path) -> tuple[str, str]:
    text = (home / "config" / "pados.env").read_text(encoding="utf-8")
    api, database = (re.search(rf"^{name}=(\d+)$", text, re.MULTILINE) for name in ("PADOS_API_PORT", "PADOS_DB_PORT"))
    return (api.group(1) if api else "", database.group(1) if database else "")


def _use_ports_of(first: Path, home: Path) -> None:
    """All look at the same two ports first."""
    path = home / "config" / "pados.env"
    text = path.read_text(encoding="utf-8")
    for old, new in zip(_ports(home), _ports(first), strict=True):
        text = re.sub(rf"(?<=[=:]){old}\b", new, text)
    path.write_text(text, encoding="utf-8", newline="")


def _met(homes: list[Path]) -> int:
    """How often a server found its port taken although it had been free a moment before."""
    logs = [path for home in homes for path in [*(home / "logs").glob("start-*.err.log"), home / "logs" / "postgres-setup.log"]]
    return sum(len(_TAKEN.findall(path.read_text(encoding="utf-8", errors="replace"))) for path in logs)


def _all_answer(run: Any, program: Path, homes: list[Path]) -> list[str]:
    from run import Browser, check

    answers = _all(run, program, homes, "open", "--no-browser", "--yes")
    check([answer["status"] for answer in answers] == ["RUNNING"] * len(homes), f"all of them run: {answers}")
    for answer in answers:
        Browser().pair(answer["address"])
    ports = [str(urlsplit(answer["address"]).port) for answer in answers]
    every = [port for home in homes for port in _ports(home)]
    check(len(set(every)) == len(every) and ports == [_ports(home)[0] for home in homes], f"each has ports of its own: {every}")
    return ports


def several_starts(run: Any) -> dict[str, Any]:
    program = next(iter((run.root / "zip").iterdir()))
    homes = [run.root / f"start {number}" for number in range(COUNT)]
    try:
        return _several_starts(run, program, homes)
    except Exception:
        for home in homes:  # the logs and the data stay; what runs does not
            with contextlib.suppress(Exception):
                _one(run, program, home, "stop")
        raise


def _several_starts(run: Any, program: Path, homes: list[Path]) -> dict[str, Any]:
    from run import check, processes_below

    facts: dict[str, Any] = {"first setups": _all_answer(run, program, homes), "starts": [], "met at a port": []}
    before = _met(homes)
    facts["met at a port"].append(before)
    for _ in range(ROUNDS):
        _all(run, program, homes, "stop")
        for home in homes[1:]:
            _use_ports_of(homes[0], home)
        facts["starts"].append(_all_answer(run, program, homes))
        met = _met(homes)
        facts["met at a port"].append(met - before)
        if met > before:
            break
        before = met
    check(sum(facts["met at a port"]) > 0, "they met at a port at least once, or this step shows nothing")
    _all(run, program, homes, "delete-data", "--yes")
    check(not any(home.exists() for home in homes) and processes_below(run.root) == [], "nothing is left behind")
    return facts
