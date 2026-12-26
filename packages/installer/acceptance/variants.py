# SPDX-License-Identifier: AGPL-3.0-only
"""Two more versions of the packages for the acceptance run: an older one, whose operational schema is one revision behind,
and a newer one, whose migration fails. Both are made from the real packages; they are test material, never a release."""
from __future__ import annotations

import ctypes
import json
import re
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import file_list  # noqa: E402
from components import sha256_file, tree_digest  # noqa: E402

_HEAD = re.compile(r'^OPERATIONAL_REVISION_DEFAULT = "([^"]+)"$', re.MULTILINE)
BROKEN = "20991231_9999"
_ATTRIBUTES, _SHARE_ALL, _EXISTING, _FOLDER_TOO, _THE_LINK_ITSELF = 0x80, 7, 3, 0x02000000, 0x00200000
OLDER_VERSION, BROKEN_VERSION = "0.0.9-alpha.1", "0.9.0-alpha.1"
MIGRATION = '''"""A migration that fails, for the acceptance run."""
from alembic import op

revision = "%s"
down_revision = "%s"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE left_by_the_broken_update (id integer)")
    op.get_bind().commit()
    op.execute("SELECT 1 / 0")


def downgrade() -> None:
    raise RuntimeError
'''


def last_migration(app: Path) -> tuple[str, str, Path]:
    """The newest operational revision of the packages, the one before it, and its file."""
    heads = _HEAD.findall((app / "src" / "pados" / "config.py").read_text(encoding="utf-8"))
    for path in (app / "migrations" / "versions").glob("*.py"):
        named = dict(re.findall(r'^(revision|down_revision)\b[^=\n]*= "([^"]+)"$', path.read_text(encoding="utf-8"), re.MULTILINE))
        if [named.get("revision")] == heads and "down_revision" in named:
            return heads[0], named["down_revision"], path
    raise SystemExit(f"OPERATIONAL_HEAD_NOT_FOUND {heads}")


def _new_head(app: Path, new: str) -> None:
    config = app / "src" / "pados" / "config.py"
    text = _HEAD.sub(f'OPERATIONAL_REVISION_DEFAULT = "{new}"', config.read_text(encoding="utf-8"))
    config.write_text(text, encoding="utf-8", newline="\n")
    for compiled in (config.parent / "__pycache__").glob("config.*.pyc"):
        compiled.unlink()  # the packaged bytecode is used without a look at the source


def _older(app: Path) -> None:
    _, before, path = last_migration(app)
    _new_head(app, before)
    path.unlink()


def _broken(app: Path) -> None:
    head, _, _ = last_migration(app)
    _new_head(app, BROKEN)
    (app / "migrations" / "versions" / f"{BROKEN}_broken.py").write_text(MIGRATION % (BROKEN, head), encoding="utf-8", newline="\n")


def _repack(source: Path, target: Path, version: str, change: Callable[[Path], None] | None) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        with tarfile.open(source) as archive:
            archive.extractall(folder, filter="data")
        package = Path(folder) / "package"
        document = json.loads((package / "package.json").read_text(encoding="utf-8"))
        document["version"] = version
        if change is not None:
            app = package / "runtime" / "app"
            change(app)
            manifest_file = app / "runtime-manifest.json"
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            manifest["package_version"] = version
            runtime, own = package / "runtime", "app/runtime-manifest.json"
            each = {name: [size, digest] for name, (size, digest) in file_list.entries(runtime).items() if name != own}
            manifest["files"] = {**tree_digest(runtime, frozenset({own})), "each": each}
            manifest_file.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        else:
            document["optionalDependencies"] = {name: version for name in document["optionalDependencies"]}
        (package / "package.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")
        with tarfile.open(target, "w:gz", compresslevel=1) as archive:
            archive.add(package, "package")
    target.with_name(target.name + ".sha256").write_text(f"{sha256_file(target)}  {target.name}\n", encoding="ascii")


def make(packages: Path, out: Path, name: str) -> Path:
    """The two packages as version ``older`` or ``broken``, in ``out``."""
    version, change = {"older": (OLDER_VERSION, _older), "broken": (BROKEN_VERSION, _broken)}[name]
    out.mkdir(parents=True)
    for prefix, edit in (("pados-ai-cli", None), ("pados-ai-runtime-win32-x64", change)):
        source = next(iter(packages.glob(f"{prefix}-[0-9]*.tgz")))
        _repack(source, out / f"{prefix}-{version}.tgz", version, edit)
    return out


def entries(label: str, folder: Path) -> dict[str, str]:
    """Names, sizes and times below ``folder``, each by its name: shows that a test did not touch it, or what changed. Reads no content.
    The size of a folder says nothing: Windows answers 4096 or 0 for the same one, depending on how it is asked. Its times say more."""
    if not folder.is_dir():
        return {label: "ABSENT"}
    return {label: "THERE", **{f"{label}/{path.name}": _said(path) for path in folder.iterdir()}}


def _said(path: Path) -> str:
    status = path.stat()
    return f"{'folder' if path.is_dir() else status.st_size}|{status.st_mtime_ns}|{_changed(path)}"


def _changed(path: Path) -> int:
    """The time that NTFS sets itself at every change of names, content, rights or marks. No program sets it back by the way."""
    if sys.platform != "win32":
        return path.stat().st_ctime_ns
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateFileW(str(path), _ATTRIBUTES, _SHARE_ALL, None, _EXISTING, _FOLDER_TOO | _THE_LINK_ITSELF, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        times = (ctypes.c_longlong * 5)()  # FILE_BASIC_INFO: created, read, written, changed, attributes
        if not kernel32.GetFileInformationByHandleEx(handle, 0, times, ctypes.sizeof(times)):
            raise ctypes.WinError(ctypes.get_last_error())
        return times[3]
    finally:
        kernel32.CloseHandle(handle)
