# SPDX-License-Identifier: AGPL-3.0-only
"""Finds a language server a person installed, and keeps the copy that PADOS uses.

The copy is what a person allows: its SHA-256 is in the list, in each approval, and is compared before each use. An update of
the installed program changes nothing in PADOS until it is allowed again. Nothing is downloaded and nothing is started here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from pados.dev_factory.sandbox.toolchain import readable_inside
from pados.dev_factory.tree import is_link
from pados.operability.host_program import find_program, lies_in
from pados.packs.language_servers.servers import (
    GUARD,
    GUARD_SOURCE,
    NODE,
    PACKAGE,
    KnownServer,
    platform_package,
)

FILES_MAX, BYTES_MAX, DESCRIPTION_MAX = 30_000, 600 * 1024 * 1024, 1024 * 1024
_VERSION = re.compile(r"([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?:[-+][0-9A-Za-z.+-]{1,40})?")


class ServerNotUsable(Exception):
    """``code`` is closed; ``detail`` names what is missing or where it was looked for."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Installed:
    server: KnownServer
    version: str
    package: Path  # what is copied
    node: Path | None


def _version_in(folder: Path, package: str) -> str:
    """The version a package states, when it is this package."""
    place = folder / "package.json"
    try:
        if place.stat().st_size > DESCRIPTION_MAX:
            raise ValueError("too large")
        said = json.loads(place.read_text(encoding="utf-8"))
        version = str(said["version"])
        if said["name"] != package or not _VERSION.fullmatch(version):
            raise ValueError("another package")
    except (OSError, ValueError, KeyError, TypeError):
        raise ServerNotUsable("LANGUAGE_SERVER_PACKAGE_INVALID", package) from None
    return version


def _package_folder(server: KnownServer) -> Path:
    """The npm package beside the first of its commands on the PATH. The command itself is not read: two packages may bring
    a command of the same name."""
    for command in server.launchers:
        found = find_program(command)
        if found is None:
            continue
        beside = Path(found).parent
        for modules in (beside / "node_modules", beside.parent / "lib" / "node_modules"):
            if (modules / server.package / "package.json").is_file():
                return modules / server.package
    raise ServerNotUsable("LANGUAGE_SERVER_NOT_INSTALLED", server.install)


def _native_part(folder: Path) -> Path:
    name = platform_package()
    for modules in (folder / "node_modules", folder.parent):
        if (modules / "@typescript" / name / "package.json").is_file():
            return modules / "@typescript" / name
    raise ServerNotUsable("LANGUAGE_SERVER_PACKAGE_INVALID", f"@typescript/{name}")


def find(server: KnownServer, folder: Path | None = None) -> Installed:
    """``folder``: the package itself, when a person names it instead of the PATH."""
    if folder is not None and not folder.is_absolute():
        raise ServerNotUsable("LANGUAGE_SERVER_FOLDER_NOT_ABSOLUTE")
    package = (folder or _package_folder(server)).resolve()
    version = _version_in(package, server.package)
    parts = _VERSION.fullmatch(version)
    if parts is None or tuple(map(int, parts.groups())) < server.minimum:
        raise ServerNotUsable("LANGUAGE_SERVER_TOO_OLD", f"{version} < {'.'.join(map(str, server.minimum))}")
    if server.native:
        part = _native_part(package)
        if _version_in(part, f"@typescript/{part.name}") != version:
            raise ServerNotUsable("LANGUAGE_SERVER_PACKAGE_INVALID", part.name)
        return Installed(server, version, part, None)
    node = find_program("node")
    if node is None:
        raise ServerNotUsable("LANGUAGE_SERVER_NEEDS_NODE")
    return Installed(server, version, package, Path(node).resolve())


def outside_of(found: Installed, projects: tuple[Path, ...]) -> None:
    """A program that lies in a project folder is not one the person installed."""
    if any(lies_in(place, projects) for place in (found.package, *([found.node] if found.node else []))):
        raise ServerNotUsable("LANGUAGE_SERVER_LIES_IN_A_PROJECT")


def _files(folder: Path) -> Iterator[Path]:
    def failed(error: OSError) -> None:
        raise ServerNotUsable("LANGUAGE_SERVER_COPY_FAILED") from error

    for here, names, files in os.walk(folder, onerror=failed):
        names.sort()
        for name in [*names, *files]:
            if is_link(Path(here) / name):
                raise ServerNotUsable("LANGUAGE_SERVER_PACKAGE_HAS_LINKS", name)
        for name in sorted(files):
            if not stat.S_ISREG(os.lstat(Path(here) / name).st_mode):
                raise ServerNotUsable("LANGUAGE_SERVER_PACKAGE_HAS_LINKS", name)
            yield Path(here) / name


def digest_of(folder: Path) -> str:
    """Over every path and content of a copy."""
    listed = []
    for path in _files(folder):
        with path.open("rb") as stream:
            listed.append(f"{path.relative_to(folder).as_posix()}\0{hashlib.file_digest(stream, 'sha256').hexdigest()}\n")
    return hashlib.sha256("".join(sorted(listed)).encode("utf-8", "surrogatepass")).hexdigest()


def _copy_package(source: Path, target: Path) -> None:
    count = size = 0
    for path in _files(source):
        count, size = count + 1, size + path.stat().st_size
        if count > FILES_MAX or size > BYTES_MAX:
            raise ServerNotUsable("LANGUAGE_SERVER_COPY_FAILED", "size")
        place = target / path.relative_to(source)
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, place)
        if os.access(path, os.X_OK):
            place.chmod(0o755)


def keep(found: Installed, copies: Path) -> tuple[Path, str]:
    """A copy that every sandbox may read, and its SHA-256. The folder is named by it."""
    building = copies / f"{found.server.name}.{uuid4().hex[:8]}.building"
    building.mkdir(parents=True)
    try:
        readable_inside(building)
        _copy_package(found.package, building / PACKAGE)
        if found.node is not None:
            shutil.copyfile(found.node, building / NODE)
            (building / NODE).chmod(0o755)
            (building / GUARD).write_text(GUARD_SOURCE, encoding="utf-8", newline="\n")
        digest = digest_of(building)
        target = copies / f"{found.server.name}-{digest[:16]}"
        if target.exists() and digest_of(target) != digest:
            shutil.rmtree(target)
        if not target.exists():
            building.rename(target)
        return target, digest
    except OSError:
        raise ServerNotUsable("LANGUAGE_SERVER_COPY_FAILED") from None
    finally:
        shutil.rmtree(building, ignore_errors=True)


def discard(copies: Path, name: str, keeping: Path | None = None) -> None:
    """Removes the copies of one server, except the one in use now."""
    pattern = re.compile(rf"{re.escape(name)}(?:-[0-9a-f]{{16}}|\.[0-9a-f]{{8}}\.building)")
    for place in copies.iterdir() if copies.is_dir() else ():
        if pattern.fullmatch(place.name) and place != keeping and not is_link(place):
            shutil.rmtree(place, ignore_errors=True)
