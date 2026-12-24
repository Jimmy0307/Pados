# SPDX-License-Identifier: AGPL-3.0-only
"""The gate for native Windows files: every .exe, .dll and .pyd that PADOS ships must be a whole 64-bit file, and every DLL
that it imports, also with delay, must be shipped with it or belong to every Windows 10 and 11.

What belongs to Windows is the list below and never what the computer of the build has in System32: there the Visual C++
runtime is usually installed, so that a missing one is not noticed. Python standard library only; runs on every system.
"""
from __future__ import annotations

import re
import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

AMD64 = 0x8664
NATIVE = (".exe", ".dll", ".pyd", ".node")
# Part of every edition of Windows 10 and 11 for x64 (System32), N editions included.
WINDOWS = frozenset(f"{name}.dll" for name in (
    "advapi32", "bcrypt", "bcryptprimitives", "cabinet", "cfgmgr32", "comctl32", "comdlg32", "crypt32", "cryptbase", "dbghelp", "dnsapi", "dxgi", "gdi32",
    "imm32", "iphlpapi", "kernel32", "msi", "msvcrt", "mswsock", "ncrypt", "netapi32", "normaliz", "ntdll", "ole32", "oleaut32", "pdh", "powrprof", "propsys",
    "psapi", "rpcrt4", "secur32", "setupapi", "shell32", "shlwapi", "user32", "userenv", "uxtheme", "version", "winhttp",
    "winmm", "wintrust", "wldap32", "ws2_32"))
API_SET = re.compile(r"api-ms-win-[a-z0-9-]+\.dll")  # Windows maps these names itself; they are no files


class NativeFileError(ValueError):
    """``NATIVE_...`` code, the file and what is wrong with it."""


@dataclass(frozen=True)
class Native:
    machine: int
    imports: frozenset[str]


class _Image:
    def __init__(self, data: bytes) -> None:
        self.data = data
        header = self._unpack("<I", 0x3C)[0] if data[:2] == b"MZ" else -1
        if header < 0 or data[header:header + 4] != b"PE\0\0":
            raise NativeFileError("NATIVE_FILE_BROKEN: no program header")
        self.machine, sections = self._unpack("<HH", header + 4)
        size, = self._unpack("<H", header + 20)
        optional = header + 24
        wide = self._unpack("<H", optional)[0] == 0x20B
        self.base, = self._unpack("<Q", optional + 24) if wide else self._unpack("<I", optional + 28)
        count_at = optional + (108 if wide else 92)
        count, = self._unpack("<I", count_at)
        self.directories = [self._unpack("<II", count_at + 4 + 8 * index) for index in range(min(count, 16))]
        table = optional + size
        self.sections = [self._unpack("<IIII", table + 40 * index + 8) for index in range(sections)]
        for _, _, length, start in self.sections:
            if length and start + length > len(data):
                raise NativeFileError("NATIVE_FILE_BROKEN: the file is cut off")

    def _unpack(self, form: str, at: int) -> tuple[int, ...]:
        try:
            return struct.unpack_from(form, self.data, at)
        except struct.error:
            raise NativeFileError("NATIVE_FILE_BROKEN: the file is cut off") from None

    def _offset(self, address: int) -> int:
        for virtual, start, length, raw in self.sections:
            if start <= address < start + max(virtual, length):
                return address - start + raw
        raise NativeFileError("NATIVE_FILE_BROKEN: an address outside of the file")

    def _name(self, address: int) -> str:
        start = self._offset(address)
        end = self.data.find(b"\0", start, start + 512)
        if end < 0:
            raise NativeFileError("NATIVE_FILE_BROKEN: a name without an end")
        return self.data[start:end].decode("ascii", "replace").lower()

    def names(self, directory: int, size: int, field: int) -> set[str]:
        """The DLL names of one import table: entries of ``size`` bytes, with the address of the name at ``field``."""
        if len(self.directories) <= directory or not self.directories[directory][0]:
            return set()
        found, at = set(), self._offset(self.directories[directory][0])
        while True:
            entry = self._unpack(f"<{size // 4}I", at)
            if not entry[field]:
                return found
            address = entry[field]
            if directory == 13 and not entry[0] & 1:  # the old form of delay-load tables has absolute addresses
                address -= self.base
            found.add(self._name(address))
            at += size


def read_native(path: Path) -> Native:
    image = _Image(path.read_bytes())
    return Native(image.machine, frozenset(image.names(1, 20, 3) | image.names(13, 32, 1)))


def is_windows_part(name: str) -> bool:
    return name in WINDOWS or API_SET.fullmatch(name) is not None


def _reachable(path: Path, root: Path, present: Mapping[Path, frozenset[str]], shared: Iterable[Path]) -> set[str]:
    """Where Windows looks for the DLLs of ``path``: its own folder, that of the program, and the ``NAME.libs`` folder that a
    Python package adds itself (delvewheel)."""
    folders = {path.parent, *shared, *(folder for folder in present if folder.name.endswith(".libs") and folder.parent == root)}
    return {name for folder in folders for name in present.get(folder, frozenset())}


def _site(path: Path) -> Path:
    return next((parent for parent in path.parents if parent.name == "site-packages"), path.parent)


def check_native_files(root: Path, programs: Iterable[str]) -> set[str]:
    """Checks every native file below ``root``; ``programs`` are the folders with the programs that load them. Returns the parts
    of Windows that they use. Raises ``NativeFileError`` with all findings."""
    files = sorted(path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in NATIVE)
    present = {folder: frozenset(path.name.lower() for path in files if path.parent == folder) for folder in {path.parent for path in files}}
    shared, used, wrong = [root / name for name in programs], set(), []
    for path in files:
        name = path.relative_to(root).as_posix()
        try:
            native = read_native(path)
        except NativeFileError as error:
            wrong.append(f"{name}: {error}")
            continue
        if native.machine != AMD64:
            wrong.append(f"{name}: NATIVE_FILE_NOT_X64 (machine 0x{native.machine:04x})")
        outside = native.imports - _reachable(path, _site(path), present, shared)
        used |= {item for item in outside if is_windows_part(item)}
        wrong += [f"{name}: NATIVE_IMPORT_MISSING {item}" for item in sorted(outside) if not is_windows_part(item)]
    if wrong:
        raise NativeFileError("\n".join(wrong))
    return used
