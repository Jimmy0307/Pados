# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in for GitHub's command line. ``gh.json`` beside it says how to answer; every call is written to ``calls.jsonl``."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(sys.argv[0]).parent
# When nothing ends these, they end themselves, so that a missing limit fails a test and does not hang it.
STAYS_SECONDS = 25


def _child_that_stays() -> None:
    """It inherits standard output and keeps it open."""
    child = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({STAYS_SECONDS})"], stdin=subprocess.DEVNULL)
    (HERE / "child.pid").write_text(str(child.pid), encoding="utf-8")


def _endless() -> None:
    (HERE / "endless.pid").write_text(str(os.getpid()), encoding="utf-8")
    until, block = time.monotonic() + STAYS_SECONDS, "x" * 65536
    for _ in range(128):
        sys.stdout.write(block)
    while time.monotonic() < until:
        sys.stdout.write(block)
        time.sleep(0.05)


def main() -> int:
    arguments, answers = sys.argv[1:], json.loads((HERE / "gh.json").read_text(encoding="utf-8"))
    body = Path(arguments[arguments.index("--body-file") + 1]).read_text(encoding="utf-8") if "--body-file" in arguments else ""
    with (HERE / "calls.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"arguments": arguments, "body": body}) + "\n")
    answer = answers.get(" ".join(arguments[:2]))
    if answer is None:
        return 1
    if answer == "ENDLESS":
        _endless()
        return 0
    if answers.get("child") == "STAYS":
        _child_that_stays()
    if answer == "SILENT":
        time.sleep(STAYS_SECONDS)
        return 0
    print(answer if isinstance(answer, str) else json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
