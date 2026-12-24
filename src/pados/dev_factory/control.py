# SPDX-License-Identifier: AGPL-3.0-only
"""What a person wants a run to do: go on, stop, or be discarded. One small file beside the run's records.

It gives no authority. A wish to run is worth something only for a run that a person approved at a terminal, and no
answer to a Decision Request can be written here. The state of the run stays in ``state.json``, which only the process
that works on the run writes.

The process looks at the wish while it works. A stop ends the running agent call or check; the attempt does not count.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from pados.connectivity.storage import atomic_write_json, store_lock
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.records import read_record

CONTROL_SCHEMA = "pados.dev-factory.control.v1"
NONE, RUN, STOP, DISCARDED = "NONE", "RUN", "STOP", "DISCARDED"
_WISHES = frozenset({NONE, RUN, STOP, DISCARDED})
_LOOK_SECONDS = 0.25
STOP_REQUESTED = "STOP_REQUESTED"


@dataclass(frozen=True)
class Control:
    """``code`` says why the last process ended when it could not go on."""

    wanted: str = NONE
    revision: int = 0
    at: str = ""
    code: str | None = None


def read(directory: Path) -> Control:
    """No file means no wish. A file that cannot be understood stops the run instead of being passed over."""
    path = directory / "control.json"
    try:
        document = read_record(path)
        if document is None and not path.exists():
            return Control()
    except OSError:
        raise FactoryError("RUN_CONTROL_UNREADABLE") from None
    if not isinstance(document, dict) or document.get("schema") != CONTROL_SCHEMA or document.get("wanted") not in _WISHES:
        raise FactoryError("RUN_CONTROL_UNREADABLE")
    try:
        return Control(str(document["wanted"]), int(document["revision"]), str(document["at"]), document["code"])
    except (KeyError, TypeError, ValueError):
        raise FactoryError("RUN_CONTROL_UNREADABLE") from None


def want(directory: Path, wanted: str, *, code: str | None = None, only_if: int | None = None) -> Control:
    """Write a wish. A discarded run stays discarded. ``only_if``: nothing changes when somebody wished something later."""
    if wanted not in _WISHES:
        raise ValueError("RUN_WISH_INVALID")
    with store_lock(directory / "control"):
        now = read(directory)
        if now.wanted == DISCARDED or (only_if is not None and now.revision != only_if):
            if only_if is None and wanted != DISCARDED:
                raise FactoryError("RUN_DISCARDED")
            return now
        made = Control(wanted, now.revision + 1, datetime.now(UTC).isoformat(), code)
        atomic_write_json(directory / "control.json", {"schema": CONTROL_SCHEMA, **asdict(made)})
        return made


def refuse_discarded(directory: Path) -> Control:
    now = read(directory)
    if now.wanted == DISCARDED:
        raise FactoryError("RUN_DISCARDED")
    return now


def stop_check(directory: Path, *, also: Callable[[], str | None] | None = None, earlier: bool = False) -> Callable[[], str | None]:
    """The check a working process binds (``stop_signal.watching``). A reason once given stays: a person who starts the
    run again meanwhile starts a new process, never revives an answer that was already cut off.

    A person who types 'factory run' goes on after an old stop. With ``earlier`` a stop that is already there counts."""
    begun, found, looked = -1 if earlier else read(directory).revision, list[str](), -1.0

    def check() -> str | None:
        nonlocal looked
        if found:
            return found[0]
        if also is not None and (reason := also()) is not None:
            found.append(reason)
        elif (now := time.monotonic()) - looked >= _LOOK_SECONDS:
            looked = now
            wish = read(directory)
            if wish.revision > begun and wish.wanted in (STOP, DISCARDED):
                found.append(STOP_REQUESTED)
        return found[0] if found else None

    return check
