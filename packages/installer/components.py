# SPDX-License-Identifier: AGPL-3.0-only
"""The pinned third-party parts of the Windows installer: fetch, check, unpack. Python 3.12 standard library only.

``components.json`` names every file by address and SHA-256. A file with another digest is deleted and ends the build.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
COMPONENTS_FILE = HERE / "components.json"
CACHE = HERE / "cache"
WINDOWS_TAR = Path("C:/Windows/System32/tar.exe")  # the only tar of a plain Windows that reads zstd archives


def pinned() -> dict[str, dict[str, str]]:
    document = json.loads(COMPONENTS_FILE.read_text(encoding="utf-8"))
    components: dict[str, dict[str, str]] = document["components"]
    return components


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(name: str, cache: Path = CACHE) -> Path:
    """The component's file, downloaded once. The digest is checked on every use, also of a cached file."""
    item = pinned()[name]
    suffix = "".join(Path(item["url"]).suffixes[-1:]) if Path(item["url"]).suffix in {".zip", ".conda"} else ".tar.gz"
    target = cache / f"{name}-{item['version']}{suffix}"
    if not target.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(target.suffix + ".partial")
        with urllib.request.urlopen(item["url"], timeout=600) as response, partial.open("wb") as out:  # noqa: S310
            shutil.copyfileobj(response, out)
        partial.replace(target)
    actual = sha256_file(target)
    if actual != item["sha256"]:
        target.unlink()
        raise SystemExit(f"SHA256_MISMATCH {name}: {actual} is not {item['sha256']}")
    return target


def unpack_conda(package: Path, destination: Path) -> Path:
    """A ``.conda`` file is a zip with two zstd archives; returns the directory that holds both contents."""
    destination.mkdir(parents=True)
    with zipfile.ZipFile(package) as outer:
        names = [name for name in outer.namelist() if name.endswith(".tar.zst") and "/" not in name]
        for name in names:
            outer.extract(name, destination)
    for name in names:
        subprocess.run([str(WINDOWS_TAR), "-xf", name], cwd=destination, check=True, capture_output=True)
        (destination / name).unlink()
    return destination


def tree_digest(root: Path, skip: frozenset[str]) -> dict[str, Any]:
    """The digest over (path, size, SHA-256) of every file; ``packages/cli/lib/runtime.js`` computes the same."""
    index, total = hashlib.sha256(), 0
    names = sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())
    kept = [name for name in names if name not in skip]
    for name in kept:
        path = root / name
        size = path.stat().st_size
        total += size
        index.update(f"{name}\0{size}\0{sha256_file(path)}\n".encode())
    return {"count": len(kept), "bytes": total, "digest": index.hexdigest()}
