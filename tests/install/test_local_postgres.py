# SPDX-License-Identifier: AGPL-3.0-only
"""The private PostgreSQL, with real servers in temporary folders. They run only where the component was built
(``python packages/installer/build_postgres.py``); the rules that need no server run everywhere."""
from __future__ import annotations

import contextlib
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import psutil
import psycopg
import pytest

from pados.enterprise.key_store import DATABASE, InstallationSecrets
from pados.install import envfile, local_postgres, postgres_cli, postgres_users
from pados.install.home import config_file, ensure_layout
from pados.install.local_postgres import Cluster, Component, PostgresError
from tests.install.memory_keys import in_memory

BUILT = Path(__file__).resolve().parents[2] / "packages" / "installer" / "build" / "postgres"
needs_component = pytest.mark.skipif(os.name != "nt" or not (BUILT / "component.json").is_file(),
                                     reason="the PostgreSQL component is not built")


def test_the_verifier_is_the_one_of_the_standard() -> None:
    """The example of RFC 7677 (SCRAM-SHA-256): user "pencil", 4096 rounds."""
    import base64

    value = local_postgres.scram_verifier("pencil", base64.b64decode("W22ZaJ0SNY7soEsUEjb6gQ=="))
    assert value == ("SCRAM-SHA-256$4096:W22ZaJ0SNY7soEsUEjb6gQ==$WG5d8oPm3OtcPnkdi4Uo7BkeZkBFzpcXkuLmtbsT4qY="
                     ":wfPLwcE6nTWhTAmQ7tl2KeoiWGPlZqQxSrmfPwDl2dU=")


def test_a_failure_says_what_postgresql_said_and_shows_no_verifier(tmp_path: Path) -> None:
    folder = Cluster(tmp_path, Component(tmp_path))
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "postgres-setup.log").write_text(
        "old\nSTATEMENT: ALTER ROLE x PASSWORD 'SCRAM-SHA-256$4096:abc$def:ghi'\ninitdb: error: could not open file\n", encoding="utf-8")
    error = PostgresError("POSTGRES_NOT_CREATED", folder._tail())
    for text in (str(error), postgres_cli.message(error)):
        assert "could not open file" in text and "abc" not in text and "ghi" not in text
    assert str(PostgresError("NO_FREE_PORT")) == "NO_FREE_PORT"


def test_a_port_in_use_is_not_chosen() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        busy = int(taken.getsockname()[1])
        assert local_postgres.free_port(busy) != busy
    assert local_postgres.free_port(busy) == busy


def test_without_the_component_there_is_a_clear_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for value in ("", "relative/postgres", str(tmp_path)):
        monkeypatch.setenv(local_postgres.COMPONENT_VARIABLE, value)
        with pytest.raises(PostgresError, match="POSTGRES_COMPONENT_MISSING"):
            local_postgres.component()


class Any18(Component):
    major = "18"  # type: ignore[assignment]


def test_a_folder_that_no_setup_marked_is_never_stopped_or_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A copy that a person kept, or what an earlier version left: nobody can tell the two apart."""
    cluster, asked = Cluster(tmp_path, Any18(tmp_path)), list[str]()
    mine = cluster.data.parent / "new-deadbeef" / "base" / "1"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")
    (cluster.data.parent / "new-deadbeef" / "postmaster.pid").write_text("1\n", encoding="ascii")
    key = cluster.data.parent / "new-0badcafe.key"
    key.write_text("mine too", encoding="utf-8")
    monkeypatch.setattr(Cluster, "_run", lambda _self, name, *_, **__: asked.append(name) or 1)
    with pytest.raises(PostgresError, match="POSTGRES_NOT_CREATED"):
        cluster.create(in_memory(tmp_path), 0)
    assert mine.read_text(encoding="utf-8") == "mine" and key.read_text(encoding="utf-8") == "mine too"
    assert asked == ["initdb"]
    assert sorted(path.name for path in cluster.data.parent.iterdir()) == ["new-0badcafe.key", "new-deadbeef"]
    assert local_postgres.unproven_staging(tmp_path) == [str(key), str(cluster.data.parent / "new-deadbeef")]


@pytest.mark.parametrize("there", ["folder", "empty folder", "key", "mark"])
def test_a_setup_that_draws_a_name_in_use_takes_another(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, there: str) -> None:
    cluster, made = Cluster(tmp_path, Any18(tmp_path)), list[str]()
    place = cluster.data.parent
    place.mkdir(parents=True)
    mine = place / {"folder": "new-deadbeef/base.txt", "key": "new-deadbeef.key", "mark": "new-deadbeef.mark"}.get(there, "new-deadbeef")
    if there == "empty folder":
        mine.mkdir()
    else:
        mine.parent.mkdir(exist_ok=True)
        mine.write_text("mine", encoding="utf-8")
    drawn = iter(["deadbeef", "deadbeef", "0badcafe"])
    monkeypatch.setattr(local_postgres.secrets, "token_hex", lambda _size: next(drawn))
    monkeypatch.setattr(Cluster, "_run", lambda _self, _name, arguments, **__: made.append(arguments[1]) or 1)
    with pytest.raises(PostgresError, match="POSTGRES_NOT_CREATED"):
        cluster.create(in_memory(tmp_path), 0)
    assert mine.exists() and (mine.is_dir() or mine.read_text(encoding="utf-8") == "mine")
    assert len(made) == 1 and made[0].endswith("new-0badcafe")
    assert [path.name for path in place.iterdir()] == [mine.relative_to(place).parts[0]]


def test_a_marked_folder_whose_server_does_not_stop_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cluster = Cluster(tmp_path, Any18(tmp_path))
    left = cluster.data.parent / "new-0123abcd"
    left.mkdir(parents=True)
    (left / "postmaster.pid").write_text("4\n", encoding="ascii")
    local_postgres.mark_staging(left)
    monkeypatch.setattr(Cluster, "_run", lambda *_, **__: 1)
    monkeypatch.setattr(Cluster, "process", lambda _self, directory=None: (4, 5) if directory == left else None)
    cluster._remove_unfinished()
    assert (left / "postmaster.pid").exists() and local_postgres.unproven_staging(tmp_path) == []
    monkeypatch.setattr(Cluster, "process", lambda _self, directory=None: None)  # its process is gone; the lock file names nobody
    monkeypatch.setattr(Cluster, "_run", lambda *_, **__: pytest.fail("no other program may be stopped"))
    cluster._remove_unfinished()
    assert list(left.parent.iterdir()) == []


def test_data_of_another_major_version_is_never_overwritten(tmp_path: Path) -> None:
    older = tmp_path / "data" / "postgres" / "17"
    older.mkdir(parents=True)
    (older / "PG_VERSION").write_text("17", encoding="ascii")

    class Newer(Component):
        major = "18"  # type: ignore[assignment]

    with pytest.raises(PostgresError, match="POSTGRES_OTHER_VERSION_PRESENT"):
        Cluster(tmp_path, Newer(tmp_path)).create(in_memory(tmp_path), 0)
    assert [path.name for path in older.parent.iterdir()] == ["17"]


def test_a_lock_file_of_another_program_is_not_our_server(tmp_path: Path) -> None:
    cluster = Cluster(tmp_path, Any18(tmp_path))
    cluster.data.mkdir(parents=True)
    (cluster.data / "postmaster.pid").write_text(f"{os.getpid()}\nx\n1\n5432\n", encoding="ascii")
    assert cluster.process() is None and cluster.stop() is False


class CleartextServer:
    """Another program on the port that asks for the password itself, as in the review of the first delivery."""

    def __init__(self) -> None:
        self.received: list[str] = []
        self._server = socket.socket()
        self._server.bind(("127.0.0.1", 0))
        self._server.listen()
        self.port = int(self._server.getsockname()[1])
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            client, _ = self._server.accept()
            try:
                self._ask(client)
            except (OSError, struct.error):
                pass
            client.close()

    def _ask(self, client: socket.socket) -> None:
        def body() -> bytes:
            return client.recv(int(struct.unpack("!I", client.recv(4))[0]) - 4)

        while body()[:4] in (struct.pack("!I", 80877103), struct.pack("!I", 80877104)):  # TLS, GSS
            client.sendall(b"N")
        client.sendall(b"R" + struct.pack("!II", 8, 3))
        if client.recv(1) == b"p":
            self.received.append(body().rstrip(b"\0").decode())


def test_a_program_on_the_port_never_gets_the_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, store = CleartextServer(), in_memory(tmp_path)
    store.set(DATABASE, "SYNTHETIC-DB-PASSWORD")
    with pytest.raises(PostgresError, match="POSTGRES_NOT_ANSWERING"):  # not "wrong password", which would renew it
        Cluster(tmp_path, Component(tmp_path)).accepts(server.port, "SYNTHETIC-DB-PASSWORD")
    with pytest.raises((PostgresError, psycopg.Error)):
        Cluster(tmp_path, Component(tmp_path)).rotate_password(store, server.port, "SYNTHETIC-DB-PASSWORD")
    environment = {**os.environ}
    environment.pop("PGREQUIREAUTH", None)
    envfile.apply_config({"PADOS_DB_MANAGED": "true"}, environment)
    assert environment["PGREQUIREAUTH"] == "scram-sha-256"
    monkeypatch.setenv("PGREQUIREAUTH", environment["PGREQUIREAUTH"])  # the engine, Alembic, pg_dump and pg_restore
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(host="127.0.0.1", port=server.port, user="pados", password="SYNTHETIC-DB-PASSWORD", dbname="x", connect_timeout=5)
    assert server.received == []


@needs_component
def test_pg_dump_does_not_give_the_password_away(monkeypatch: pytest.MonkeyPatch) -> None:
    server = CleartextServer()
    command = [str(BUILT / "bin" / "pg_dump.exe"), "-h", "127.0.0.1", "-p", str(server.port), "-U", "pados", "x"]
    for expected, extra in ((["SYNTHETIC"], {}), ([], {"PGREQUIREAUTH": "scram-sha-256"})):
        server.received.clear()
        subprocess.run(command, env={**os.environ, "PGPASSWORD": "SYNTHETIC", **extra}, capture_output=True, timeout=60, check=False)
        assert server.received == expected


def test_a_server_in_use_is_not_stopped(tmp_path: Path) -> None:
    ensure_layout(tmp_path)
    config_file(tmp_path).write_text("PADOS_DB_MANAGED=true\n", encoding="utf-8")
    other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    postgres_users.add(tmp_path, other.pid)
    try:
        assert postgres_cli.run("stop", tmp_path)["status"] == "IN_USE"
    finally:
        other.kill()
        other.wait()
    assert postgres_users.living(tmp_path) == []  # it ended without saying so


@pytest.fixture(scope="module", params=["plain", "with space 使用者"])
def made(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Cluster, InstallationSecrets]]:
    folder = tmp_path_factory.mktemp("pg") / str(request.param)
    home, programs = folder, BUILT
    if request.param != "plain":  # the setup puts both below the user's profile, whose name can have any characters
        programs = Path(shutil.copytree(BUILT, folder / "Programs" / "postgres"))
        home = folder / "home"
    cluster, store = Cluster(home, Component(programs)), in_memory(home)
    cluster.create(store, local_postgres.free_port())
    yield cluster, store
    cluster.stop()


def _connect(cluster: Cluster, store: InstallationSecrets, port: int, **other: str) -> psycopg.Connection[tuple[object, ...]]:
    password = store.get(DATABASE)
    options = {"host": "127.0.0.1", "user": "pados", "password": password or "", "dbname": "postgres"} | other
    return psycopg.connect(port=port, autocommit=True, connect_timeout=5, **options)  # type: ignore[arg-type]


@needs_component
def test_the_component_is_the_one_that_was_built() -> None:
    Component(BUILT).verify()


@needs_component
def test_only_the_role_of_pados_gets_in_and_it_is_no_superuser(made: tuple[Cluster, InstallationSecrets]) -> None:
    cluster, store = made
    port = cluster.start(0)
    with _connect(cluster, store, port) as connection:
        row = connection.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = 'pados'").fetchone()
        assert row == (False, True, False)
        shown = {name: connection.execute(f"SHOW {name}").fetchone() for name in
                 ("listen_addresses", "password_encryption", "data_checksums", "server_encoding")}
        assert shown == {"listen_addresses": ("127.0.0.1",), "password_encryption": ("scram-sha-256",),
                         "data_checksums": ("on",), "server_encoding": ("UTF8",)}
        connection.execute("DROP DATABASE IF EXISTS pados_try")
        connection.execute("CREATE DATABASE pados_try")
    with _connect(cluster, store, port, dbname="pados_try") as connection:
        connection.execute("CREATE EXTENSION vector")
        connection.execute("CREATE EXTENSION pgcrypto")
        assert connection.execute("SELECT '[1,2]'::vector <-> '[1,3]'::vector").fetchone() == (1.0,)
    for wrong in ({"password": "wrong"}, {"user": "postgres"}):
        with pytest.raises(psycopg.OperationalError):
            _connect(cluster, store, port, **wrong)
    assert {item.laddr.ip for item in psutil.Process(cluster.process()[0]).net_connections() if item.status == "LISTEN"} \
        == {"127.0.0.1"}  # type: ignore[index]


@needs_component
def test_what_a_killed_setup_left_is_cleaned_up(tmp_path: Path) -> None:
    cluster, store = Cluster(tmp_path, Component(BUILT)), in_memory(tmp_path)
    left = tmp_path / "data" / "postgres"
    (left / "new-0123abcd" / "base").mkdir(parents=True)
    (left / "new-0123abcd.key").write_text("first password", encoding="ascii")
    local_postgres.mark_staging(left / "new-0123abcd")
    (left / "new-things of the owner").mkdir()
    cluster.create(store, local_postgres.free_port())
    assert sorted(path.name for path in left.iterdir()) == sorted([cluster.data.name, "new-things of the owner"])
    cluster.stop()


@needs_component
def test_the_database_does_not_need_rights_from_the_folder_above(tmp_path: Path) -> None:
    """What an elevated program makes can belong to the group of administrators alone, and PostgreSQL gives up that group. Here: what is
    made in this folder gets rights for that group only, and the account has them only on the folder itself."""
    from pados.identity.fs_security import current_user_sid

    parent = tmp_path / "data" / "postgres"
    parent.mkdir(parents=True)
    icacls = Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"
    subprocess.run([str(icacls), str(parent), "/inheritance:r", "/grant:r", f"*{current_user_sid()}:F", "*S-1-5-32-544:(OI)(CI)F"],
                   capture_output=True, check=True)
    cluster, store = Cluster(tmp_path, Component(BUILT)), in_memory(tmp_path)
    cluster.create(store, local_postgres.free_port())
    try:
        with _connect(cluster, store, cluster.start(0)) as connection:
            assert connection.execute("SELECT 1").fetchone() == (1,)
    finally:
        cluster.stop()


@needs_component
def test_stop_start_and_a_port_that_was_taken(made: tuple[Cluster, InstallationSecrets]) -> None:
    cluster, store = made
    port = cluster.start(0)
    assert cluster.start(port) == port  # already running
    assert cluster.stop() is True and cluster.process() is None and cluster.stop() is False
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", port))
        taken.listen()
        other = cluster.start(port)
        assert other != port
    _connect(cluster, store, other).close()


@needs_component
@pytest.mark.parametrize("again", [1, 3])
def test_a_port_that_is_taken_after_the_look_at_it(made: tuple[Cluster, InstallationSecrets], monkeypatch: pytest.MonkeyPatch,
                                                   again: int) -> None:
    cluster, store = made
    cluster.stop()
    look, taken = local_postgres.free_port, []

    def taken_at_once(preferred: int = 0) -> int:
        port = look(preferred)
        if len(taken) < again and port not in [other.getsockname()[1] for other in taken]:
            taken.append(socket.create_server(("127.0.0.1", port)))
        return port

    monkeypatch.setattr(local_postgres, "free_port", taken_at_once)
    try:
        port = cluster.start(0)
        assert len(taken) == again and port not in [other.getsockname()[1] for other in taken]
        _connect(cluster, store, port).close()
    finally:
        for other in taken:
            other.close()


@needs_component
def test_data_survives_a_crash(made: tuple[Cluster, InstallationSecrets]) -> None:
    cluster, store = made
    port = cluster.start(0)
    with _connect(cluster, store, port) as connection:
        connection.execute("DROP DATABASE IF EXISTS pados_kept")
        connection.execute("CREATE DATABASE pados_kept")
    with _connect(cluster, store, port, dbname="pados_kept") as connection:
        connection.execute("CREATE TABLE kept (n int)")
        connection.execute("INSERT INTO kept VALUES (7)")
    running = cluster.process()
    assert running is not None
    server = psutil.Process(running[0])
    family = [server, *server.children(recursive=True)]
    for process in family:
        with contextlib.suppress(psutil.NoSuchProcess):  # the others end by themselves when the server is gone
            process.kill()
    assert not psutil.wait_procs(family, timeout=20)[1]
    assert cluster.process() is None
    with _connect(cluster, store, cluster.start(port), dbname="pados_kept") as connection:
        assert connection.execute("SELECT n FROM kept").fetchone() == (7,)


@needs_component
def test_a_rotated_and_a_lost_password(made: tuple[Cluster, InstallationSecrets]) -> None:
    cluster, store = made
    port = cluster.start(0)
    first = store.get(DATABASE) or ""
    cluster.rotate_password(store, port, first)
    second = store.get(DATABASE) or ""
    assert not cluster.accepts(port, first) and cluster.accepts(port, second)
    with pytest.raises(PostgresError, match="POSTGRES_RUNNING"):
        cluster.reset_password(store)
    cluster.stop()
    store.remove(DATABASE)
    cluster.reset_password(store)
    port = cluster.start(port)
    third = store.get(DATABASE) or ""
    assert cluster.accepts(port, third) and not cluster.accepts(port, second)
    texts = b"".join(path.read_bytes() for folder in (cluster.home / "logs", cluster.data / "log")
                     for path in folder.glob("*"))
    assert not any(secret.encode() in texts for secret in (first, second, third))


def _cluster_as_administrator(home: Path, monkeypatch: pytest.MonkeyPatch, said: str) -> Cluster:
    """Its programs only say ``said`` and fail."""
    def run(cluster: Cluster, name: str, arguments: list[str], *, given: str = "", log: Path | None = None) -> int:
        output = log or cluster.home / "logs" / "postgres-setup.log"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(said, encoding="utf-8")
        return -1073741790  # 0xC0000022, as Python gives it on some ways

    class Any18(Component):
        major = "18"  # type: ignore[assignment]

    monkeypatch.setattr(Cluster, "_run", run)
    return Cluster(home, Any18(home))


def test_a_refusal_to_renew_the_password_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = 'Execution of PostgreSQL by a user with administrative permissions is not permitted.\n'
    cluster, store = _cluster_as_administrator(tmp_path, monkeypatch, said), in_memory(tmp_path)
    store.set(DATABASE, "SYNTHETIC-SAVED")
    with pytest.raises(PostgresError, match="POSTGRES_NEEDS_NORMAL_RIGHTS") as refusal:
        cluster.reset_password(store)
    assert store.get(DATABASE) == "SYNTHETIC-SAVED" and "without administrator rights" in postgres_cli.message(refusal.value)


def test_a_program_that_ends_without_a_word_is_named_with_its_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(PostgresError, match="POSTGRES_NOT_CREATED") as failure:
        _cluster_as_administrator(tmp_path, monkeypatch, "").create(in_memory(tmp_path), 0)
    assert "initdb ended with 0xC0000022" in postgres_cli.message(failure.value)


@pytest.mark.parametrize("slow", ["pg_ctl", "pg_isready"])
def test_our_own_server_that_still_repairs_its_data_is_no_other_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, slow: str) -> None:
    """pg_ctl or pg_isready runs into its time while the server has the port already."""
    class Any18(Component):
        major = "18"  # type: ignore[assignment]

    started: list[list[str]] = []
    listening: list[socket.socket] = []

    def run(cluster: Cluster, name: str, arguments: list[str], *, given: str = "", log: Path | None = None) -> int:
        if name == "pg_ctl":
            started.append(arguments)
            port = int(arguments[-1].removeprefix("-p "))
            if not listening:
                listening.append(socket.create_server(("127.0.0.1", port)))
                created = int(psutil.Process().create_time())
                (cluster.data / "postmaster.pid").write_text(f"{os.getpid()}\nx\n{created}\n{port}\n", encoding="ascii")
        if name == slow:
            raise PostgresError("POSTGRES_TIMEOUT", slow)
        return 0

    cluster = Cluster(tmp_path, Any18(tmp_path))
    cluster.data.mkdir(parents=True)
    (cluster.data / "PG_VERSION").write_text("18", encoding="ascii")
    monkeypatch.setattr(Cluster, "_run", run)
    monkeypatch.setattr(psutil.Process, "name", lambda _: "postgres.exe")
    try:
        with pytest.raises(PostgresError, match="POSTGRES_TIMEOUT") as failure:
            cluster.start(0)
    finally:
        for server in listening:
            server.close()
    assert failure.value.detail == slow and len(started) == 1


@needs_component
def test_every_database_is_utf8_with_vectors_wherever_the_programs_lie(made: tuple[Cluster, InstallationSecrets]) -> None:
    cluster, store = made
    port = cluster.start(0)
    with _connect(cluster, store, port) as connection:
        kinds = connection.execute("SELECT datname, pg_encoding_to_char(encoding), datistemplate, datallowconn FROM pg_database "
                                   "WHERE datname IN ('postgres', 'template0', 'template1') ORDER BY datname").fetchall()
        assert kinds == [("postgres", "UTF8", False, True), ("template0", "UTF8", True, False), ("template1", "UTF8", True, True)]
        connection.execute("CREATE DATABASE text_check")
    with _connect(cluster, store, port, dbname="text_check") as connection:
        connection.execute("CREATE EXTENSION vector")
        row = connection.execute("SELECT getdatabaseencoding(), upper('é'), length('驗收'), '[1,2]'::vector <-> '[1,2]'").fetchone()
        connection.execute("SELECT * FROM pg_available_extensions")
    assert row == ("UTF8", "É", 2, 0.0)
