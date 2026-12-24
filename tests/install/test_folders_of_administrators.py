# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS in a process with administrator rights: what it leaves for the account, and its private database. The hosted Windows runner has
such a process, and packaging.yml fails there when one of these tests is skipped."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pados.enterprise.key_store import DATABASE, InstallationSecrets
from pados.identity import private_folders
from pados.identity.private_folders import closed_folders, make_private_folder
from pados.install import desktop, local_postgres, postgres_cli
from pados.install.local_postgres import Cluster, Component, PostgresError
from tests.install.memory_keys import in_memory
from tests.install.test_closed_folders import _elevated, _options
from tests.install.test_desktop import FakeProgram, _installed, program
from tests.install.test_local_postgres import BUILT, _connect

__all__ = ["program"]  # a fixture of the other module
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not _elevated(), reason="needs a process with administrator rights")


def _old_folder(folder: Path) -> Path:
    """What Python makes for mode 0700. Windows can be set up so that the account owns it; then the group is named here."""
    folder.mkdir(mode=0o700)
    subprocess.run(["icacls", str(folder), "/setowner", "*S-1-5-32-544"], check=True, capture_output=True)
    assert private_folders._is_of_administrators(private_folders.access_list(folder)), private_folders.access_list(folder)
    return folder


def _has_the_account(folder: Path) -> bool:
    """The same entries as a new folder of PADOS has: Windows writes some accounts as two letters and not as a number."""
    new = folder.with_name("new-for-comparison")
    make_private_folder(new)
    first, second = (set(re.findall(r"\([^()]*\)", private_folders.access_list(path))) for path in (folder, new))
    new.rmdir()
    return first == second and len(first) == 3


def test_an_elevated_run_repairs_what_an_earlier_one_left(tmp_path: Path) -> None:
    make_private_folder(tmp_path / "home")
    old = _old_folder(tmp_path / "home" / "backups")
    assert closed_folders(tmp_path / "home", repair=True) == [] and _has_the_account(old)


def test_a_start_of_pados_as_administrator_repairs_it(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    (home / "backups").rmdir()
    old = _old_folder(home / "backups")
    assert desktop.cmd_start(program, _options())["status"] == "RUNNING" and _has_the_account(old)


def _use(cluster: Cluster, store: InstallationSecrets, port: int) -> None:
    with _connect(cluster, store, port) as connection:
        assert connection.execute("SELECT 1").fetchone() == (1,)


def test_an_administrator_can_make_and_use_the_database_but_not_renew_a_lost_password(tmp_path: Path) -> None:
    """The folder above belongs to the administrators alone, as Python makes it with mode 0700."""
    home = _old_folder(tmp_path / "home")
    cluster, store = Cluster(home, Component(BUILT)), in_memory(home)
    try:
        cluster.create(store, local_postgres.free_port())
        _use(cluster, store, cluster.start(0))
        assert cluster.stop() is True
        saved = store.get(DATABASE) or ""
        for lost in ("", "SYNTHETIC-OF-ANOTHER-COMPUTER"):
            store.set(DATABASE, lost) if lost else store.remove(DATABASE)
            with pytest.raises(PostgresError, match="POSTGRES_NEEDS_NORMAL_RIGHTS") as refusal:
                cluster.reset_password(store)
            assert (store.get(DATABASE) or "") == lost and "without administrator rights" in postgres_cli.message(refusal.value)
        store.set(DATABASE, saved)
        _use(cluster, store, cluster.start(0))  # the server still knows the password from before
    finally:
        cluster.stop()


def test_programs_that_only_administrators_can_read_are_named_and_copied_ones_work(tmp_path: Path) -> None:
    """PostgreSQL gives up the rights of an administrator and then reads its own programs. A folder that the setup makes gets its rights
    from the folder above, so the account can read it, whoever owns it. A folder that Python makes with mode 0700 does not."""
    closed = _old_folder(tmp_path / "closed")
    home = tmp_path / "home"
    make_private_folder(home)
    broken = Cluster(home, Component(Path(shutil.copytree(BUILT, closed / "postgres"))))
    subprocess.run(["icacls", str(closed), "/setowner", "*S-1-5-32-544", "/T", "/Q"], check=True, capture_output=True)
    with pytest.raises(PostgresError, match="POSTGRES_NOT_CREATED") as failure:
        broken.create(in_memory(home), local_postgres.free_port())
    assert "initdb ended with 0x" in failure.value.detail, failure.value.detail
    profile = tmp_path / "profile 使用者"
    make_private_folder(profile)  # rights as in a profile: SYSTEM, the administrators and the account, for all that is made inside
    cluster, store = Cluster(home, Component(Path(shutil.copytree(BUILT, profile / "Programs" / "postgres")))), in_memory(home)
    try:
        cluster.create(store, local_postgres.free_port())
        _use(cluster, store, cluster.start(0))
    finally:
        cluster.stop()
