# SPDX-License-Identifier: AGPL-3.0-only
"""One approved run, worked on by a process of its own that the server started (``pados.factory_desk.supervisor``).

It does what ``pados factory run`` does and nothing else: the approval, the lock, the sandbox and every other check are
those of ``Factory``. Its own process is needed because containing an agent's descendants on Linux works for a whole
process.

Standard input has one line: the settings of the server that a run needs, with the database connection, so that the
project's level can be read before every dispatch (``project_level``). The password is in no environment and no file. After that it is a lifeline and never read for
content: when the server is gone, it ends, and so does the work.

The answer is one JSON line on standard output.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pados.config import Settings, get_settings
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.process import end_all_children
from pados.dev_factory.project_level import UNREADABLE
from pados.dev_factory.runner import Factory
from pados.install.home import resolve_home
from pados.operability.stop_signal import SERVER_STOPPING

GRACE_SECONDS = 30.0
DATABASE = ("db_host", "db_port", "db_name", "db_user", "db_password")
HANDED_OVER = (*DATABASE, "extensions_dir", "product_loop_cloud_max_classification")  # all that a run reads
LINE_MAX = 16_384
RUN_ID = re.compile(r"^[0-9]{8}-[0-9a-f]{8}$")


def handover(settings: Settings) -> bytes:
    """The line for ``_told`` of the process that is started. It works in another folder, so a relative one of the server is
    made absolute, and it does not see a settings file in the server's folder."""
    told = {**{name: getattr(settings, name) for name in HANDED_OVER}, "extensions_dir": str(Path(settings.extensions_dir).resolve())}
    return json.dumps(told).encode() + b"\n"


def _told(source: int) -> Settings:
    """The settings of the server. Without a usable line there is no guess: another database
    could answer that it knows no such project."""
    line = b""
    while not line.endswith(b"\n") and len(line) < LINE_MAX and (one := os.read(source, 1)):
        line += one
    try:
        told = json.loads(line)
        return get_settings().model_copy(update={name: told[name] for name in HANDED_OVER})
    except (ValueError, KeyError, TypeError):
        raise FactoryError(UNREADABLE) from None


def _lifeline() -> int:
    """Take standard input for this process alone; what it starts gets an empty one."""
    kept = os.dup(0)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    return kept


def _watch(lifeline: int, gone: threading.Event) -> None:
    try:
        while os.read(lifeline, 1):
            pass
    except OSError:
        pass
    gone.set()
    threading.Event().wait(GRACE_SECONDS)
    end_all_children()
    os._exit(3)  # the state file counts this attempt as interrupted


def work(directory: Path, gone: threading.Event, settings: Callable[[], Settings]) -> dict[str, Any]:
    try:
        done = Factory(directory, settings()).advance(also=lambda: SERVER_STOPPING if gone.is_set() else None, wished=True)
        return {"outcome": "ENDED", "status": done["status"], "stopped_by": done.get("stopped_by")}
    except FactoryError as exc:
        return {"outcome": "REFUSED", "code": exc.code}


def main(arguments: list[str]) -> int:
    if len(arguments) != 1 or not RUN_ID.fullmatch(arguments[0]):
        return 2
    gone, lifeline = threading.Event(), _lifeline()

    def told() -> Settings:
        try:
            return _told(lifeline)
        finally:  # only now: the line is not the lifeline's to read
            threading.Thread(target=_watch, args=(lifeline, gone), daemon=True).start()

    answer = work(resolve_home(os.environ) / "factory" / arguments[0], gone, told)
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
