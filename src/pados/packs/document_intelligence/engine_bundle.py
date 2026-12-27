# SPDX-License-Identifier: AGPL-3.0-only
"""The inference engine as an optional folder of unpacked, pinned wheels: unpack, verify, make importable.

The release package does not contain it. ``ENGINES`` (embedding_component.py) pins for each platform the wheels and the
digest of the whole unpacked folder. That digest is computed from the wheels before a release
(scripts/models/lock_embedding_engine.py), so the folder is compared with a value that ships with PADOS and not with a
file that lies next to it. Any extra, missing or changed file closes the engine.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import os
import shutil
import stat
import sys
import threading
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

MODULES: Final = ("numpy", "tokenizers", "onnxruntime")
MAX_ENTRIES: Final = 5000
MAX_UNPACKED: Final = 512 * 1024 * 1024
_CHUNK: Final = 1024 * 1024
_CACHE: Final = "__pycache__"
_LOCK = threading.Lock()
_ACTIVE: set[str] = set()


class EngineError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TreeState:
    digest: str
    files: int
    size: int


def _member(info: zipfile.ZipInfo) -> PurePosixPath:
    """The checked place of one archive member; the archive's own hash was already checked."""
    name = info.filename
    path = PurePosixPath(name)
    if (not name.isascii() or "\\" in name or ":" in name or "\0" in name or path.is_absolute()
            or any(part in ("", ".", "..") for part in name.rstrip("/").split("/"))
            or path.parts[0].endswith(".data") or stat.S_ISLNK(info.external_attr >> 16)):
        raise EngineError("ENGINE_ARCHIVE_REFUSED")
    return path


def _members(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, PurePosixPath]]:
    found = [(info, _member(info)) for info in archive.infolist() if not info.is_dir()]
    if len(found) > MAX_ENTRIES or sum(info.file_size for info, _ in found) > MAX_UNPACKED:
        raise EngineError("ENGINE_ARCHIVE_REFUSED")
    return found


def unpack(wheels: Sequence[Path], target: Path) -> None:
    """Write every member of the verified wheels below ``target``. Two wheels may not write the same file."""
    for wheel in wheels:
        try:
            with zipfile.ZipFile(wheel) as archive:
                for info, place in _members(archive):
                    path = target.joinpath(*place.parts)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, path.open("xb") as out:
                        shutil.copyfileobj(source, out, _CHUNK)
        except (zipfile.BadZipFile, FileExistsError, NotImplementedError, EOFError):
            raise EngineError("ENGINE_ARCHIVE_REFUSED") from None


def _files(root: Path) -> Iterator[tuple[str, Path]]:
    for folder, names, files in os.walk(root, followlinks=False):
        names[:] = [name for name in names if name != _CACHE]
        for name in (*names, *files):
            path = Path(folder, name)
            if path.is_symlink() or path.is_junction():
                raise EngineError("ENGINE_FILES_CHANGED")
        for name in files:
            path = Path(folder, name)
            yield path.relative_to(root).as_posix(), path


def _record(name: str, size: int, digest: str) -> bytes:
    return f"{name}\0{size}\0{digest}\n".encode()


def tree_state(root: Path) -> TreeState:
    """Digest over the name, size and hash of every file. Python's own caches are left out (``activate`` drops them)."""
    index, total = hashlib.sha256(), 0
    found = sorted(_files(root))
    for name, path in found:
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                size += len(chunk)
                digest.update(chunk)
        total += size
        index.update(_record(name, size, digest.hexdigest()))
    return TreeState(index.hexdigest(), len(found), total)


def _drop_caches(root: Path) -> None:
    for folder, names, _ in os.walk(root, followlinks=False):
        if any(Path(folder, name).is_symlink() or Path(folder, name).is_junction() for name in names):
            raise EngineError("ENGINE_FILES_CHANGED")  # os.walk goes into a junction: nothing is deleted behind one
        if _CACHE in names:
            names.remove(_CACHE)
            shutil.rmtree(Path(folder, _CACHE))


def runtime_library_missing() -> bool:
    """ONNX Runtime on Windows needs Microsoft's C++ runtime, which is not part of the wheel. The packaged PADOS has it beside
    its Python, where Windows looks first; a source checkout needs it in Windows."""
    if sys.platform != "win32":
        return False
    folders = (Path(sys.base_prefix), Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32"))
    return not all(any((folder / name).is_file() for folder in folders)
                   for name in ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140_1.dll"))


def installed_elsewhere() -> bool:
    """A source checkout with the ``document-intelligence`` extra already has the engine."""
    return all(importlib.util.find_spec(name) is not None for name in MODULES)


def activate(root: Path, expected: str) -> None:
    """Verify the folder and import the engine from it, once in this process. The folder goes to the end of the module
    path: it can add modules, and it can never replace one of PADOS or of Python."""
    with _LOCK:
        if str(root) in _ACTIVE:
            return
        writes_caches = sys.dont_write_bytecode
        try:
            if tree_state(root).digest != expected:
                raise EngineError("ENGINE_FILES_CHANGED")
            _drop_caches(root)  # only now: ``root`` may lead to another disk, and in a folder that is not the engine nothing is deleted
            sys.dont_write_bytecode = True
            sys.path.append(str(root))
            importlib.invalidate_caches()
            for name in MODULES:
                importlib.import_module(name)
        except EngineError:
            raise
        except Exception:  # noqa: BLE001 - whatever a native library raises, the answer is a closed code
            if str(root) in sys.path:
                sys.path.remove(str(root))
            raise EngineError("ENGINE_LOAD_FAILED") from None
        finally:
            sys.dont_write_bytecode = writes_caches
        _ACTIVE.add(str(root))


def active(root: Path) -> bool:
    """Whether this process, the worker, imported the engine from ``root``."""
    return str(root) in _ACTIVE
