# SPDX-License-Identifier: AGPL-3.0-only
"""Fail when tests that must run did not run: a skipped test proves nothing, and a green job must not hide it.

    python scripts/release/required_tests.py JUNIT.xml tests/a/test_x.py tests/b/test_y.py=12 ...

Every named file must have at least one test in the report, or as many as it says, and no test in the report may be skipped.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Sequence
from pathlib import Path


def problems(report: str, files: Sequence[str]) -> list[str]:
    ran: Counter[str] = Counter()
    found = []
    for case in ET.fromstring(report).iter("testcase"):  # noqa: S314 - written by pytest in the step before
        module, name = case.get("classname", ""), case.get("name", "")
        skipped = case.find("skipped")
        if skipped is not None:
            found.append(f"NOT_RUN {module}::{name}: {skipped.get('message', '')}")
        else:
            ran[module.rsplit(".", 1)[-1]] += 1
    for file in files:
        name, _, least = file.partition("=")
        count = ran[Path(name).stem]
        if count == 0:
            found.append(f"NO_TESTS {name}")
        elif count < int(least or 1):
            found.append(f"TOO_FEW_TESTS {name}: {count} of {least}")
    return found


def main(arguments: Sequence[str]) -> int:
    if len(arguments) < 2:
        raise SystemExit(__doc__)
    report = Path(arguments[0]).read_text(encoding="utf-8")
    found = problems(report, arguments[1:])
    total = sum(1 for _ in ET.fromstring(report).iter("testcase"))  # noqa: S314
    sys.stdout.write("".join(f"{line}\n" for line in found) + f"{total} tests in {len(arguments) - 1} files, {len(found)} problems\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
