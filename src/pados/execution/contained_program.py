# SPDX-License-Identifier: AGPL-3.0-only
"""The program files a contained document worker may read on Windows: private, read-only copies.

An AppContainer cannot open anything in a user profile, and PADOS, its Python and Tesseract may be installed there.
Changing the access list of an installation is out of the question, so the files a worker needs are copied once into the
cache of the installation (a PADOS that runs from its source has its own, in the checkout), where every container may read them and none may write. They are program files and language data;
no document, record or setting is ever copied here.

A copy is named by the facts of its sources (paths, sizes, times), so an update makes a new one, and it is compared with
its sources before this process uses it for the first time. Whoever uses a copy marks it until its process ends. A process that
makes or finds its copy removes the others of the same kind that no process has marked, so one of each kind is left.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import os
import re
import shutil
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Final

import psutil  # type: ignore[import-untyped]

from pados.execution import container_leftovers
from pados.execution.app_container import ALL_CONTAINERS, admit
from pados.execution.windows_job import ContainmentError
from pados.install.home import own_folder
from pados.logging_config import get_logger

NOT_PREPARED: Final = "PROGRAM_COPY_FAILED"
_LOG = get_logger("pados.execution")
_FORMAT: Final = "1"
# Whose modules the document workers import besides the standard library and PADOS itself. An optional one may be missing.
DISTRIBUTIONS: Final = ("pypdf", "pillow", "cryptography", "cffi", "pypdfium2")
_SKIP_FOLDERS: Final = frozenset({"site-packages", "test", "tests", "idlelib", "turtledemo", "tkinter", "ensurepip"})
_SKIP_FILES: Final = frozenset({"sitecustomize.py", "usercustomize.py"})  # they would run in every worker
_COPY = re.compile(r"(?P<copy>(?P<kind>python|engine|data)-[0-9a-f]{24})(\.(?P<process>[0-9]+)\.(building|gone))?")
_LOCK = threading.Lock()
_READY: set[Path] = set()  # the copies this process compared with their sources

Sources = dict[str, Path]  # place in the copy: the file it comes from


def cache_folder() -> Path:
    return own_folder("cache") / "contained"


def _files(root: Path, place: str) -> Iterator[tuple[str, Path]]:
    for folder, names, files in os.walk(root):
        names[:] = sorted(name for name in names if name not in _SKIP_FOLDERS)
        inside = Path(folder).relative_to(root)
        for name in sorted(files):
            if name not in _SKIP_FILES:
                yield (Path(place) / inside / name).as_posix(), Path(folder) / name


def _modules(distribution: str) -> list[str]:
    """The top-level modules it installed, by its own record: a new version may bring another one."""
    try:
        files = importlib.metadata.distribution(distribution).files or ()
    except importlib.metadata.PackageNotFoundError:
        return []
    tops = {file.parts[0] for file in files if len(file.parts) > 1 or file.suffix in {".py", ".pyd"}}
    return sorted({top.split(".")[0] for top in tops if not top.endswith((".dist-info", ".data")) and top[0] not in "._"
                   or top.startswith("_cffi")} - {"__pycache__"})


def _package(name: str) -> Iterator[tuple[str, Path]]:
    spec = importlib.util.find_spec(name)
    if spec is None or spec.origin is None:
        return
    origin = Path(spec.origin)
    if spec.submodule_search_locations:
        yield from _files(origin.parent, f"Lib/site-packages/{name}")
    else:
        yield f"Lib/site-packages/{origin.name}", origin


def _python_sources() -> Sources:
    base = Path(sys.base_prefix)
    found = {item.name: item for item in sorted(base.iterdir()) if item.is_file()
             and (item.name.lower() == "python.exe" or item.suffix.lower() == ".dll")}
    found.update(_files(base / "DLLs", "DLLs"))
    found.update(_files(base / "Lib", "Lib"))
    for name in (*(module for item in DISTRIBUTIONS for module in _modules(item)), "pados"):
        found.update(_package(name))
    return found


def _metadata() -> dict[str, str]:
    """PADOS's own entry points, which name the packs a worker loads."""
    own = importlib.metadata.distribution("pados")
    place = f"Lib/site-packages/pados-{own.version}.dist-info"
    return {f"{place}/{name}": own.read_text(name) or "" for name in ("METADATA", "entry_points.txt")}


def _facts(sources: Sources, texts: dict[str, str]) -> str:
    digest = hashlib.sha256(_FORMAT.encode())
    for place, path in sorted(sources.items()):
        info = path.stat()
        digest.update(f"{place}|{path}|{info.st_size}|{info.st_mtime_ns}\n".encode("utf-8", "surrogatepass"))
    for place, content in sorted(texts.items()):
        digest.update(f"{place}|{content}\n".encode())
    return digest.hexdigest()[:24]


def _whole(copy: Path, sources: Sources, texts: dict[str, str]) -> bool:
    try:
        return copy.is_dir() and all((copy / place).stat().st_size == path.stat().st_size for place, path in sources.items()) \
            and all((copy / place).read_text(encoding="utf-8") == content for place, content in texts.items())
    except (OSError, ValueError):
        return False


def _build(copy: Path, sources: Sources, texts: dict[str, str]) -> None:
    building = copy.with_name(f"{copy.name}.{os.getpid()}.building")
    shutil.rmtree(building, ignore_errors=True)
    building.mkdir(parents=True)
    try:
        admit(building, ALL_CONTAINERS, write=False)  # before the first file, which inherits it
        for place, path in sources.items():
            target = building / place
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            info = path.stat()
            os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))  # compiled Python files name the time of their source
        for place, content in texts.items():
            (building / place).parent.mkdir(parents=True, exist_ok=True)
            (building / place).write_text(content, encoding="utf-8", newline="\n")
        if copy.is_dir() and not _whole(copy, sources, texts):
            _remove(copy)
        try:
            building.rename(copy)
        except OSError:  # another PADOS was faster
            if not _whole(copy, sources, texts):
                raise
    finally:
        shutil.rmtree(building, ignore_errors=True)


def _mark(copy: Path) -> str:
    """The name that says a process uses this copy: one for each place, because two installations can have equal copies."""
    return f"pados.copy.{hashlib.sha256(os.path.normcase(copy).encode('utf-8', 'surrogatepass')).hexdigest()[:32]}"


def _remove(copy: Path) -> None:
    """Renamed first: Windows refuses that while a worker still uses a file of it, and then nothing is lost."""
    gone = copy.with_name(f"{copy.name.split('.')[0]}.{os.getpid()}.gone")
    try:
        copy.rename(gone)
    except OSError:
        return
    shutil.rmtree(gone, ignore_errors=True)


def _remove_unused(used: Path) -> None:
    """The other copies of this kind that no process has marked, and what a killed process left half done."""
    kind = used.name.split("-")[0]
    for item in used.parent.iterdir():
        found = _COPY.fullmatch(item.name)
        if found is None or found["kind"] != kind or item == used:
            continue
        if found["process"] is not None:
            if not psutil.pid_exists(int(found["process"])):
                shutil.rmtree(item, ignore_errors=True)
        elif not container_leftovers.in_use(_mark(item)):
            _remove(item)


def _prepared(kind: str, sources: Sources, texts: dict[str, str]) -> Path:
    copy = cache_folder() / f"{kind}-{_facts(sources, texts)}"
    if copy not in _READY or not copy.is_dir():
        container_leftovers.hold(_mark(copy))  # first, so that another process leaves it alone from now on
        if not _whole(copy, sources, texts):
            _build(copy, sources, texts)
        _READY.add(copy)
        _remove_unused(copy)
    return copy


def _guarded(kind: str, sources: Callable[[], Sources], texts: Callable[[], dict[str, str]] = dict) -> Path:
    try:
        with _LOCK:
            return _prepared(kind, sources(), texts())
    except (OSError, ValueError, importlib.metadata.PackageNotFoundError) as exc:
        _LOG.warning("contained_program.not_prepared", program=kind, error_type=type(exc).__name__)
        raise ContainmentError(NOT_PREPARED) from None


_python: dict[Path, Path] = {}


def python() -> Path:
    """The interpreter for a worker of PADOS. Its sources are read once in each process, which itself runs from them."""
    cache = cache_folder()
    known = _python.get(cache)
    if known is None or not known.is_file():
        known = _guarded("python", _python_sources, _metadata) / "python.exe"
        _python[cache] = known
    return known


def engine(executable: Path) -> Path:
    """An engine: the program and the libraries beside it."""
    def sources() -> Sources:
        return {item.name: item for item in sorted(executable.parent.iterdir())
                if item.is_file() and (item == executable or item.suffix.lower() == ".dll")}

    return _guarded("engine", sources) / executable.name


def data(folder: Path, names: Sequence[str], folders: Sequence[str]) -> Path:
    """The named files of ``folder`` and everything in its named folders. A file that is missing is left out: the engine
    says what it lacks."""
    def sources() -> Sources:
        found = {name: folder / name for name in names if (folder / name).is_file()}
        for name in folders:
            found.update(_files(folder / name, name))
        return found

    return _guarded("data", sources)
