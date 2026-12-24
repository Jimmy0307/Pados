# SPDX-License-Identifier: AGPL-3.0-only
"""The gate for native files, with small programs made here: it knows what belongs to Windows from its own list, not from the
computer that runs the build."""
from __future__ import annotations

import hashlib
import json
import struct
import tarfile
from pathlib import Path

import pytest

from tests.release_supply_chain.windows_program import ROOT, module

native_files, file_list, digest_chain = module("native_files"), module("file_list"), module("digest_chain")
VIRTUAL, RAW = 0x1000, 0x400


def program(imports: tuple[str, ...] = (), delayed: tuple[str, ...] = (), machine: int = 0x8664) -> bytes:
    """A 64-bit program file with one section that holds the import tables."""
    section, names = bytearray(4096), 0x800
    for table, size, field, found in ((0, 20, 12, imports), (0x400, 32, 4, delayed)):
        for index, name in enumerate(found):
            at = table + size * index
            if size == 32:
                struct.pack_into("<I", section, at, 1)
            struct.pack_into("<I", section, at + field, VIRTUAL + names)
            section[names:names + len(name) + 1] = name.encode() + b"\0"
            names += len(name) + 1
    optional = bytearray(240)
    struct.pack_into("<H", optional, 0, 0x20B)
    struct.pack_into("<Q", optional, 24, 0x140000000)
    struct.pack_into("<I", optional, 108, 16)
    struct.pack_into("<II", optional, 112 + 8, VIRTUAL if imports else 0, 1)
    struct.pack_into("<II", optional, 112 + 8 * 13, VIRTUAL + 0x400 if delayed else 0, 1)
    header = b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, len(optional), 0)
    table = b".rdata\0\0" + struct.pack("<IIII", len(section), VIRTUAL, len(section), RAW) + bytes(16)
    return (header + optional + table).ljust(RAW, b"\0") + bytes(section)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "python" / "Lib" / "site-packages" / "greenlet").mkdir(parents=True)
    (tmp_path / "python" / "python.exe").write_bytes(program(("KERNEL32.dll", "api-ms-win-crt-heap-l1-1-0.dll", "python312.dll")))
    (tmp_path / "python" / "python312.dll").write_bytes(program(("VCRUNTIME140.dll",)))
    (tmp_path / "python" / "vcruntime140.dll").write_bytes(program(("KERNEL32.dll",)))
    return tmp_path


def test_a_library_of_this_computer_does_not_count_as_a_part_of_windows(folder: Path) -> None:
    """How it was missed: greenlet needs MSVCP140.dll, and most computers have it in System32."""
    greenlet = folder / "python" / "Lib" / "site-packages" / "greenlet" / "_greenlet.cp312-win_amd64.pyd"
    greenlet.write_bytes(program(("MSVCP140.dll", "python312.dll")))
    with pytest.raises(native_files.NativeFileError, match=r"_greenlet.*NATIVE_IMPORT_MISSING msvcp140\.dll"):
        native_files.check_native_files(folder, ("python",))
    (folder / "python" / "msvcp140.dll").write_bytes(program())
    assert native_files.check_native_files(folder, ("python",)) == {"kernel32.dll", "api-ms-win-crt-heap-l1-1-0.dll"}


def test_nothing_that_is_installed_separately_is_on_the_list_of_windows() -> None:
    separate = ("msvcp", "vcruntime", "concrt", "vcomp", "mfc", "atl1", "python", "libssl", "libcrypto", "ucrtbased")
    assert not [name for name in native_files.WINDOWS if name.startswith(separate)]
    assert not native_files.is_windows_part("msvcp140.dll") and not native_files.is_windows_part("api-ms-win-..\\x.dll")


def test_libraries_loaded_with_delay_are_checked_too(folder: Path) -> None:
    (folder / "python" / "late.dll").write_bytes(program(("KERNEL32.dll",), delayed=("absent.dll",)))
    with pytest.raises(native_files.NativeFileError, match=r"late\.dll: NATIVE_IMPORT_MISSING absent\.dll"):
        native_files.check_native_files(folder, ("python",))


def test_a_folder_of_another_package_is_not_searched_except_the_shared_ones(folder: Path) -> None:
    site = folder / "python" / "Lib" / "site-packages"
    (site / "one").mkdir()
    (site / "one" / "one.pyd").write_bytes(program(("helper-1234.dll",)))
    (site / "two").mkdir()
    (site / "two" / "helper-1234.dll").write_bytes(program())
    with pytest.raises(native_files.NativeFileError, match="helper-1234"):
        native_files.check_native_files(folder, ("python",))
    (site / "two").rename(site / "two.libs")  # what delvewheel makes, and the package adds to the search itself
    native_files.check_native_files(folder, ("python",))


@pytest.mark.parametrize(("content", "code"), [
    (program(machine=0x14C), "NATIVE_FILE_NOT_X64"), (program()[:1000], "NATIVE_FILE_BROKEN"), (b"", "NATIVE_FILE_BROKEN"),
    (b"MZ truncated", "NATIVE_FILE_BROKEN"), (b"not a program at all" * 9, "NATIVE_FILE_BROKEN")])
def test_a_file_that_windows_could_not_load_ends_the_build(folder: Path, content: bytes, code: str) -> None:
    (folder / "python" / "python312.dll").write_bytes(content)
    with pytest.raises(native_files.NativeFileError, match=rf"python/python312\.dll: {code}"):
        native_files.check_native_files(folder, ("python",))


def test_the_file_list_names_every_difference(folder: Path) -> None:
    file_list.write(folder, {"kernel32.dll"})
    listed = file_list.read(folder)
    assert len(listed) == 3 and file_list.differences(folder, listed) == []
    (folder / "python" / "vcruntime140.dll").write_bytes(b"")
    (folder / "python" / "python.exe").unlink()
    (folder / "python" / "version.dll").write_bytes(b"planted")
    assert file_list.differences(folder, listed) == ["changed: python/vcruntime140.dll", "extra: python/version.dll", "missing: python/python.exe"]
    text = (folder / file_list.NAME).read_text(encoding="ascii")
    (folder / file_list.NAME).write_text(text.replace("python.exe", "python.exf"), encoding="ascii")
    with pytest.raises(file_list.FileListError):
        file_list.read(folder)


def test_a_file_that_changes_between_the_steps_of_the_build_breaks_the_chain(folder: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    packages = tmp_path_factory.mktemp("packages")
    with tarfile.open(packages / "pados-ai-cli-1.0.0.tgz", "w:gz") as archive:
        archive.add(folder, "package")
    before = digest_chain.package_files(packages, "pados-ai-cli")
    payload = {name: digest for name, (_, digest) in file_list.entries(folder).items()}
    assert digest_chain._same("step", before, payload)["files"] == 3
    with pytest.raises(digest_chain.ChainBroken, match="python312"):
        digest_chain._same("step", before, {**payload, "python/python312.dll": hashlib.sha256(b"").hexdigest()})
    file_list.write(folder, set())
    expected = file_list.sha256_file(folder / file_list.NAME)
    (folder / "install.txt").touch()
    assert digest_chain.compare_installed(expected, folder)["equal"]
    (folder / "python" / "python312.dll").write_bytes(b"other")
    with pytest.raises(digest_chain.ChainBroken, match="installed folder"):
        digest_chain.compare_installed(expected, folder)


def test_the_cpp_runtime_has_one_version_and_is_in_the_inventory() -> None:
    import sys

    sys.path.insert(0, str(ROOT / "packages" / "scripts"))
    try:
        import cpp_runtime
        import runtime_sbom
    finally:
        sys.path.remove(str(ROOT / "packages" / "scripts"))
    item = json.loads((ROOT / "packages" / "installer" / "components.json").read_text(encoding="utf-8"))["components"]["vcruntime"]
    record = {key: item[key] for key in ("version", "url", "sha256", "license")}
    assert item["version"] in " ".join(cpp_runtime.notice(record)) and cpp_runtime.notice(None) == []
    document = runtime_sbom.runtime_sbom({"name": "@pados-ai/runtime-win32-x64", "version": "1.0.0"},
                                         {"version": "3.12.0", "sha256": "0" * 64, "distribution": "x"}, [], {}, web=False,
                                         timestamp="2026-01-01T00:00:00Z", cpp=record)
    (found,) = [part for part in document["components"] if part["name"] == "vcruntime"]
    assert found["hashes"][0]["content"] == item["sha256"] and found["version"] == item["version"]
