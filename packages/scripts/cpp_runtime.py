# SPDX-License-Identifier: AGPL-3.0-only
"""The C++ runtime of Microsoft beside the packaged Python (Windows only), and the gate that proves that nothing is missing.

Python itself brings ``vcruntime140.dll``. Packages written in C++ (greenlet), and the optional search engine (ONNX Runtime),
also need ``msvcp140.dll`` and ``msvcp140_1.dll``. Many computers have them in System32, a clean Windows does not. They come from
the component that the private PostgreSQL uses as well: pinned in ``packages/installer/components.json``.
"""
from __future__ import annotations

import shutil
import sys
import tarfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "packages" / "installer")]

from components import fetch, pinned, sha256_file, unpack_conda  # noqa: E402
from native_files import NativeFileError, check_native_files  # noqa: E402

ADDED = ("msvcp140.dll", "msvcp140_1.dll")
SAME = ("vcruntime140.dll", "vcruntime140_1.dll")
LICENSE = "Microsoft-VC-Runtime-LICENSE.txt"


def add(runtime: Path, work: Path) -> dict[str, Any]:
    source, python = unpack_conda(fetch("vcruntime"), work / "vcruntime"), runtime / "python"
    for name in SAME:  # parts of different versions do not belong together
        if sha256_file(source / name) != sha256_file(python / name):
            raise SystemExit(f"CPP_RUNTIME_OF_ANOTHER_VERSION {name}: pin the version that the packaged Python has")
    for name in ADDED:
        if (python / name).exists():
            raise SystemExit(f"CPP_RUNTIME_ALREADY_THERE {name}: Python brings it now; remove it from {Path(__file__).name}")
        shutil.copyfile(source / name, python / name)
    shutil.copyfile(source / "info" / "licenses" / "LICENSE.TXT", runtime / "licenses" / LICENSE)
    item = pinned()["vcruntime"]
    return {"version": item["version"], "url": item["url"], "sha256": item["sha256"], "license": item["license"],
            "files": {name: sha256_file(python / name) for name in ADDED}}


def notice(record: dict[str, Any] | None) -> list[str]:
    if record is None:
        return []
    return [f"- Microsoft Visual C++ runtime {record['version']} (`{'`, `'.join(ADDED)}` beside `python.exe`), unmodified, as conda-forge",
            f"  redistributes it. License: `runtime/licenses/{LICENSE}`."]


def check(runtime: Path, archive: Path) -> None:
    """Every native file is whole, for x64, and has all its DLLs; and what came from the Python archive is as it was there."""
    try:
        check_native_files(runtime, ("python",))
    except NativeFileError as error:
        raise SystemExit(f"RUNTIME_NOT_COMPLETE\n{error}") from None
    with tarfile.open(archive) as bundle:
        for member in bundle:
            path = runtime / member.name
            if not member.isfile() or not path.is_file() or "__pycache__" in member.name:
                continue
            content = bundle.extractfile(member)
            if content is None or content.read() != path.read_bytes():
                raise SystemExit(f"FILE_DIFFERS_FROM_ARCHIVE {member.name}")
