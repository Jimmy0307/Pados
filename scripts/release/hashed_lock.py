# SPDX-License-Identifier: AGPL-3.0-only
"""Hash-checked lock files for CI (SH-C06, F-09).

Usage: hashed_lock.py --check    compare the pins with their sources; no network
       hashed_lock.py --write    read the hashes of every pin from PyPI and write both files

``requirements-ci.lock`` holds the exact pins of requirements.lock, packages/scripts/runtime-extra.lock and
scripts/release/build-requirements.lock. ``scripts/release/audit-requirements.lock`` holds pip-audit and what it needs;
its own pins are the source. Every file PyPI lists for a version is allowed, so one lock serves Linux, Windows and
macOS, and ``pip install --require-hashes`` refuses anything else.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_LOCK = ROOT / "requirements-ci.lock"
AUDIT_LOCK = ROOT / "scripts" / "release" / "audit-requirements.lock"
CI_SOURCES = (ROOT / "requirements.lock", ROOT / "packages" / "scripts" / "runtime-extra.lock",
              ROOT / "scripts" / "release" / "build-requirements.lock")
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.!+]*)(?:\s*\\)?$")
_HASH = re.compile(r"^--hash=sha256:[0-9a-f]{64}(?:\s*\\)?$")
_HEADER = ("# Hash-checked lock. GENERATED, do not edit the hashes by hand:\n"
           "#   python scripts/release/hashed_lock.py --write\n")


class LockError(ValueError):
    """A lock file that cannot be trusted; the message is a code and the file or package name."""


def pins(path: Path, *, hashed: bool) -> dict[str, str]:
    """Normalized name -> version. ``hashed`` also requires at least one sha256 after every pin."""
    found: dict[str, str] = {}
    without_hash: str | None = None
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if hashed and _HASH.fullmatch(line):
            without_hash = None
            continue
        match = _PIN.fullmatch(line)
        if match is None or without_hash is not None:
            raise LockError(f"LOCK_LINE_INVALID:{path.name}:{without_hash or line[:60]}")
        name = re.sub(r"[-_.]+", "-", match[1]).lower()
        if name in found:
            raise LockError(f"LOCK_PIN_DUPLICATE:{path.name}:{name}")
        found[name] = match[2]
        without_hash = name if hashed else None
    if without_hash is not None:
        raise LockError(f"LOCK_HASH_MISSING:{path.name}:{without_hash}")
    return found


def expected_ci_pins() -> dict[str, str]:
    merged: dict[str, str] = {}
    for source in CI_SOURCES:
        for name, version in pins(source, hashed=False).items():
            if merged.setdefault(name, version) != version:
                raise LockError(f"LOCK_SOURCES_DISAGREE:{name}")
    return merged


def check() -> None:
    if pins(CI_LOCK, hashed=True) != expected_ci_pins():
        raise LockError(f"HASHED_LOCK_STALE:{CI_LOCK.name}")
    if "pip-audit" not in pins(AUDIT_LOCK, hashed=True):
        raise LockError(f"HASHED_LOCK_STALE:{AUDIT_LOCK.name}")


def published_hashes(name: str, version: str) -> list[str]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as response:
        files = json.load(response)["urls"]
    hashes = sorted({str(item["digests"]["sha256"]) for item in files if not item["yanked"]})
    if not hashes:
        raise LockError(f"NO_FILES_PUBLISHED:{name}")
    return hashes


def render(wanted: dict[str, str]) -> str:
    blocks = [" \\\n    ".join([f"{name}=={version}", *(f"--hash=sha256:{value}" for value in
                                                          published_hashes(name, version))])
              for name, version in sorted(wanted.items())]
    return _HEADER + "\n".join(blocks) + "\n"


def write() -> None:
    audit_pins = pins(AUDIT_LOCK, hashed=True)
    for path, wanted in ((CI_LOCK, expected_ci_pins()), (AUDIT_LOCK, audit_pins)):
        path.write_text(render(wanted), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in (["--check"], ["--write"]):
        print("usage: hashed_lock.py --check | --write", file=sys.stderr)
        return 2
    try:
        if args == ["--write"]:
            write()
        check()
    except (LockError, OSError) as error:
        print(f"HASHED_LOCK_FAIL {error}", file=sys.stderr)
        return 1
    print("HASHED_LOCK_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
