# SPDX-License-Identifier: AGPL-3.0-only
"""The same bytes all the way: archive -> npm package -> payload of the setup -> portable ZIP -> installed folder.

``compare`` runs in every build. ``compare_installed`` runs in the acceptance, after the setup program did its work:

    python packages/installer/digest_chain.py --report installer-report.json --installed FOLDER
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import file_list
from components import fetch, pinned, sha256_file

Digests = dict[str, str]
# Written by the setup program or by a start, and not part of the payload.
AFTER_SETUP = frozenset({"install.txt", "uninstall.exe", "pados-start.log"})


class ChainBroken(ValueError):
    pass


def _below(files: Digests, folder: str) -> Digests:
    return {name.removeprefix(f"{folder}/"): digest for name, digest in files.items() if name.startswith(f"{folder}/")}


def _same(step: str, before: Digests, after: Digests) -> dict[str, Any]:
    wrong = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    if wrong or not before:
        raise ChainBroken(f"DIGEST_CHAIN_BROKEN {step}: {len(wrong)} files, first {wrong[:3]}")
    return {"step": step, "files": len(before), "equal": True}


def package_files(packages: Path, prefix: str) -> Digests:
    (archive,) = packages.glob(f"{prefix}-[0-9]*.tgz")
    with tarfile.open(archive) as bundle:
        return {member.name.removeprefix("package/"): hashlib.sha256(content.read()).hexdigest()
                for member in bundle if member.isfile() and (content := bundle.extractfile(member)) is not None}


def zip_files(portable: Path) -> Digests:
    with zipfile.ZipFile(portable) as bundle:
        return {name.partition("/")[2]: hashlib.sha256(bundle.read(name)).hexdigest() for name in bundle.namelist()}


def _node(payload: Digests) -> dict[str, Any]:
    with zipfile.ZipFile(fetch("node")) as bundle:
        top = bundle.namelist()[0].split("/")[0]
        names = ("node.exe", "LICENSE")
        archive = {name: hashlib.sha256(bundle.read(f"{top}/{name}")).hexdigest() for name in names}
    return _same("node archive -> payload", archive, _below(payload, "node"))


def _postgres(payload: Digests) -> dict[str, Any]:
    """What PADOS takes from the PostgreSQL archive is unchanged. Our own parts (pgvector, C++ runtime, notices) are not in it."""
    ours = _below(payload, "postgres")
    with zipfile.ZipFile(fetch("postgresql")) as bundle:
        known = {name.removeprefix("pgsql/") for name in bundle.namelist()}
        taken = {name for name in ours if name in known}
        archive = {name: hashlib.sha256(bundle.read(f"pgsql/{name}")).hexdigest() for name in taken}
    programs = {name for name in ours if name.endswith(".exe")}
    if not programs <= taken:
        raise ChainBroken(f"DIGEST_CHAIN_BROKEN postgres: programs of unknown origin {sorted(programs - taken)}")
    return _same("postgresql archive -> payload", archive, {name: ours[name] for name in taken})


def compare(packages: Path, stage: Path, portable: Path) -> list[dict[str, Any]]:
    """Python archive -> npm package is compared by ``packages/scripts/cpp_runtime.py`` when the runtime is built."""
    payload = {name: digest for name, (_, digest) in file_list.read(stage).items()}
    zipped = zip_files(portable)
    listed = zipped.pop(file_list.NAME, "")
    if listed != sha256_file(stage / file_list.NAME):
        raise ChainBroken("DIGEST_CHAIN_BROKEN: the ZIP has another file list")
    return [_node(payload), _postgres(payload),
            _same("npm package cli -> payload", package_files(packages, "pados-ai-cli"), _below(payload, "cli")),
            _same("npm package runtime -> payload", package_files(packages, "pados-ai-runtime-win32-x64"), _below(payload, "package")),
            _same("payload -> portable ZIP", payload, zipped)]


def compare_installed(expected_list: str, folder: Path) -> dict[str, Any]:
    """``expected_list``: the SHA-256 of ``pados-files.txt`` in the report of the build."""
    if sha256_file(folder / file_list.NAME) != expected_list:
        raise ChainBroken("DIGEST_CHAIN_BROKEN: another file list is installed")
    listed = file_list.read(folder)
    wrong = file_list.differences(folder, listed, ignore=AFTER_SETUP)
    if wrong:
        raise ChainBroken(f"DIGEST_CHAIN_BROKEN payload -> installed folder: {wrong[:5]}")
    return {"step": "payload -> installed folder", "files": len(listed), "equal": True}


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare an installed program folder with the report of the build.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--installed", type=Path, required=True)
    options = parser.parse_args()
    report = json.loads(options.report.read_text(encoding="utf-8"))
    if report["components"]["node"]["sha256"] != pinned()["node"]["sha256"]:
        raise SystemExit("REPORT_OF_ANOTHER_CHECKOUT")
    sys.stdout.write(json.dumps(compare_installed(report["digests"]["files"], options.installed)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
