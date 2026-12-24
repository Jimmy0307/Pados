# SPDX-License-Identifier: AGPL-3.0-only
"""Private folders give the account itself a right, so that what an elevated run made can be used by the next normal start."""
from __future__ import annotations

import asyncio
import re
import stat
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pados.identity import private_folders
from pados.identity.private_folders import FolderOfAdministrators, closed_folders, make_private_folder

SOURCE = Path(__file__).resolve().parents[2] / "src" / "pados"
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="access lists exist on Windows only")
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="modes exist on POSIX only")


def _elevated() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _entries(path: Path) -> list[tuple[str, str, str]]:
    from pados.identity.private_folders import access_list

    return re.findall(r"\(A;([A-Z]*);(\w+);;;([^)]+)\)", access_list(path).partition("D:")[2])


def _user() -> str:
    from pados.identity.fs_security import current_user_sid

    return current_user_sid()


# --- the places that make one ---------------------------------------------------------------------------------------

def _backup_target(root: Path) -> Path:
    from pados.install.backup_targets import _new_directory

    _new_directory(root / "a" / "restored")
    return root / "a" / "restored"


def _backup_set(root: Path) -> Path:
    """The folder of a backup set, seen from inside: a set that is not finished is removed again."""
    from pados.install import backup

    seen: list[Path] = []

    def write(_settings: object, _client: object, folder: Path, *_rest: object) -> dict[str, object]:
        seen.append(folder)
        return {}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backup, "_write_set", write)
        patch.setattr(backup, "stores_of", lambda _settings: ({}, []))
        backup.create(SimpleNamespace(), root / "a" / "set", tools=SimpleNamespace())  # type: ignore[arg-type]
    return seen[0]


def _update_backups(root: Path) -> Path:
    from pados.install import database, update_safety

    lane = SimpleNamespace(lane="core", state=next(iter(update_safety._WITH_DATA)))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(database, "managed_lanes", lambda _settings: ["core"])
        patch.setattr(database, "lane_status", lambda _settings, _lane: lane)
        patch.setattr(update_safety.backup, "create", lambda *_a, **_k: {"bytes": 0})
        patch.setattr(update_safety.backup, "verify", lambda _path: None)
        update_safety.save(SimpleNamespace(model_copy=lambda update: None), root, "1")  # type: ignore[arg-type]
    return root / update_safety.FOLDER


def _credential_files(root: Path) -> Path:
    from pados.install import credentials

    credentials.file_store(root).set(credentials.DATABASE, "synthetic-value")
    return root / "config" / "credentials"


def _release(root: Path) -> Path:
    from pados.release.staging import stage_release

    (root / "source").mkdir()
    (root / "source" / "a.txt").write_text("x", encoding="ascii")
    stage_release(root / "source", root / "a" / "staging")
    return next((root / "a" / "staging").glob("stage-*"))


def _durable(root: Path) -> Path:
    from pados.lifecycle.locking import ensure_durable_dir

    ensure_durable_dir(root / "a" / "ledger")
    return root / "a"


def _knowledge(root: Path) -> Path:
    from pados.project_knowledge.staging import Staging

    async def blocks() -> AsyncIterator[bytes]:
        yield b"text"

    staging, job = Staging(root / "a" / "staging"), uuid4()
    try:
        asyncio.run(staging.receive(job, SimpleNamespace(max_bytes=10, name="txt", signatures=()), blocks()))  # type: ignore[arg-type]
    except Exception:  # only the folder matters here
        pass
    return staging.root


def _remote_ledger(root: Path) -> Path:
    from pados.remote.ledger import IntentLedger

    return IntentLedger(root / "a" / "ledger" / "intents.jsonl").path.parent


def _remote_document(root: Path) -> Path:
    from pados.remote.own_config import write_document

    write_document(root / "a" / "remote" / "remote.json", {})
    return root / "a" / "remote"


def _agent_keys(root: Path) -> Path:
    from pados.machines.ssh import OpenSshProbe

    OpenSshProbe._agent_key_files(root, ["ssh-ed25519 AAAA"])
    return root / "agent_keys"


def _temporary(root: Path) -> Path:
    """What is moved out of a temporary folder keeps the list that it got there."""
    with private_folders.private_temporary_folder("new-", root) as folder:
        (folder / "e").mkdir()
        (folder / "e").replace(root / "engine")
    return root / "engine"


PLACES: tuple[Callable[[Path], Path], ...] = (
    _backup_target, _backup_set, _update_backups, _credential_files, _release, _durable, _knowledge, _remote_ledger, _remote_document, _agent_keys, _temporary)


@WINDOWS_ONLY
@pytest.mark.parametrize("place", PLACES, ids=lambda item: item.__name__.strip("_"))
def test_every_place_gives_the_account_itself_a_right(place: Callable[[Path], Path], tmp_path: Path) -> None:
    made = place(tmp_path)
    found = {sid for _, rights, sid in _entries(made) if rights == "FA"}
    assert found == {_user(), "SY", "BA"}, (made, _entries(made))


# --- the function ---------------------------------------------------------------------------------------------------

@WINDOWS_ONLY
def test_what_is_made_inside_inherits_it_and_nobody_else_has_access(tmp_path: Path) -> None:
    folder = tmp_path / "x" / "private"
    make_private_folder(folder, parents=True)
    (folder / "inside").mkdir()
    (folder / "inside" / "file").write_text("x", encoding="ascii")
    assert "D:P" in private_folders.access_list(folder)
    assert sorted(_entries(folder)) == sorted([("OICI", "FA", _user()), ("OICI", "FA", "SY"), ("OICI", "FA", "BA")])
    assert {(rights, sid) for _, rights, sid in _entries(folder / "inside" / "file")} == {("FA", _user()), ("FA", "SY"), ("FA", "BA")}


@POSIX_ONLY
def test_the_mode_is_0700(tmp_path: Path) -> None:
    make_private_folder(tmp_path / "x" / "private", parents=True)
    assert stat.S_IMODE((tmp_path / "x" / "private").stat().st_mode) == 0o700


def test_it_answers_like_mkdir(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        make_private_folder(tmp_path / "no" / "x")
    make_private_folder(tmp_path / "x")
    make_private_folder(tmp_path / "x", exist_ok=True)
    with pytest.raises(FileExistsError):
        make_private_folder(tmp_path / "x")
    (tmp_path / "file").write_text("", encoding="ascii")
    with pytest.raises(FileExistsError):
        make_private_folder(tmp_path / "file", exist_ok=True)


# --- what an earlier elevated run left ------------------------------------------------------------------------------

def test_only_the_list_of_python_with_the_administrators_as_owner_is_repaired() -> None:
    of_python = "(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)"
    known = private_folders._is_of_administrators
    assert known(f"O:BAD:P{of_python}") and known(f"O:BAD:PAI{of_python}")
    for other in (f"O:S-1-5-21-1-2-3-1001D:P{of_python}", f"O:BAD:{of_python}", f"O:BAD:P{of_python}(A;OICI;FR;;;WD)",
                  "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", f"O:BAD:P{of_python}(D;;FA;;;WD)"):
        assert not known(other), other


@WINDOWS_ONLY
def test_a_repair_reaches_what_is_inside(tmp_path: Path) -> None:
    folder = tmp_path / "old"
    folder.mkdir(mode=0o700)  # the list that Python writes
    (folder / "file").write_text("x", encoding="ascii")
    assert _user() not in {sid for _, _, sid in _entries(folder)}
    private_folders._give_to_account(folder)
    for path in (folder, folder / "file"):
        assert {sid for _, _, sid in _entries(path)} == {_user(), "SY", "BA"}


@WINDOWS_ONLY
@pytest.mark.skipif(not _elevated(), reason="needs a process with administrator rights; the hosted Windows runner has them")
def test_an_elevated_run_repairs_what_an_earlier_one_left(tmp_path: Path) -> None:
    make_private_folder(tmp_path / "home")
    old = tmp_path / "home" / "backups"
    old.mkdir(mode=0o700)
    if not private_folders.access_list(old).startswith("O:BA"):
        pytest.skip("on this Windows the account and not the group owns what an elevated program makes")
    assert closed_folders(tmp_path / "home", repair=True) == []
    assert _user() in {sid for _, _, sid in _entries(old)}


@WINDOWS_ONLY
def test_a_folder_that_cannot_be_opened_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    closed = tmp_path / "home" / "backups"
    closed.mkdir(parents=True)
    (tmp_path / "home" / "runtime" / "large").mkdir(parents=True)
    scandir = private_folders.os.scandir

    def refuse(path: Path) -> object:
        if Path(path) == closed:
            raise PermissionError(13, "Permission denied")
        assert "runtime" not in str(path)
        return scandir(path)

    monkeypatch.setattr(private_folders.os, "scandir", refuse)
    for repair in (False, True):
        assert closed_folders(tmp_path / "home", repair=repair) == [closed]
    with pytest.raises(FolderOfAdministrators) as caught:
        make_private_folder(closed, exist_ok=True)
    assert caught.value.code == "FOLDER_OF_ADMINISTRATORS"


# --- nobody goes around it ------------------------------------------------------------------------------------------

def test_no_other_code_makes_a_folder_with_mode_0700() -> None:
    allowed = {
        "identity/private_folders.py", "identity/fs_security.py",  # the POSIX side of the two functions
        "execution/safe_fs.py",  # POSIX only: dir_fd
        "dev_factory/sandbox/toolchain.py",  # turns the mode off inside the container
    }
    making = re.compile(r"mkdir\([^\n]*(?:0o700|448)")
    found = {path.relative_to(SOURCE).as_posix() for path in SOURCE.rglob("*.py") if making.search(path.read_text(encoding="utf-8"))}
    assert found <= allowed, "use pados.identity.private_folders.make_private_folder"


def test_a_new_use_of_a_temporary_folder_is_looked_at() -> None:
    """``tempfile`` makes folders with mode 0700. That is right only for what the same run removes again."""
    removed_by_the_same_run = {
        "dev_factory/agents.py", "dev_factory/cli.py", "dev_factory/pull_request.py", "dev_factory/sandbox/linux.py",
        "dev_factory/sandbox/windows.py", "factory_desk/plans.py", "identity/private_folders.py", "install/backup_targets.py",
        "mcp_gateway/containment.py", "packs/document_intelligence/materialize.py", "product_loop/codex_provider.py",
        "release/package.py", "sandbox/adapter.py"}
    making = re.compile(r"\b(?:mkdtemp|TemporaryDirectory)\(")
    found = {path.relative_to(SOURCE).as_posix() for path in SOURCE.rglob("*.py") if making.search(path.read_text(encoding="utf-8"))}
    assert found <= removed_by_the_same_run, "content that stays: private_temporary_folder"
