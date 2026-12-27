# SPDX-License-Identifier: AGPL-3.0-only
"""The private PostgreSQL of an installation: made, started and stopped by PADOS, for this Windows account only.

It belongs to one ``PADOS_HOME`` (``data/postgres/<major>``), listens on 127.0.0.1 at a port of its own, and is never a
Windows service. Another PostgreSQL on the computer is neither used nor touched: every call names our own programs and
our own data directory.

* The database role ``pados`` owns the PADOS databases and is no superuser. The superuser ``postgres`` cannot sign in at
  all: ``pg_hba.conf`` names only ``pados``.
* The password is random and is kept by the operating system (``pados.enterprise.key_store``). If it is lost (another
  computer, another Windows account, a reset Windows password) a new one is set in single-user mode, which only the
  owner of the data directory can start. The data stays.
* After a crash or a power failure PostgreSQL repairs itself from its log at the next start.

The programs come from the installer package (``PADOS_POSTGRES_DIR``). Without them PADOS uses the PostgreSQL that the
owner names, as before.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.enterprise.key_store import DATABASE, InstallationSecrets
from pados.identity.fs_security import create_private_file, make_private_directory
from pados.install.config_edit import write_text
from pados.install.envfile import OS_STORE_REF
from pados.lifecycle.atomic_replace import replace_with_retry

COMPONENT_VARIABLE = "PADOS_POSTGRES_DIR"
MANAGED_KEY = "PADOS_DB_MANAGED"
MANIFEST = "component.json"
ROLE = "pados"
HOST = "127.0.0.1"
AUTHENTICATION = "scram-sha-256"  # the only one our server asks for; another program on the port may ask for the password itself
PASSWORD_REF = OS_STORE_REF
_SECONDS = 120
_SCRAM_ROUNDS = 4096
_REPAIR_SECONDS = 600
_LOG_TAIL = 4096
_PORT_TRIES = 5
_START_DIFFERENCE = 120  # seconds between the start of the process and the time it writes into its lock file
_HBA = f"# Written by PADOS. Only the role of PADOS, only from this computer, only with its password.\n" \
       f"host all {ROLE} {HOST}/32 scram-sha-256\n"
_STAGING = re.compile(r"new-[0-9a-f]{8}")
_STAGING_MARK, _STAGING_SCHEMA = ".mark", "pados.install.postgres-staging.v1"
_SETUP_HBA = f"host all postgres {HOST}/32 scram-sha-256\n"
_CONFIGURATION = f"""
# Added by PADOS.
listen_addresses = '{HOST}'
unix_socket_directories = ''
password_encryption = 'scram-sha-256'
logging_collector = on
log_directory = 'log'
log_filename = 'postgresql-%a.log'
log_truncate_on_rotation = on
log_rotation_age = 1d
log_rotation_size = 0
log_statement = 'none'
log_min_error_statement = 'panic'
log_parameter_max_length_on_error = 0
"""


# initdb hands paths of the program folder to the server as SQL text in the code page of Windows. A UTF-8 cluster refuses
# them when, say, the account name is Chinese. So initdb makes a cluster without an encoding, and these statements replace
# its databases by UTF-8 ones, before anybody uses it.
_UTF8 = "ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8'"
_UTF8_TEMPLATES = (
    "ALTER DATABASE template1 IS_TEMPLATE false", "DROP DATABASE template1",
    f"CREATE DATABASE template1 TEMPLATE template0 {_UTF8} IS_TEMPLATE true",
    "ALTER DATABASE template0 IS_TEMPLATE false", "DROP DATABASE template0",
    "CREATE DATABASE template0 TEMPLATE template1 IS_TEMPLATE true ALLOW_CONNECTIONS false",
    "REVOKE CREATE, TEMPORARY ON DATABASE template0, template1 FROM PUBLIC",
)
_UTF8_MAINTENANCE = ("DROP DATABASE postgres", "CREATE DATABASE postgres TEMPLATE template0")


class PostgresError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Component:
    """The PostgreSQL programs of the package."""

    root: Path

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    def program(self, name: str) -> str:
        path = self.bin / (f"{name}.exe" if os.name == "nt" else name)
        if not path.is_file():
            raise PostgresError("POSTGRES_COMPONENT_INCOMPLETE", name)
        return usable_path(self.bin) + os.sep + path.name

    def manifest(self) -> dict[str, Any]:
        try:
            document: dict[str, Any] = json.loads((self.root / MANIFEST).read_text(encoding="utf-8"))
            str(document["postgresql"]["version"]), str(document["files"]["digest"])
        except (OSError, ValueError, KeyError, TypeError):
            raise PostgresError("POSTGRES_COMPONENT_INCOMPLETE", MANIFEST) from None
        return document

    @property
    def major(self) -> str:
        return str(self.manifest()["postgresql"]["version"]).split(".")[0]

    def verify(self) -> None:
        """Every file is the one the build recorded. It finds damage and a mixed-up copy, not a forger who also
        rewrites the manifest: that is what the checksum of the download is for."""
        index = hashlib.sha256()
        names = sorted(path.relative_to(self.root).as_posix() for path in self.root.rglob("*") if path.is_file())
        for name in names:
            if name != MANIFEST:
                raw = (self.root / name).read_bytes()
                index.update(f"{name}\0{len(raw)}\0{hashlib.sha256(raw).hexdigest()}\n".encode())
        if not hmac.compare_digest(index.hexdigest(), str(self.manifest()["files"]["digest"])):
            raise PostgresError("POSTGRES_COMPONENT_CHANGED")


def component() -> Component:
    named = os.environ.get(COMPONENT_VARIABLE, "").strip()
    if not named or not Path(named).is_absolute() or not (Path(named) / MANIFEST).is_file():
        raise PostgresError("POSTGRES_COMPONENT_MISSING")
    return Component(Path(named))


def scram_verifier(password: str, salt: bytes | None = None) -> str:
    """What PostgreSQL stores for a password (RFC 5802), so that no statement ever contains the password itself."""
    used = salt or secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), used, _SCRAM_ROUNDS)
    stored = hashlib.sha256(hmac.digest(salted, b"Client Key", "sha256")).digest()
    server = hmac.digest(salted, b"Server Key", "sha256")

    def text(raw: bytes) -> str:
        return base64.b64encode(raw).decode("ascii")

    return f"SCRAM-SHA-256${_SCRAM_ROUNDS}:{text(used)}${text(stored)}:{text(server)}"


def free_port(preferred: int = 0) -> int:
    """``preferred`` when nothing listens there, otherwise a port the system gives out."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if sys.platform == "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind((HOST, candidate))
            except OSError:
                continue
            return int(probe.getsockname()[1])
    raise PostgresError("NO_FREE_PORT")


def usable_path(path: Path) -> str:
    """The path as the PostgreSQL programs can read it: on Windows they know only the characters of the system's code
    page. A folder with other characters is named by its short name, if the drive has one."""
    text = str(path)
    if sys.platform != "win32" or _in_code_page(text):
        return text
    import ctypes

    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(text, buffer, len(buffer))
    if not length or not _in_code_page(buffer.value):
        raise PostgresError("POSTGRES_PATH_NOT_SUPPORTED")
    return buffer.value


def _in_code_page(text: str) -> bool:
    try:
        return text.encode("mbcs", errors="strict").decode("mbcs") == text
    except UnicodeError:
        return False


def mark_staging(staging: Path) -> None:
    """Beside the folder, because ``initdb`` wants an empty one, and only after this setup made it. Without the mark nothing is
    stopped or deleted: a person can have kept a copy under such a name."""
    with staging.with_name(staging.name + _STAGING_MARK).open("x", encoding="utf-8") as file:
        file.write(json.dumps({"schema": _STAGING_SCHEMA, "folder": staging.name}))


def _is_marked(staging: Path) -> bool:
    try:
        mark = json.loads(staging.with_name(staging.name + _STAGING_MARK).read_text(encoding="utf-8"))
        return bool(mark["schema"] == _STAGING_SCHEMA and mark["folder"] == staging.name)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def unproven_staging(home: Path) -> list[str]:
    """Folders and key files named like those of a setup, without its mark: of an earlier version, or of a person."""
    return sorted(str(path) for path in (home / "data" / "postgres").glob("new-*")
                  if _STAGING.fullmatch(path.name.removesuffix(".key")) and not _is_marked(path.with_name(path.name.removesuffix(".key"))))


@dataclass(frozen=True)
class Cluster:
    home: Path
    programs: Component

    @property
    def data(self) -> Path:
        return self.home / "data" / "postgres" / self.programs.major

    @property
    def exists(self) -> bool:
        return (self.data / "PG_VERSION").is_file()

    def _run(self, name: str, arguments: list[str], *, given: str = "", log: Path | None = None) -> int:
        """Run one program without a window. It writes to a file and not to a pipe: the server it starts keeps the
        handle open for as long as it runs."""
        output = log or self.home / "logs" / "postgres-setup.log"
        output.parent.mkdir(parents=True, exist_ok=True)
        # Nothing of a developer's environment (PGDATA, PGPORT, PGOPTIONS, ...) reaches these programs, and libraries are
        # looked for next to the program and in Windows only.
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith(("PG", "PADOS_")) and key.upper() != "PATH"}
        system = Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32"
        environment["PATH"] = os.pathsep.join([str(self.programs.bin), *([str(system)] if os.name == "nt" else ["/usr/bin", "/bin"])])
        with output.open("ab") as stream:
            try:
                return subprocess.run(
                    [self.programs.program(name), *arguments], cwd=self.programs.bin, env=environment, stdout=stream,
                    stderr=stream, timeout=_SECONDS, check=False, input=given.encode("ascii"),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
            except subprocess.TimeoutExpired:
                raise PostgresError("POSTGRES_TIMEOUT", name) from None
            except OSError as error:
                raise PostgresError("POSTGRES_NOT_STARTED", type(error).__name__) from None

    # -- making one -----------------------------------------------------------------------------------------------
    def create(self, store: InstallationSecrets, port: int) -> None:
        """A new cluster, complete or not at all: it is made beside its place and moved there at the end."""
        older = sorted(path.name for path in self.data.parent.glob("[0-9]*") if (path / "PG_VERSION").is_file())
        if older:
            raise PostgresError("POSTGRES_OTHER_VERSION_PRESENT", ",".join(older))
        self.data.parent.mkdir(parents=True, exist_ok=True)
        self._remove_unfinished()
        staging = self._new_staging()
        superuser = secrets.token_urlsafe(32)  # used for the next seconds only and never stored
        secret_file = staging.with_name(staging.name + ".key")
        try:
            with os.fdopen(create_private_file(secret_file), "w", encoding="ascii") as handle:
                handle.write(superuser + "\n")
            status = self._run("initdb", ["-D", usable_path(staging.parent) + os.sep + staging.name, "-U", "postgres", "-A", "scram-sha-256",
                                          "--pwfile", usable_path(secret_file), "-E", "SQL_ASCII", "--locale=C", "--data-checksums"])
            if status != 0:
                # Windows can end it before its first word: when it has given up the rights of an administrator and may not read its files.
                raise PostgresError("POSTGRES_NOT_CREATED", f"{self._tail()}\ninitdb ended with 0x{status & 0xFFFFFFFF:X}".strip())
        except BaseException:
            self._discard(staging)
            raise
        finally:
            secret_file.unlink(missing_ok=True)
        try:
            with (staging / "postgresql.conf").open("a", encoding="ascii") as handle:
                handle.write(_CONFIGURATION)
            (staging / "pg_hba.conf").write_text(_SETUP_HBA, encoding="ascii")
            self._make_role(staging, store, superuser, port)
            (staging / "pg_hba.conf").write_text(_HBA, encoding="ascii")
            replace_with_retry(staging, self.data)
            staging.with_name(staging.name + _STAGING_MARK).unlink(missing_ok=True)
        except BaseException:
            self._discard(staging)
            raise

    def _new_staging(self) -> Path:
        """A folder that this run made, with its mark. Under a name in use, by whoever, nothing is made or marked."""
        while True:
            staging = self.data.parent / f"new-{secrets.token_hex(4)}"
            if any(os.path.lexists(staging.with_name(staging.name + end)) for end in ("", ".key", _STAGING_MARK)):
                continue
            # For the account itself, whatever the folder above allows. PostgreSQL gives up the rights of an administrator before it opens
            # a file, and what a program with these rights makes can belong to the group of administrators alone.
            with contextlib.suppress(FileExistsError):
                make_private_directory(staging, exist_ok=False)
                mark_staging(staging)
                return staging

    def _remove_unfinished(self) -> None:
        """What a killed ``create`` left beside the place of the cluster: a server that may run, its files, its first key."""
        for path in sorted(self.data.parent.glob("new-*" + _STAGING_MARK)):
            staging = path.with_name(path.name.removesuffix(_STAGING_MARK))
            if _STAGING.fullmatch(staging.name) and _is_marked(staging):
                self._discard(staging)

    def _discard(self, staging: Path) -> None:
        """A folder that this or an earlier setup made. While its server runs it stays, and so does its mark for the next try."""
        if self.process(staging) is not None:  # only then: ``pg_ctl`` would stop whatever has the number in an old lock file now
            self._stop(staging, "immediate")
            if self.process(staging) is not None:
                return
        shutil.rmtree(staging, ignore_errors=True)
        staging.with_name(staging.name + ".key").unlink(missing_ok=True)
        if not staging.exists():
            staging.with_name(staging.name + _STAGING_MARK).unlink(missing_ok=True)

    def _make_role(self, directory: Path, store: InstallationSecrets, superuser: str, port: int) -> None:
        import psycopg
        from psycopg import sql

        password = secrets.token_urlsafe(32)
        port = self._start_on_a_free_port(directory, port)
        try:
            for database, statements in (("postgres", _UTF8_TEMPLATES), ("template1", _UTF8_MAINTENANCE)):
                with psycopg.connect(host=HOST, port=port, user="postgres", password=superuser, dbname=database,
                                     autocommit=True, connect_timeout=10, require_auth=AUTHENTICATION) as connection:
                    for statement in statements:
                        connection.execute(sql.SQL(statement))
            with psycopg.connect(host=HOST, port=port, user="postgres", password=superuser, dbname="postgres",
                                 autocommit=True, connect_timeout=10, require_auth=AUTHENTICATION) as connection:
                connection.execute(sql.SQL("CREATE ROLE {} LOGIN CREATEDB NOSUPERUSER PASSWORD {}").format(
                    sql.Identifier(ROLE), sql.Literal(scram_verifier(password))))
        except psycopg.Error as error:
            raise PostgresError("POSTGRES_NOT_CREATED", f"{type(error).__name__} {error.sqlstate or ''}".strip()) from None
        self._stop(directory, "fast")
        store.set(DATABASE, password)

    # -- running it ----------------------------------------------------------------------------------------------
    def _start(self, directory: Path, port: int) -> None:
        if self._run("pg_ctl", ["start", "-D", usable_path(directory), "-w", "-t", str(_SECONDS - 20), "-s",
                                "-o", f"-p {port}"]) != 0:
            raise PostgresError("POSTGRES_NOT_STARTED", self._tail())
        # After a crash the old lock file can look like a finished start to pg_ctl while the repair still runs.
        deadline = time.monotonic() + _REPAIR_SECONDS
        while self._run("pg_isready", ["-q", "-h", HOST, "-p", str(port), "-t", "5"]) != 0:
            if time.monotonic() > deadline:
                raise PostgresError("POSTGRES_NOT_STARTED", self._tail())
            time.sleep(0.2)

    def _start_on_a_free_port(self, directory: Path, preferred: int) -> int:
        """Another program, or another PADOS that starts now, can take the port between the look at it and the start of the server."""
        for attempt in range(_PORT_TRIES):
            port = free_port(preferred if attempt == 0 else 0)
            said_before = self._log_size()
            try:
                self._start(directory, port)
                return port
            except PostgresError:
                # Our own server that still repairs its data has the port itself: another start would only hide why it takes so long.
                if attempt == _PORT_TRIES - 1 or self.process(directory) or not self._port_was_taken(port, said_before):
                    raise
        raise PostgresError("NO_FREE_PORT")

    def _log_size(self) -> int:
        with contextlib.suppress(OSError):
            return (self.home / "logs" / "postgres-setup.log").stat().st_size
        return 0

    def _port_was_taken(self, port: int, said_before: int) -> bool:
        with contextlib.suppress(OSError), (self.home / "logs" / "postgres-setup.log").open("rb") as log:
            log.seek(said_before)
            if b"could not create any TCP/IP sockets" in log.read():
                return True
        return free_port(port) != port

    def _stop(self, directory: Path, mode: str) -> bool:
        if not (directory / "postmaster.pid").exists():
            return False
        return self._run("pg_ctl", ["stop", "-D", usable_path(directory), "-w", "-t", "60", "-s", "-m", mode]) == 0

    def _tail(self) -> str:
        """The last lines of our own setup log. PostgreSQL writes no password there; a statement that it refused can hold a verifier."""
        try:
            text = (self.home / "logs" / "postgres-setup.log").read_bytes()[-_LOG_TAIL:].decode("utf-8", "replace")
        except OSError:
            return ""
        return re.sub(r"SCRAM-SHA-256\S*", "SCRAM-SHA-256 (not shown)", text).strip()

    def process(self, directory: Path | None = None) -> tuple[int, int] | None:
        """(process id, port) of our running server, or of the one that is being made in ``directory``. A process id that Windows gave to another program is not ours."""
        import psutil  # type: ignore[import-untyped]

        try:
            lines = ((directory or self.data) / "postmaster.pid").read_text(encoding="utf-8", errors="replace").splitlines()
            pid, started, port = int(lines[0]), int(lines[2]), int(lines[3])
            process = psutil.Process(pid)
            name, created = process.name().casefold(), process.create_time()
        except (OSError, ValueError, IndexError, psutil.Error):
            return None
        # The server writes its start time a moment after its process began; another program has another time.
        return (pid, port) if name.startswith("postgres") and abs(created - started) < _START_DIFFERENCE else None

    def start(self, port: int) -> int:
        """Start it if it does not run; returns the port in use, a new one when another program took ``port``."""
        if not self.exists:
            raise PostgresError("POSTGRES_DATA_MISSING")
        if (self.data / "PG_VERSION").read_text(encoding="ascii").strip() != self.programs.major:
            raise PostgresError("POSTGRES_OTHER_VERSION_PRESENT")
        running = self.process()
        if running:
            return running[1]
        self._remove_stale_lock()
        return self._start_on_a_free_port(self.data, port)

    def _remove_stale_lock(self) -> None:
        """After a crash the lock file names a process that is gone. PostgreSQL sees that itself, except when Windows
        gave the number to a server of another installation."""
        import psutil

        lock = self.data / "postmaster.pid"
        try:
            lines = lock.read_text(encoding="utf-8", errors="replace").splitlines()
            process = psutil.Process(int(lines[0]))
            other = process.name().casefold().startswith("postgres") and \
                abs(process.create_time() - int(lines[2])) >= _START_DIFFERENCE  # a lock being written has no third line
        except (OSError, ValueError, IndexError, psutil.Error):
            return
        if other:
            lock.unlink(missing_ok=True)

    def stop(self) -> bool:
        if self.process() is None:
            return False
        if not self._stop(self.data, "fast") and self.process() is not None and not self._stop(self.data, "immediate"):
            raise PostgresError("POSTGRES_NOT_STOPPED")
        deadline = time.monotonic() + 10
        while self.process() is not None and time.monotonic() < deadline:
            time.sleep(0.2)
        return True

    # -- the password --------------------------------------------------------------------------------------------
    def accepts(self, port: int, password: str) -> bool:
        import psycopg

        try:
            with psycopg.connect(host=HOST, port=port, user=ROLE, password=password, dbname="postgres", connect_timeout=10,
                                 require_auth=AUTHENTICATION):
                return True
        except psycopg.OperationalError as error:
            if "authentication failed" in str(error).casefold() or getattr(error, "sqlstate", None) in {"28P01", "28000"}:
                return False
            raise PostgresError("POSTGRES_NOT_ANSWERING") from None

    def rotate_password(self, store: InstallationSecrets, port: int, current: str) -> None:
        """A new password. It is stored after the server has it: a loss in between is repaired at the next start."""
        import psycopg
        from psycopg import sql

        password = secrets.token_urlsafe(32)
        try:
            with psycopg.connect(host=HOST, port=port, user=ROLE, password=current, dbname="postgres", autocommit=True,
                                 connect_timeout=10, require_auth=AUTHENTICATION) as connection:
                connection.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(ROLE),
                                                                              sql.Literal(scram_verifier(password))))
        except psycopg.Error:
            raise PostgresError("POSTGRES_PASSWORD_NOT_CHANGED") from None
        store.set(DATABASE, password)

    def reset_password(self, store: InstallationSecrets) -> None:
        """For a lost password: single-user mode, while the server is stopped. Windows allows it only to an account
        that does not run with administrator rights at this moment."""
        if self.process() is not None:
            raise PostgresError("POSTGRES_RUNNING")
        password = secrets.token_urlsafe(32)
        statement = f"ALTER ROLE \"{ROLE}\" PASSWORD '{scram_verifier(password)}';\n"  # base64 and digits only
        log = self.home / "logs" / "postgres-setup.log"
        before = log.stat().st_size if log.is_file() else 0
        status = self._run("postgres", ["--single", "-D", usable_path(self.data), "-c", "exit_on_error=true",
                                        "-c", "logging_collector=off", "postgres"], given=statement, log=log)
        written = log.read_bytes()[before:].decode("utf-8", "replace")
        if re.search(r"administrative permissions", written):
            raise PostgresError("POSTGRES_NEEDS_NORMAL_RIGHTS")
        if status != 0 or "ERROR:" in written or "FATAL:" in written:
            raise PostgresError("POSTGRES_PASSWORD_NOT_CHANGED")
        store.set(DATABASE, password)


_KEPT_CHOICES = {"timezone", "log_timezone", "datestyle", "default_text_search_config", "lc_messages", "lc_monetary", "lc_numeric", "lc_time",
                 "max_connections", "shared_buffers", "max_wal_size", "min_wal_size", "dynamic_shared_memory_type"}  # what initdb chooses
_CHOICE = re.compile(r"\s*(\w+)\s*=\s*('[\w ,.+/-]{1,64}'|[\w.+-]{1,64})\s*(?:#.*)?")


CONFIGURATION = ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf")


def own_configuration(data: Path) -> None:
    """For a cluster that was carried here: its configuration is written again. That can name programs and libraries for the server to run
    (``archive_command``, ``shared_preload_libraries``, ``include``). Of the old text only plain values that initdb chose stay."""
    try:
        lines = (data / "postgresql.conf").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    chosen = {found.group(1): found.group(2) for line in lines if (found := _CHOICE.fullmatch(line)) and found.group(1) in _KEPT_CHOICES}
    texts = ("".join(f"{name} = {value}\n" for name, value in chosen.items()) + _CONFIGURATION, "# Written by PADOS.\n", _HBA, "# Written by PADOS.\n")
    for name, content in zip(CONFIGURATION, texts, strict=True):
        write_text(data / name, content)


def cluster(home: Path) -> Cluster:
    return Cluster(home, component())
