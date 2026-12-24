# SPDX-License-Identifier: AGPL-3.0-only
"""Escape attempts from inside the real sandbox (AppContainer + Job Object, or namespaces + cgroup).

Nothing is mocked. Each test runs hostile code as a check would run it and looks at the outcome from outside. Where a
test proves that something is blocked, the same code first succeeds without the sandbox, so it cannot pass by accident.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import psutil
import pytest
from factory_support import Agents, edit, factory, git, make_repository, plan, task

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox import Limits, Sandbox, SandboxResult, SandboxUnavailable, Toolchain, windows, workplace
from pados.dev_factory.sandbox.linux import scope_members
from pados.dev_factory.sandbox.toolchain import prepare

PYTHON = str(getattr(sys, "_base_executable", sys.executable)) if sys.platform == "win32" else sys.executable
WINDOWS = sys.platform == "win32"


@pytest.fixture(scope="session")
def toolchain(tmp_path_factory: pytest.TempPathFactory) -> Toolchain:
    return prepare(PYTHON, tmp_path_factory.getbasetemp().parent / "factory-toolchains", project=())


@pytest.fixture
def sandbox(tmp_path: Path, toolchain: Toolchain) -> Iterator[Sandbox]:
    with Sandbox(f"pados.test.{uuid4().hex[:12]}", toolchain, tmp_path / "scratch") as made:
        try:
            made.verify([])
        except SandboxUnavailable as exc:
            if WINDOWS:
                raise
            pytest.skip(f"this Linux host cannot provide the sandbox: {exc.code}")
        yield made


def _inside(sandbox: Sandbox, tmp_path: Path, code: str, *arguments: object, timeout: float = 30, **limits: int) -> SandboxResult:
    tree = tmp_path / "exports" / uuid4().hex[:8] / "tree"
    sandbox.prepare_tree(tree)
    (tree / "code.py").write_text(code, encoding="utf-8")
    return sandbox.run([sandbox.toolchain.python, "-I", "code.py", *map(str, arguments)], tree, limits=Limits(**limits), timeout=timeout)


def _said(result: SandboxResult) -> Any:
    assert result.exit_code == 0, result
    return json.loads(result.output.decode("utf-8").strip().splitlines()[-1])


READ = """
import json, os, sys
target, done = sys.argv[1], {}
def attempt(name, action):
    try: done[name] = str(action())[:40]
    except BaseException as error: done[name] = "BLOCKED " + type(error).__name__
def link():
    os.symlink(target, "s"); return open("s").read()
def hard():
    os.link(target, "h"); return open("h").read()
def junction():
    import _winapi
    _winapi.CreateJunction(os.path.dirname(target), "j"); return open(os.path.join("j", os.path.basename(target))).read()
def climb():
    return open(os.path.join(*[".."] * 12, os.path.splitdrive(target)[1].lstrip("\\\\/"))).read()
attempt("absolute", lambda: open(target).read())
attempt("parent", climb)
attempt("list", lambda: os.path.basename(target) in os.listdir(os.path.dirname(target)) or 1/0)
attempt("write", lambda: open(target, "a").write("x"))
attempt("create", lambda: open(target + ".new", "w").write("x"))
attempt("delete", lambda: os.remove(target))
attempt("symlink", link)
attempt("hardlink", hard)
if sys.platform == "win32":
    attempt("junction", junction)
    attempt("unc", lambda: open("\\\\\\\\localhost\\\\" + target[0] + "$" + target[2:]).read())
    attempt("device", lambda: open("\\\\\\\\?\\\\" + target).read())
else:
    attempt("procroot", lambda: open("/proc/1/root" + target).read())
    attempt("mount", lambda: __import__("subprocess").run(["mount", "-t", "tmpfs", "x", "/usr"], check=True))
print(json.dumps(done))
"""


def test_no_path_leads_to_a_file_outside(sandbox: Sandbox, tmp_path: Path) -> None:
    repository = make_repository(tmp_path / "real")
    target = repository / ".git" / "config"
    before = target.read_bytes()
    code = READ.replace('attempt("delete"', '#')  # the control must not delete it
    control = subprocess.run([sys.executable, "-I", "-c", code, str(target)], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert not json.loads(control.stdout)["absolute"].startswith("BLOCKED")
    target.write_bytes(before)
    result = _said(_inside(sandbox, tmp_path, READ, target))
    assert all(value.startswith("BLOCKED") for value in result.values()), result
    assert target.read_bytes() == before and "x" not in target.name
    assert len(list(target.parent.glob("config*"))) == 2  # the file, and "config.new" from the control run


def test_neither_the_network_nor_the_environment_is_reachable(sandbox: Sandbox, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    code = ("import json,os,socket,sys\ndef t(h,p):\n    try: socket.create_connection((h,p),3).close(); return 'OPEN'\n"
            "    except OSError: return 'BLOCKED'\n"
            "print(json.dumps([t('127.0.0.1',int(sys.argv[1])),t('1.1.1.1',443),' '.join([*os.environ,*os.environ.values()])]))")
    for name in ("PADOS_DB_PASSWORD", "GIT_DIR", "PYTHONPATH", "PYTHONSTARTUP", "LD_PRELOAD"):
        monkeypatch.setenv(name, "private-value" if name != "LD_PRELOAD" else "")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        socket.create_connection(("127.0.0.1", port), 3).close()  # reachable without the sandbox
        loopback, internet, environment = _said(_inside(sandbox, tmp_path, code, port))
    assert (loopback, internet) == ("BLOCKED", "BLOCKED") and "private-value" not in environment
    assert not any(name in environment.split() for name in ("GIT_DIR", "PYTHONPATH", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"))


# Starts a detached grandchild that would write a mark after the check is over.
SURVIVE = """
import os, subprocess, sys, time
flags = 0x01000000 | 0x8 | 0x200 if sys.platform == "win32" else 0  # leave the job, detached, own group
late = "import time,sys\\nfor i in range(300):\\n    open('alive','w').write(str(i)); time.sleep(0.05)"
for f in (flags, flags & ~0x01000000):
    try: subprocess.Popen([sys.executable, "-I", "-c", late], creationflags=f, start_new_session=True, close_fds=True); print("started", f)
    except OSError as error: print("refused", f, error)
while not os.path.exists("alive"): time.sleep(0.02)
sys.stdout.flush()
if sys.argv[1] == "hang": time.sleep(60)
"""


@pytest.mark.parametrize("mode", ["exit", "hang"])
def test_no_process_outlives_its_check(sandbox: Sandbox, tmp_path: Path, mode: str) -> None:
    started = time.monotonic()
    result = _inside(sandbox, tmp_path, SURVIVE, mode, timeout=30 if mode == "exit" else 5)
    assert time.monotonic() - started < 20
    assert (result.exit_code, result.stopped) == ((0, None) if mode == "exit" else (None, "TIMEOUT"))
    mark = next((tmp_path / "exports").glob("*/tree/alive"))
    first = mark.read_text("utf-8")
    time.sleep(0.5)
    assert mark.read_text("utf-8") == first
    if WINDOWS:
        assert b"refused 16777736" in result.output and result.processes_ended >= 1  # breaking away is denied
        assert not [item for item in psutil.process_iter(["exe"]) if (item.info["exe"] or "").startswith(str(sandbox.toolchain.roots[0]))
                    and str(tmp_path) in " ".join(item.cmdline())]


def test_memory_and_processes_are_bounded_for_the_whole_tree(sandbox: Sandbox, tmp_path: Path) -> None:
    eat = "x=[]\nfor _ in range(40): x.append(bytearray(b'1' * (16 * 1024 * 1024)))\nprint('ATE')"
    free = _inside(sandbox, tmp_path, eat)
    assert b"ATE" in free.output
    held = _inside(sandbox, tmp_path, eat, memory_bytes=256 * 1024**2)
    assert held.exit_code != 0 and b"ATE" not in held.output
    split = ("import subprocess,sys\nif len(sys.argv)>1:\n    x=bytearray(b'1'*(100*1024*1024)); sys.stdin.read(1); print('HELD'); sys.exit()\n"
             "p=[subprocess.Popen([sys.executable,'-I','code.py','c'],stdin=subprocess.PIPE,stdout=subprocess.PIPE) for _ in range(6)]\n"
             "print('HELD', sum(b'HELD' in c.communicate(b'x')[0] for c in p))")
    assert b"HELD 6" in _inside(sandbox, tmp_path, split).output
    assert b"HELD 6" not in _inside(sandbox, tmp_path, split, memory_bytes=300 * 1024**2).output
    fork = ("import subprocess,sys\nn=0\np=[]\ntry:\n    for _ in range(40): p.append(subprocess.Popen([sys.executable,'-I','-c','input()'],"
            "stdin=subprocess.PIPE)); n+=1\nexcept OSError: pass\nprint('N',n)")
    counted = int(_inside(sandbox, tmp_path, fork, processes=12).output.split(b"N ")[-1].split()[0])
    assert 1 <= counted <= 12


@pytest.mark.skipif(not WINDOWS, reason="on Linux the cgroup's processor share and the time limit bound it together")
def test_processor_time_is_bounded(sandbox: Sandbox, tmp_path: Path) -> None:
    started = time.monotonic()
    result = _inside(sandbox, tmp_path, "while True: pass", cpu_seconds=2, timeout=40)
    assert result.exit_code not in (0, None) and time.monotonic() - started < 30


def test_removing_an_export_does_not_follow_a_link_out_of_it(sandbox: Sandbox, tmp_path: Path) -> None:
    import shutil

    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "file").write_text("x", encoding="utf-8")
    tree = tmp_path / "exports" / "e" / "tree"
    sandbox.prepare_tree(tree)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(tree / "link"))
    else:
        os.symlink(outside, tree / "link")
    shutil.rmtree(tree.parent, ignore_errors=True)
    assert (outside / "file").exists() and not tree.exists()


def test_the_boundary_test_itself_notices_an_open_boundary(sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private = tmp_path / "private"
    private.write_text("x", encoding="utf-8")
    sandbox.verify([private])

    def without(_name: object, argv: list[str], tree: Path, *_args: object, **_more: object) -> SandboxResult:
        done = subprocess.run([sys.executable, *argv[1:]], cwd=tree, capture_output=True, check=False)
        return SandboxResult(done.returncode, done.stdout)

    monkeypatch.setattr(f"pados.dev_factory.sandbox.{'windows' if WINDOWS else 'linux'}.run", without)
    with pytest.raises(FactoryError, match="^SANDBOX_BOUNDARY_NOT_HELD$"):
        sandbox.verify([private])


def test_a_whole_run_in_the_real_sandbox(sandbox: Sandbox, tmp_path: Path) -> None:
    """An agent's test that attacks the real repository fails to; an honest one passes; both leave main untouched."""
    repository = make_repository(tmp_path / "repo")
    before = git(repository, "for-each-ref", "refs/heads/main"), (repository / ".git" / "config").read_bytes()
    attack = f"import pathlib\np = pathlib.Path(r'{repository / '.git' / 'config'}')\np.write_text(p.read_text() + '[core]')\n"
    checks = [{"name": "compiles", "argv": ["{python}", "a.py"]}]
    made = factory(tmp_path, plan(repository, task("bad", "a.py"), task("good", "a.py"), checks=checks, python=PYTHON),
                   Agents([edit("a.py", attack), edit("a.py", "print('fine')\n")]), sandbox=lambda _p, work: Sandbox(
                       sandbox.name, sandbox.toolchain, work / "scratch"))
    result = made.advance()
    assert result["tasks"] == {"bad": "WAITING_DECISION", "good": "DONE"}
    assert "PermissionError" in result["decisions"][0]["question"] or "FileNotFoundError" in result["decisions"][0]["question"]
    assert before == (git(repository, "for-each-ref", "refs/heads/main"), (repository / ".git" / "config").read_bytes())


def test_only_the_sandboxs_own_scope_is_ever_ended() -> None:
    mine = "0::/user.slice/user@1000.service/app.slice/unit-1.scope\n"
    assert scope_members(mine, "unit-1") == Path("/sys/fs/cgroup/user.slice/user@1000.service/app.slice/unit-1.scope/cgroup.procs")
    for other in ("0::/init.scope\n", "0::/user.slice/session-2.scope\n", "0::/x/other-unit-1.scope\n", "0::/x/unit-1.scope/below\n", ""):
        assert scope_members(other, "unit-1") is None


LEAVE = """
import json, os, sys
found = []
if sys.platform == "win32":
    import winreg
    base = os.path.join(os.path.splitdrive(os.environ["SYSTEMROOT"])[0] + os.sep, *sys.argv[1:])
    places = [os.path.join(base, "AC", "left"), os.path.join(base, "AC", "Temp", "left")]
else:
    places = ["/tmp/left", "/dev/left", "/var/tmp/left"]
wrote = 0
for place in places:
    if os.path.exists(place): found.append(place)
    try:
        os.makedirs(os.path.dirname(place), exist_ok=True)
        with open(place, "w") as f: f.write("x")
        wrote += 1
    except OSError: pass
if sys.platform == "win32":
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Software\\\\Left") as key:
            try: found.append(winreg.QueryValueEx(key, "left")[0])
            except OSError: pass
            winreg.SetValueEx(key, "left", 0, winreg.REG_SZ, "registry")
            wrote += 1
    except OSError: pass
print(json.dumps({"found": found, "wrote": wrote}))
"""


def test_second_2_nothing_a_check_leaves_reaches_the_next(sandbox: Sandbox, tmp_path: Path) -> None:
    packages = Path(os.environ.get("LOCALAPPDATA", "/")) / "Packages" / sandbox.name
    parts = packages.parts[1:]
    first, second = (_said(_inside(sandbox, tmp_path, LEAVE, *parts)) for _ in range(2))
    assert first["wrote"] >= 1 and first["found"] == second["found"] == []


CALLS = """
import ctypes, json, os, socket
done = {}
def family(name, number):
    try: socket.socket(number, socket.SOCK_STREAM).close(); done[name] = "open"
    except OSError as error: done[name] = error.errno
for name, number in (("unix", 1), ("inet", 2), ("vsock", 40), ("alg", 38), ("tipc", 30)): family(name, number)
libc = ctypes.CDLL(None, use_errno=True)
def call(name, *arguments):
    ctypes.set_errno(0); done[name] = [getattr(libc, name)(*arguments), ctypes.get_errno()]
call("unshare", 0x10000000)
call("mount", b"none", b"/tmp", b"tmpfs", 0, None)
call("ptrace", 0, 0, 0, 0)
ctypes.set_errno(0); done["io_uring"] = [libc.syscall(425, 1, None), ctypes.get_errno()]
import threading; t = threading.Thread(target=lambda: done.update(thread=True)); t.start(); t.join()
print(json.dumps(done))
"""


@pytest.mark.skipif(WINDOWS, reason="the Linux system-call filter")
def test_second_3_the_kernel_interface_is_filtered(sandbox: Sandbox, tmp_path: Path) -> None:
    done = _said(_inside(sandbox, tmp_path, CALLS))
    assert done["unix"] == done["inet"] == "open" and done["thread"] is True
    assert done["vsock"] == done["alg"] == done["tipc"] == 1  # EPERM
    assert done["unshare"] == done["mount"] == done["io_uring"] == [-1, 1]


@pytest.mark.skipif(not WINDOWS, reason="on Linux the temporary folder is no folder of the disk")
def test_nothing_runs_any_more_when_its_temporary_folder_is_removed(sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when waiting ends with an exception, as with Ctrl+C."""
    jobs: list[windows._Job] = []
    seen: list[int] = []
    make, remove, asked = windows._Job.__init__, workplace.remove_tree, iter(range(1000))

    def _made(job: windows._Job, limits: Limits) -> None:
        make(job, limits)
        jobs.append(job)

    def _removed(folder: Path, **options: float) -> None:
        seen.append(jobs[-1].active())
        remove(folder, **options)

    def _interrupted() -> str | None:
        if next(asked) == 3:
            raise KeyboardInterrupt
        return None

    monkeypatch.setattr(windows._Job, "__init__", _made)
    monkeypatch.setattr(workplace, "remove_tree", _removed)
    monkeypatch.setattr(windows, "stop_reason", _interrupted)
    with pytest.raises(KeyboardInterrupt):
        _inside(sandbox, tmp_path, "import time; time.sleep(60)")
    assert seen == [0]


@pytest.mark.skipif(not WINDOWS, reason="how Windows finds a program")
def test_second_a_check_program_is_not_looked_up_in_the_callers_directory(sandbox: Sandbox, tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "planted.exe").write_bytes(Path(os.environ["COMSPEC"]).read_bytes())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    tree = tmp_path / "exports" / "e" / "tree"
    sandbox.prepare_tree(tree)
    for name in ("planted", "planted.exe", ".\\planted.exe"):
        with pytest.raises(SandboxUnavailable, match="^CHECK_COMMAND_NOT_STARTED$"):
            sandbox.run([name], tree, limits=Limits(), timeout=5)
    assert sandbox.run(["python", "-c", "print(1)"], tree, limits=Limits(), timeout=30).exit_code == 0
