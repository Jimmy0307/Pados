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

from pados.execution import linux_boundary
from pados.execution.bounded_process import MIB, BoundedRunError, ProcessBudget, RunFailure, limits_token, run_bounded
from pados.project_knowledge import extraction
from pados.project_knowledge.errors import AUTOMATIC_RETRY, KnowledgeError
from pados.project_knowledge.extraction import OcrSettings, extract
from pados.project_knowledge.formats import format_of

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the boundary of the Linux kernel")
holds = pytest.mark.skipif(not sys.platform.startswith("linux") or bool(linux_boundary.missing()),
                           reason="this kernel has no Landlock or no seccomp")
CODE = "KNOWLEDGE_LINUX_BOUNDARY_MISSING"
BUDGET = ProcessBudget(wall_seconds=60.0, cpu_seconds=30, memory_bytes=1024 * MIB)
# The attack: a function that gets what the test prepared and returns the names of everything that worked.
TRIES = r"""
import ctypes, json, os, resource, socket, subprocess, sys, threading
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
        if ctypes.CDLL(None, use_errno=True).msgget(0, 0o1600) < 0: raise OSError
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


def _untouched(folder: Path) -> bool:
    texts = {name: (folder / name).read_text(encoding="utf-8") for name in ("private.txt", "kept", "moved", "gone", "rights")}
    return set(texts.values()) == {"synthetic"} and {item.name for item in folder.iterdir()} == {*texts, "link", "s"}


def _run(code: str, asked: dict[str, Any], limits: str | None = None) -> Any:
    done = run_bounded([sys.executable, "-I", "-B", "-c", code, limits or limits_token(BUDGET)], stdin=json.dumps(asked).encode(), env={},
                       budget=BUDGET, self_limiting=True, confined=True)
    assert done.returncode == 0, done
    return json.loads(done.stdout)


@linux
@pytest.mark.parametrize("name", WORKERS)
def test_a_reader_reaches_no_file_no_network_and_no_other_program(name: str, asked: dict[str, Any], tmp_path: Path) -> None:
    module, replaced, how = WORKERS[name]
    code = f"{TRIES}\nimport importlib; worker = importlib.import_module({module!r}); worker.{replaced}\n{how}\nsys.exit(worker.main())"
    assert _run(code, asked) == []
    assert _untouched(tmp_path)


@linux
def test_the_reader_of_a_text_pdf_reaches_nothing_either(asked: dict[str, Any], tmp_path: Path) -> None:
    from pados.corpus import _pdf_parse_worker as pdf

    code = (f"{TRIES}\nfrom pados.corpus import _pdf_parse_worker as worker; worker._dispatch\n"
            "worker._dispatch = lambda data: attack(json.loads(data))\nsys.exit(worker.main())")
    assert _run(code, asked, pdf.encode_limits(1024 * MIB, 30, 32)) == []
    assert _untouched(tmp_path)


@linux
def test_an_engine_reaches_nothing_either(asked: dict[str, Any], tmp_path: Path) -> None:
    """The interpreter of the system stands in for Tesseract: a program of its own that PADOS starts and cannot change."""
    engine = os.path.realpath("/usr/bin/python3")
    if not os.path.exists(engine):
        pytest.skip("no interpreter of the system")
    code = f"{TRIES}\nprint(json.dumps(attack(json.loads(sys.stdin.read()))))"
    done = run_bounded([engine, "-I", "-S", "-B", "-c", code], stdin=json.dumps(asked).encode(), env={}, budget=BUDGET, confined=True)
    assert done.returncode == 0 and json.loads(done.stdout) == []
    assert _untouched(tmp_path)


@linux
def test_the_same_tries_succeed_without_the_boundary(asked: dict[str, Any]) -> None:
    """Otherwise the tests above would prove nothing. The limits alone refuse only a new process and a new thread, and growth."""
    code = (f"{TRIES}\nfrom pados.execution.rlimit_exec import enter_limits\nassert enter_limits(sys.argv[1:])\n"
            "print(json.dumps(attack(json.loads(sys.stdin.read()))))")
    done = set(_run(code, asked))
    assert {"read a file", "follow a link", "list the home folder", "empty a file", "remove", "rename", "make a file", "change rights",
            "TCP", "TCP server", "UDP", "Unix socket", "abstract socket", "socket pair", "signal", "signal by thread",
            "handle of a process", "descriptors of PADOS", "program names", "limits of another", "message queue"} <= done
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
def _decides(rows: list[tuple[int, int, int, int]], call: int, *arguments: int) -> int:
    """What the kernel would answer: a small reading of the filter program."""
    data = {0: call, 4: 0xC000003E, **{16 + 8 * index: value for index, value in enumerate(arguments)}}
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


def test_the_refusal_is_a_known_error() -> None:
    assert KnowledgeError(CODE).code == CODE
