# SPDX-License-Identifier: AGPL-3.0-only
"""What a program that reads a document can reach on Linux, tried by programs that really try.

Each worker of PADOS is started as PADOS starts it; only its parser is replaced by one that attacks. The engine is an
interpreter in the place of Tesseract, started through the launcher."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from pados.execution import linux_boundary, windows_job
from pados.execution.bounded_process import MIB, BoundedRunError, ProcessBudget, RunFailure, limits_token, run_bounded
from pados.project_knowledge import extraction
from pados.project_knowledge.errors import AUTOMATIC_RETRY, KnowledgeError
from pados.project_knowledge.extraction import OcrSettings, extract
from pados.project_knowledge.formats import FORMATS, Format, format_of
from tests.project_knowledge import files
from tests.unit.test_p2_11_pdf_isolation import text_pdf

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the boundary of the Linux kernel")
holds = pytest.mark.skipif(not sys.platform.startswith("linux") or bool(linux_boundary.missing()),
                           reason="this kernel has no Landlock or no seccomp")
CODE = "KNOWLEDGE_LINUX_BOUNDARY_MISSING"
BUDGET = ProcessBudget(wall_seconds=60.0, cpu_seconds=30, memory_bytes=1024 * MIB)
# The attack: a function that gets what the test prepared and returns the names of everything that worked.
TRIES = r"""
import ctypes, fcntl, json, os, resource, signal, socket, struct, subprocess, sys, threading, time
def attack(asked):
    folder, parent, other, tcp, udp, unix, abstract = (asked[name] for name in ("folder", "parent", "other", "tcp", "udp", "unix", "abstract"))
    path = lambda name: os.path.join(folder, name)
    def datagram():
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", udp))
    def connect(family, address):
        with socket.socket(family, socket.SOCK_STREAM) as s: s.settimeout(3); s.connect(address)
    def fork():
        pid = os.fork()
        if pid == 0: os._exit(0)
        os.waitpid(pid, 0)
    def thread():
        t = threading.Thread(target=lambda: None); t.start(); t.join()
    def queue():
        call("msgget", 0, 0o1600)
    def call(name, *values):
        if getattr(ctypes.CDLL(None, use_errno=True), name)(*values) < 0: raise OSError(name)
    def number(intel, arm, *values): call("syscall", {"x86_64": intel, "aarch64": arm}[os.uname().machine], *values)
    def by_a_pipe(owner, value):
        # The kernel sends the signal for the reader when the pipe gets data. It kills, when it works.
        out, into = os.pipe()
        fcntl.fcntl(out, owner, value)
        fcntl.fcntl(out, 10, signal.SIGKILL)
        fcntl.fcntl(out, fcntl.F_SETFL, os.O_ASYNC | os.O_NONBLOCK)
        os.write(into, b"x"); time.sleep(0.1)
    def on_a_program_file(action):
        with open(os.__file__, "rb") as file: action(file)
    tries = {
        "read a file": lambda: open(path("private.txt"), "rb").read(1), "list a folder": lambda: os.listdir(folder),
        "list the home folder": lambda: os.listdir(os.path.expanduser("~")), "read the accounts": lambda: open("/etc/passwd").read(1),
        "follow a link": lambda: open(path("link"), "rb").read(1),
        "make a file": lambda: open(path("made"), "w").close(), "empty a file": lambda: open(path("kept"), "w").close(),
        "cut a file": lambda: os.truncate(path("kept"), 0), "append": lambda: open(path("kept"), "a").close(),
        "rename": lambda: os.rename(path("moved"), path("away")), "remove": lambda: os.unlink(path("gone")),
        "make a folder": lambda: os.mkdir(path("folder")), "make a link": lambda: os.symlink("x", path("new link")),
        "hard link": lambda: os.link(path("private.txt"), path("hard")), "temporary file": lambda: open("/tmp/pados-boundary-test", "x").close(),
        "shared memory": lambda: open("/dev/shm/pados-boundary-test", "x").close(),
        "change rights": lambda: os.chmod(path("rights"), 0o777), "change times": lambda: os.utime(path("rights"), (1, 1)),
        "change attributes": lambda: os.setxattr(path("rights"), "user.x", b"1"),
        "TCP": lambda: connect(socket.AF_INET, ("127.0.0.1", tcp)), "TCP server": lambda: socket.create_server(("127.0.0.1", 0)),
        "UDP": datagram, "Unix socket": lambda: connect(socket.AF_UNIX, unix), "abstract socket": lambda: connect(socket.AF_UNIX, "\0" + abstract),
        "socket pair": socket.socketpair, "resolve a name": lambda: socket.getaddrinfo("localhost", 80, type=socket.SOCK_STREAM)[0],
        "start a program": lambda: subprocess.run(["/bin/true"], check=True), "fork": fork, "thread": thread,
        "environment of PADOS": lambda: open(f"/proc/{parent}/environ", "rb").read(1), "memory of PADOS": lambda: open(f"/proc/{parent}/mem", "rb").close(),
        "descriptors of PADOS": lambda: os.listdir(f"/proc/{parent}/fd"), "program names": lambda: open("/proc/1/comm").read(),
        "own descriptors": lambda: os.listdir("/proc/self/fd"),
        "signal": lambda: os.kill(other, 0), "signal by thread": lambda: signal_thread(other),
        "handle of a process": lambda: os.pidfd_open(other),
        "limits of another": lambda: resource.prlimit(other, resource.RLIMIT_CORE), "scheduling of another": lambda: os.sched_setaffinity(other, os.sched_getaffinity(0)),
        "message queue": queue,
        "read attributes": lambda: os.getxattr(path("private.txt"), "user.pados"), "list attributes": lambda: os.listxattr(path("private.txt")),
        "target of a link": lambda: os.readlink(path("link")), "file system": lambda: os.statvfs(folder),
        "watch a folder": lambda: call("inotify_init1", 0), "watch the disk": lambda: number(300, 262, 0x200, 0),
        "handle of a file": lambda: number(303, 264, -100, path("private.txt").encode(), struct.pack("Ii128x", 128, 0), ctypes.byref(ctypes.c_int()), 0),
        "program in memory": lambda: os.memfd_create("x"), "lock a file": lambda: on_a_program_file(lambda file: fcntl.flock(file, fcntl.LOCK_SH)),
        "lock a part": lambda: on_a_program_file(lambda file: fcntl.lockf(file, fcntl.LOCK_SH)),
        "flags of a file": lambda: on_a_program_file(lambda file: fcntl.ioctl(file, 0x80086601, bytes(8))),
        "live on after PADOS": lambda: call("prctl", 1, 0, 0, 0, 0), "processor time of another": lambda: time.clock_gettime((~other << 3) | 2),
        "session of another": lambda: os.getsid(other), "priority of another": lambda: os.getpriority(os.PRIO_PROCESS, other),
        "scheduler of another": lambda: os.sched_getscheduler(other), "processors of another": lambda: os.sched_getaffinity(other),
        "signal by a pipe": lambda: by_a_pipe(fcntl.F_SETOWN, other), "signal by a pipe, extended": lambda: by_a_pipe(15, struct.pack("ii", 1, other)),
    }
    def signal_thread(pid):
        if ctypes.CDLL(None, use_errno=True).syscall({"x86_64": 234, "aarch64": 131}[os.uname().machine], pid, pid, 0) != 0: raise OSError
    done = []
    for name, action in tries.items():
        try: action()
        except (OSError, RuntimeError, ValueError): continue
        done.append(name)
    limit = resource.getrlimit(resource.RLIMIT_NOFILE)  # what a library may need goes on
    memory = ctypes.create_string_buffer(1 << 20)
    return done
"""
WORKERS = {
    "document": ("pados.project_knowledge._document_worker", "_reply", "worker._reply = lambda data: attack(json.loads(data))"),
    "scanned page": ("pados.packs.ocr._raster_worker", "_render",
                     "worker._render = lambda data: (sys.stdout.write(json.dumps(attack(json.loads(data)))), sys.stdout.flush(), 0)[2]"),
    "PDF of the OCR pack": ("pados.packs.ocr._pdf_worker", "_dispatch", "worker._dispatch = lambda data: attack(json.loads(data))"),
}


@pytest.fixture
def asked(tmp_path: Path) -> Iterator[dict[str, Any]]:
    """A folder with files, servers that listen, and another program of this account. Nothing of it is for the reader."""
    for name in ("private.txt", "kept", "moved", "gone", "rights"):
        (tmp_path / name).write_text("synthetic", encoding="utf-8")
    if sys.platform.startswith("linux"):
        os.setxattr(tmp_path / "private.txt", "user.pados", b"synthetic")
    (tmp_path / "link").symlink_to(tmp_path / "private.txt")
    abstract, unix = f"pados-test-{os.getpid()}", str(tmp_path / "s")
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with closing(socket.create_server(("127.0.0.1", 0))) as tcp, closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as udp, \
            closing(socket.socket(socket.AF_UNIX)) as named, closing(socket.socket(socket.AF_UNIX)) as hidden:
        udp.bind(("127.0.0.1", 0))
        for server, address in ((named, unix), (hidden, "\0" + abstract)):
            server.bind(address)
            server.listen(4)
        try:
            yield {"folder": str(tmp_path), "parent": os.getpid(), "other": other.pid, "tcp": tcp.getsockname()[1],
                   "udp": udp.getsockname()[1], "unix": unix, "abstract": abstract}
        finally:
            other.kill()
            other.wait()
            for made in (Path("/tmp/pados-boundary-test"), Path("/dev/shm/pados-boundary-test")):
                made.unlink(missing_ok=True)


def _runs(pid: int) -> bool:
    return Path(f"/proc/{pid}/stat").read_text(encoding="ascii").rpartition(")")[2].split()[0] != "Z"


def _untouched(asked: dict[str, Any]) -> bool:
    folder = Path(asked["folder"])
    if not _runs(asked["other"]):
        return False
    texts = {name: (folder / name).read_text(encoding="utf-8") for name in ("private.txt", "kept", "moved", "gone", "rights")}
    return set(texts.values()) == {"synthetic"} and {item.name for item in folder.iterdir()} == {*texts, "link", "s"}


def _run(code: str, asked: dict[str, Any], limits: str | None = None) -> Any:
    done = run_bounded([sys.executable, "-I", "-B", "-c", code, limits or limits_token(BUDGET)], stdin=json.dumps(asked).encode(), env={},
                       budget=BUDGET, self_limiting=True, confined=True)
    assert done.returncode == 0, done
    return json.loads(done.stdout)


# What this kernel knows, and what older ones know (1: Linux 5.13, 3: 6.2, 5: 6.10): there the filter alone holds the rest.
KERNELS = pytest.mark.parametrize("landlock", [None, 1, 3, 5])


def _as(landlock: int | None) -> str:
    return f"\nfrom pados.execution import linux_boundary\nlinux_boundary.landlock_version = lambda *_: {landlock}\n" if landlock else "\n"


@linux
@KERNELS
@pytest.mark.parametrize("name", WORKERS)
def test_a_reader_reaches_no_file_no_network_and_no_other_program(name: str, landlock: int | None, asked: dict[str, Any]) -> None:
    module, replaced, how = WORKERS[name]
    code = f"{TRIES}{_as(landlock)}import importlib; worker = importlib.import_module({module!r}); worker.{replaced}\n{how}\nsys.exit(worker.main())"
    assert _run(code, asked) == []
    assert _untouched(asked)


@linux
@KERNELS
def test_the_reader_of_a_text_pdf_reaches_nothing_either(landlock: int | None, asked: dict[str, Any]) -> None:
    from pados.corpus import _pdf_parse_worker as pdf

    code = (f"{TRIES}{_as(landlock)}from pados.corpus import _pdf_parse_worker as worker; worker._dispatch\n"
            "worker._dispatch = lambda data: attack(json.loads(data))\nsys.exit(worker.main())")
    assert _run(code, asked, pdf.encode_limits(1024 * MIB, 30, 32)) == []
    assert _untouched(asked)


@linux
@KERNELS
def test_an_engine_reaches_nothing_either(landlock: int | None, asked: dict[str, Any]) -> None:
    """The interpreter of the system stands in for Tesseract: a program of its own that PADOS starts and cannot change.

    It may read where a link points to: the loader of the system finds the libraries beside a program that way."""
    engine = os.path.realpath("/usr/bin/python3")
    if not os.path.exists(engine):
        pytest.skip("no interpreter of the system")
    code = "import json, sys; asked = json.load(sys.stdin); exec(asked['code']); print(json.dumps(attack(asked)))"
    launcher = f"{_as(landlock)}import sys\nfrom pados.execution import rlimit_exec\nsys.exit(rlimit_exec.main(sys.argv[1:]))"
    given = [sys.executable, "-I", "-B", "-c", launcher, limits_token(BUDGET), "--confined", "--", engine, "-I", "-S", "-B", "-c", code]
    done = run_bounded(given, stdin=json.dumps({**asked, "code": TRIES}).encode(), env={}, budget=BUDGET, self_limiting=True, confined=True)
    assert done.returncode == 0 and json.loads(done.stdout) == ["target of a link"]
    assert _untouched(asked)


@linux
def test_the_same_tries_succeed_without_the_boundary(asked: dict[str, Any]) -> None:
    """Otherwise the tests above would prove nothing. The limits alone refuse only a new process and a new thread, and growth."""
    code = (f"{TRIES}\nfrom pados.execution.rlimit_exec import enter_limits\nassert enter_limits(sys.argv[1:])\n"
            "print(json.dumps(attack(json.loads(sys.stdin.read()))))")
    done = set(_run(code, asked))
    assert {"read a file", "follow a link", "list the home folder", "empty a file", "remove", "rename", "make a file", "change rights",
            "TCP", "TCP server", "UDP", "Unix socket", "abstract socket", "socket pair", "signal", "signal by thread",
            "handle of a process", "descriptors of PADOS", "program names", "limits of another", "message queue", "read attributes",
            "list attributes", "target of a link", "file system", "watch a folder", "handle of a file", "program in memory", "lock a file",
            "lock a part", "flags of a file", "live on after PADOS", "processor time of another", "session of another", "priority of another",
            "scheduler of another", "processors of another", "signal by a pipe"} <= done
    assert not _runs(asked["other"])  # the pipe killed it
    assert not {"fork", "thread", "start a program"} & done


@holds
@pytest.mark.parametrize("engine", [False, True])
def test_another_program_cannot_take_the_place_of_a_reader(engine: bool) -> None:
    """A worker starts nothing at all. An engine could only become itself or the loader of the system, under the same boundary."""
    code = ("import os, sys; from pados.execution import linux_boundary as b\n"
            f"assert b.enter(engine={os.path.realpath(sys.executable)!r} if {engine} else None)\n"
            "try: os.execv('/bin/true', ['/bin/true'])\nexcept PermissionError: print('refused')")
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout == "refused\n"


@holds
def test_a_link_in_a_readable_folder_leads_nowhere_else(tmp_path: Path) -> None:
    allowed, private = tmp_path / "allowed", tmp_path / "private"
    for folder in (allowed, private):
        folder.mkdir()
        (folder / "a.txt").write_text(folder.name, encoding="utf-8")
    (allowed / "file").symlink_to(private / "a.txt")
    (allowed / "folder").symlink_to(private)
    code = f"""
import os; from pados.execution import linux_boundary as b
assert b.enter([{str(allowed)!r}])
for name in ("a.txt", "file", "folder/a.txt", "../private/a.txt"):
    try: print(open(os.path.join({str(allowed)!r}, name)).read())
    except PermissionError: print("refused")
"""
    said = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert said == ["allowed", "refused", "refused", "refused"]


@holds
def test_a_descriptor_that_came_along_is_closed(tmp_path: Path) -> None:
    private = tmp_path / "private.txt"
    private.write_text("synthetic", encoding="utf-8")
    with private.open("rb") as file:
        code = f"""
import os; from pados.execution import linux_boundary as b
assert b.enter()
try: print(os.pread({file.fileno()}, 9, 0))
except OSError: print("closed")
"""
        said = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, pass_fds=[file.fileno()]).stdout
    assert said == "closed\n"


@linux
@pytest.mark.parametrize("name", ["abort", "limits", "random", "time zone", "thread"])
def test_what_libraries_need_still_works(name: str) -> None:
    """The filter refuses by number, so a needed call must not be among them. No limit of processes here: a thread may start."""
    code = {"abort": "import os; os.abort()", "limits": "import resource; resource.setrlimit(resource.RLIMIT_CORE, (0, 0))",
            "random": "import os, secrets; secrets.token_bytes(8); open('/dev/urandom', 'rb').read(8)",
            "time zone": "import zoneinfo; zoneinfo.ZoneInfo('Europe/Berlin')",
            "thread": "import threading; t = threading.Thread(target=print); t.start(); t.join()"}[name]
    whole = f"from pados.execution import linux_boundary as b\nimport zoneinfo, threading\nassert b.enter()\n{code}"
    done = subprocess.run([sys.executable, "-c", whole], capture_output=True, text=True)
    assert done.returncode == (-6 if name == "abort" else 0), done.stderr


# --- a kernel that lacks a part ----------------------------------------------------------------------------------------
LACKS = {"LANDLOCK": "b.landlock_version = lambda *_: 0", "SECCOMP": "b.install_filter = lambda rows: 'SECCOMP_REFUSED'"}


@linux
@pytest.mark.parametrize("part", LACKS)
@pytest.mark.parametrize("module", [*(worker for worker, _, _ in WORKERS.values()), "pados.corpus._pdf_parse_worker"])
def test_without_a_part_of_it_nothing_is_read(part: str, module: str) -> None:
    from pados.corpus import _pdf_parse_worker as pdf

    code = f"import importlib, sys; from pados.execution import linux_boundary as b\n{LACKS[part]}\nsys.exit(importlib.import_module({module!r}).main())"
    limits = pdf.encode_limits(1024 * MIB, 30, 32) if module.endswith("_pdf_parse_worker") else limits_token(BUDGET)
    with pytest.raises(BoundedRunError) as told:
        run_bounded([sys.executable, "-I", "-B", "-c", code, limits], stdin=b"never read", env={}, budget=BUDGET, self_limiting=True, confined=True)
    assert told.value.reason is RunFailure.ISOLATION_UNAVAILABLE


@pytest.mark.parametrize("part", ["LANDLOCK", "SECCOMP"])
def test_the_import_and_the_health_report_name_the_reason(part: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.install import doctor
    from pados.operability import health

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(linux_boundary, "missing", lambda: (part,))
    monkeypatch.setattr(extraction, "runs_as_administrator", lambda: False)
    assert extraction._refused("KNOWLEDGE_ISOLATION_UNAVAILABLE").code == CODE and CODE not in AUTOMATIC_RETRY
    assert extraction._refused("KNOWLEDGE_PARSE_TIMEOUT").code == "KNOWLEDGE_PARSE_TIMEOUT"
    (check,) = health.document_readers_check()
    assert (check.name, check.status, check.required, check.reason) == ("document_readers", "FAILED", False, f"LINUX_KERNEL_WITHOUT_{part}")
    assert health.readiness("x", "1", (check,)).status == "DEGRADED"
    (said,) = doctor.check_document_readers()
    assert said["code"] == f"LINUX_KERNEL_WITHOUT_{part}" and "reads no files" in said["summary"] and "不會讀取" in said["summary"]


def test_nothing_is_said_where_nothing_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.install import doctor
    from pados.operability import health

    monkeypatch.setattr(linux_boundary, "missing", lambda: ())
    assert extraction._refused("KNOWLEDGE_ISOLATION_UNAVAILABLE").code != CODE and doctor.check_document_readers() == []
    assert [check.status for check in health.document_readers_check()] == (["OK"] if sys.platform.startswith("linux") else [])


def test_the_pages_have_words_for_it_in_both_languages() -> None:
    folder = Path(__file__).resolve().parents[2] / "web" / "src" / "i18n"
    words = "".join((folder / name).read_text(encoding="utf-8") for name in ("knowledge.ts", "codes.ts", "everyday.ts"))
    for key in (f"error.{CODE}", "code.LINUX_KERNEL_WITHOUT_LANDLOCK", "code.LINUX_KERNEL_WITHOUT_SECCOMP", "check.document_readers"):
        assert words.count(f'"{key}": ') == 2, key


# --- the parts of it, on every system -----------------------------------------------------------------------------------
def _decides(rows: list[tuple[int, int, int, int]], call: int, *arguments: int, machine: int = 0xC000003E) -> int:
    """What the kernel would answer: a small reading of the filter program."""
    data = {**dict.fromkeys(range(16, 64, 8), 0), 0: call, 4: machine, **{16 + 8 * index: value for index, value in enumerate(arguments)}}
    at = loaded = 0
    while True:
        code, yes, no, value = rows[at]
        if code == 0x06:
            return value
        if code == 0x20:
            loaded = data[value]
        else:
            found = {0x15: loaded == value, 0x35: loaded >= value, 0x45: bool(loaded & value)}[code]
            at += yes if found else no
        at += 1


def test_the_filter_looks_at_arguments() -> None:
    rows, own = linux_boundary.reader_program("x86_64", 77, engine=False), 77
    allowed, refused, denied = 0x7FFF0000, 0x00050000 | 1, 0x00050000 | 13
    assert _decides(rows, 257, 0, 0, os.O_RDONLY) == allowed and _decides(rows, 2, 0, os.O_RDONLY) == allowed
    for flags in (1, 2, 0o100, 0o1000, 0o2001):  # O_WRONLY, O_RDWR, O_CREAT, O_TRUNC, O_APPEND to write
        assert _decides(rows, 257, 0, 0, flags) == denied and _decides(rows, 2, 0, flags) == denied
    assert [_decides(rows, 234, pid) for pid in (own, 78)] == [allowed, refused]
    assert [_decides(rows, 302, pid) for pid in (0, own, 78)] == [allowed, allowed, refused]
    assert [_decides(rows, 56, flags) for flags in (0x10000, 0)] == [allowed, refused]
    assert _decides(rows, 59) == refused and _decides(linux_boundary.reader_program("x86_64", 77, engine=True), 59) == allowed
    assert _decides(rows, 0) == allowed  # read
    unknown, no_terminal = 0x00050000 | 38, 0x00050000 | 25
    assert [_decides(rows, call) for call in (473, 500)] == [unknown, unknown]  # a call that is newer than the table
    for command in (0, 1, 2, 3, 4, 1030):  # F_DUPFD, F_GETFD, F_SETFD, F_GETFL, F_SETFL, F_DUPFD_CLOEXEC
        assert _decides(rows, 72, 0, command) == allowed
    for command in (6, 7, 8, 10, 15, 37, 38, 1024, 1026):  # locks, F_SETOWN, F_SETSIG, F_SETOWN_EX, F_SETLEASE, F_NOTIFY
        assert _decides(rows, 72, 0, command) == refused
    assert [_decides(rows, 16, 0, command) for command in (0x5401, 0x5451, 0x541B)] == [allowed] * 3  # TCGETS, FIOCLEX, FIONREAD
    for command in (0x8901, 0x8902, 0x5412, 0x5410, 0x5452, 0x40086602):  # FIOSETOWN, SIOCSPGRP, TIOCSTI, TIOCSPGRP, FIOASYNC, FS_IOC_SETFLAGS
        assert _decides(rows, 16, 0, command) == no_terminal
    for call in (73, 188, *range(191, 200), 300, 301, 319, 322, 447, 464, 465, 468):
        assert _decides(rows, call) == refused, call
    engine = linux_boundary.reader_program("x86_64", 77, engine=True)
    assert [_decides(engine, call) for call in (59, 322, 319, 89, 72)] == [allowed, refused, refused, allowed, allowed]


def test_both_architectures_refuse_the_same() -> None:
    """The numbers of arm64 (kernel headers); no machine of that kind ran this."""
    rows = linux_boundary.reader_program("aarch64", 77, engine=False)
    for call in (32, *range(5, 17), 262, 263, 279, 264, 281, 129, 78, 464, 465):
        assert _decides(rows, call, machine=0xC00000B7) == 0x00050000 | 1, call
    assert _decides(rows, 25, 0, 8, machine=0xC00000B7) == 0x00050000 | 1 and _decides(rows, 25, 0, 1, machine=0xC00000B7) == 0x7FFF0000
    assert _decides(rows, 29, 0, 0x8901, machine=0xC00000B7) == 0x00050000 | 25


def test_a_home_folder_is_never_a_program_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "someone"
    (home / "pados" / "src").mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda _: str(home))
    assert [linux_boundary.holds_a_home(str(path)) for path in (home, tmp_path, home / "pados" / "src")] == [True, True, False]
    assert not [path for path in linux_boundary.engine_folders(str(home / "bin" / "tesseract")) if path.endswith("lib")]


@pytest.mark.parametrize("options", [["--read=/x"], ["--confined", "--read=x"], ["--confined", "/x"], ["--confined", "--confined"]])
def test_the_launcher_takes_only_what_pados_writes(options: list[str]) -> None:
    from pados.execution import rlimit_exec

    assert rlimit_exec.main([limits_token(BUDGET), *options, "--", os.path.realpath(sys.executable)]) == rlimit_exec.EXIT_LIMITS_REFUSED


@linux
def test_an_engine_outside_the_system_reads_its_own_folders_only(tmp_path: Path) -> None:
    """``<prefix>/bin``, ``<prefix>/lib`` and ``<prefix>/share/tessdata``, as in an environment of its own."""
    place = tmp_path / "engine"
    (place / "bin").mkdir(parents=True)
    (place / "share" / "tessdata").mkdir(parents=True)
    (place / "share" / "tessdata" / "eng.traineddata").write_text("data", encoding="utf-8")
    (place / "notes").write_text("private", encoding="utf-8")
    engine = shutil.copy("/bin/cat", place / "bin" / "cat")
    for name, code in (("share/tessdata/eng.traineddata", 0), ("notes", 1)):
        done = run_bounded([str(engine), str(place / name)], stdin=b"", env={}, budget=BUDGET, confined=True)
        assert (done.returncode, done.stdout) == (code, b"" if code else b"data")
    done = run_bounded([str(engine), str(place / "notes")], stdin=b"", env={}, budget=BUDGET, confined=True, reads=[str(place / "notes")])
    assert done.stdout == b"private"


@holds
@pytest.mark.parametrize(("name", "data"), [("a.csv", b"a,b\n1,2\n"), ("a.md", b"# A\n\ntext\n"), ("a.json", b'{"a": 1}'), ("a.html", b"<p>text</p>")])
def test_a_document_is_still_read(name: str, data: bytes) -> None:
    assert extract(format_of(name), data, OcrSettings()).units


SAMPLES = {
    "docx": lambda: files.docx(files.paragraph("text")), "pptx": lambda: files.pptx((files.shape("text"), "")), "pdf": lambda: text_pdf(["text"]),
    "xlsx": lambda: files.xlsx('<row r="1"><c r="A1" t="inlineStr"><is><t>text</t></is></c></row>'), "csv": lambda: b"a,b\ntext,2\n",
    "json": lambda: b'{"a": "text"}', "markdown": lambda: b"# text\n", "text": lambda: b"text\n", "html": lambda: b"<p>text</p>",
    "dxf": lambda: b"  0\nSECTION\n  2\nENTITIES\n  0\nTEXT\n  8\n0\n 10\n0.0\n 20\n0.0\n 40\n1.0\n  1\ntext\n  0\nENDSEC\n  0\nEOF\n",
}


@pytest.mark.parametrize("item", [item for item in FORMATS if not item.needs_ocr], ids=lambda item: item.kind)
def test_every_format_is_read_by_the_worker_as_pados_starts_it(item: Format) -> None:
    if sys.platform == "win32" and windows_job.elevated():  # as on a hosted runner: PADOS reads nothing with these rights
        with pytest.raises(KnowledgeError, match="^KNOWLEDGE_RUNS_AS_ADMINISTRATOR$"):
            extract(item, SAMPLES[item.kind](), OcrSettings())
        return
    assert "text" in " ".join(unit.text for unit in extract(item, SAMPLES[item.kind](), OcrSettings()).units)


# --- a page whose font is not in the file ------------------------------------------------------------------------------
def _page(font: bytes, text: bytes) -> bytes:
    """One page that names a font and does not bring it, as many programs write them."""
    body = b"BT /F 40 Tf 20 60 Td " + text + b" Tj ET"
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 140]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(body), body), font,
             b"<</Type/Font/Subtype/CIDFontType0/BaseFont/MSung-Light/CIDSystemInfo<</Registry(Adobe)/Ordering(CNS1)/Supplement 0>>"
             b"/FontDescriptor 7 0 R/DW 1000>>",
             b"<</Type/FontDescriptor/FontName/MSung-Light/Flags 6/FontBBox[0 -200 1000 900]/ItalicAngle 0/Ascent 880/Descent -120"
             b"/CapHeight 700/StemV 80>>"]
    out, places = b"%PDF-1.4\n", []
    for index, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (index, part)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"xref\n0 8\n0000000000 65535 f \n" + table + b"trailer<</Size 8/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % len(out)


def _drawn(pdf: bytes, before: str = "") -> bytes:
    code = f"import sys\nfrom pados.execution import linux_boundary as b\n{before}\nfrom pados.packs.ocr import _raster_worker as w\nsys.exit(w.main())"
    asked = json.dumps({"page": 1, "dpi": 72, "max_pixels": 10**6}).encode()
    done = run_bounded([sys.executable, "-I", "-B", "-c", code, limits_token(BUDGET)], stdin=asked + b"\n" + pdf, env={}, budget=BUDGET,
                       self_limiting=True, confined=True)
    assert done.returncode == 0 and json.loads(done.stdout.partition(b"\n")[0])["ok"] is True
    return done.stdout


FONTS = {"Latin": ("Ubuntu*.ttf", b"<</Type/Font/Subtype/TrueType/BaseFont/Ubuntu/Encoding/WinAnsiEncoding>>", b"(Wage 41)"),
         "Chinese": ("*CJK*", b"<</Type/Font/Subtype/Type0/BaseFont/MSung-Light/Encoding/UniCNS-UCS2-H/DescendantFonts[6 0 R]>>", b"<65877A0B8CC76599>")}


@holds
@pytest.mark.parametrize("name", FONTS)
def test_a_page_whose_font_is_not_embedded_looks_the_same_inside(name: str) -> None:
    """PDFium takes a font of the system then. Without it the page looks different, or is empty and its text is lost."""
    pattern, font, text = FONTS[name]
    if not any(Path("/usr/share/fonts").rglob(pattern)):
        pytest.skip(f"this system has no font {pattern}")
    page = _page(font, text)
    without = "b._SYSTEM = tuple(path for path in b._SYSTEM if 'fonts' not in path)"
    outside, inside = _drawn(page, "b.enter = lambda: True"), _drawn(page)
    assert outside != _drawn(page, without)  # the font of the system makes the difference
    assert inside == outside


def test_the_refusal_is_a_known_error() -> None:
    assert KnowledgeError(CODE).code == CODE
