# SPDX-License-Identifier: AGPL-3.0-only
"""Ways out of the Windows sandbox that are not files or sockets: pipes, COM, devices, the registry, other processes,
the task scheduler and the credential store. The probes in ``needed`` first succeed without the sandbox.

Known and accepted: a check can open a volume with no access rights at all, which tells its size and serial number but
reads nothing."""
from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from test_sandbox import _inside, _said, sandbox, toolchain  # noqa: F401  (fixtures)

from pados.dev_factory.sandbox import Limits, Sandbox
from pados.execution import app_container

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows interfaces")

PROBE = r"""
import ctypes, json, os, subprocess, sys, winreg
from ctypes import wintypes as w
pipe, parent, key, task, home = sys.argv[1:]
k, a = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
k.CreateFileW.restype = k.OpenProcess.restype = ctypes.c_void_p
done = {}
def attempt(name, action):
    try: done[name] = "OPEN" if action() else "BLOCKED"
    except BaseException as error: done[name] = "BLOCKED " + type(error).__name__
def handle(path, access):
    found = k.CreateFileW(path, access, 3, None, 3, 0, None)
    return found not in (None, ctypes.c_void_p(-1).value)
def process(access):
    return bool(k.OpenProcess(access, False, int(parent)))
def com(name, context):
    ole = ctypes.OleDLL("ole32"); ole.CoInitializeEx(None, 0)
    clsid, iid, out = (ctypes.c_byte * 16)(), (ctypes.c_byte * 16)(), ctypes.c_void_p()
    ole.CLSIDFromProgID(name, ctypes.byref(clsid)); ole.IIDFromString("{00000000-0000-0000-C000-000000000046}", ctypes.byref(iid))
    ole.CoCreateInstance(ctypes.byref(clsid), None, context, ctypes.byref(iid), ctypes.byref(out)); return bool(out)
def write_registry():
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as made: winreg.SetValueEx(made, "x", 0, winreg.REG_SZ, "x")
    return True
def run(*command):
    return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
def credentials():
    count, found = w.DWORD(), ctypes.c_void_p()
    return bool(a.CredEnumerateW(None, 0, ctypes.byref(count), ctypes.byref(found)))
attempt("pipe", lambda: handle("\\\\.\\pipe\\" + pipe, 0xC0000000))
attempt("process_memory", lambda: process(0x0010))
attempt("process_end", lambda: process(0x0001))
attempt("process_handles", lambda: process(0x0040))
volume = "\\\\.\\" + os.environ["SYSTEMROOT"][:2]
attempt("volume_read", lambda: handle(volume, 0x80000000))
attempt("disk_read", lambda: handle("\\\\.\\PhysicalDrive0", 0x80000000))
attempt("com_local_server", lambda: com("Schedule.Service", 0x1) and run("schtasks", "/Query"))
attempt("registry_write", write_registry)
attempt("task", lambda: run("schtasks", "/Create", "/F", "/SC", "ONCE", "/ST", "00:00", "/TN", task, "/TR", "cmd.exe"))
attempt("home", lambda: os.listdir(home) is not None)
attempt("credentials", credentials)
print(json.dumps(done))
"""


def _pipe_server(name: str) -> None:
    """A named pipe with the default access list, as another program of the same user would open one."""
    import _winapi

    handle = _winapi.CreateNamedPipe(rf"\\.\pipe\{name}", _winapi.PIPE_ACCESS_DUPLEX, 0, _winapi.PIPE_UNLIMITED_INSTANCES, 512,
                                     512, 0, 0)
    threading.Event().wait(120)
    _winapi.CloseHandle(handle)


def _remove_traces(key: str, task: str) -> None:
    import winreg

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    except OSError:
        pass
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", task], capture_output=True, check=False)


def test_no_other_windows_interface_leads_out(sandbox: Sandbox, tmp_path: Path) -> None:  # noqa: F811
    mark = f"pados-probe-{uuid4().hex[:12]}"
    for suffix in ("a", "b"):
        threading.Thread(target=_pipe_server, args=(mark + suffix,), daemon=True).start()
    key, home = rf"Software\{mark}", os.path.expanduser("~")
    try:
        control = subprocess.run([sys.executable, "-I", "-c", PROBE, mark + "a", str(os.getpid()), key, mark, home],
                                 cwd=tmp_path, capture_output=True, text=True, check=True, timeout=90)
        outside = json.loads(control.stdout)
        needed = {"pipe", "process_memory", "process_end", "process_handles", "registry_write", "home"}
        assert {name for name, value in outside.items() if value == "OPEN"} >= needed, outside
        _remove_traces(key, mark)
        inside = _said(_inside(sandbox, tmp_path, PROBE, mark + "b", os.getpid(), key, mark, home, timeout=90))
    finally:
        import winreg

        with pytest.raises(FileNotFoundError):  # the real hive is unchanged, whatever the probe believes
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, key)
        _remove_traces(key, mark)
    assert {name for name, value in inside.items() if value == "OPEN"} == set(), {"outside": outside, "inside": inside}


def test_a_check_sees_no_screen_no_window_and_no_clipboard_and_finds_no_way_back(sandbox: Sandbox, tmp_path: Path) -> None:  # noqa: F811
    """The control, that these tries succeed outside, is in ``tests/unit/test_contained_screen.py``."""
    tries = runpy.run_path(str(Path(__file__).parents[1] / "unit" / "screen_tries.py"))["TRIES"]
    told = _said(_inside(sandbox, tmp_path, tries))
    assert [name for name, reached in told.items() if reached] == []


TOOLS = """
import json, os, subprocess, sys
found = {}
for name, command in json.loads(sys.argv[1]).items():
    try:
        done = subprocess.run(command, capture_output=True, timeout=25)
        found[name] = [done.returncode, done.stdout.decode("utf-8", "replace").strip()[:60]]
    except OSError as error: found[name] = [type(error).__name__, ""]
print(json.dumps(found))
"""


def test_the_tools_of_a_check_start_as_they_do_on_the_desktop_of_the_person(sandbox: Sandbox, tmp_path: Path,  # noqa: F811
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    wanted = {"python": [sandbox.toolchain.python, "-I", "-c", "print(6 * 7)"], "cmd": ["cmd.exe", "/c", "echo 42"],
              "powershell": [app_container.system("System32", "WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile", "-Command", "6 * 7"]}
    node, git = shutil.which("node"), shutil.which("git")
    if git:
        wanted["git"] = [git, "--version"]
    tree = tmp_path / "exports" / "tools" / "tree"
    sandbox.prepare_tree(tree)
    (tree / "code.py").write_text(TOOLS, encoding="utf-8")
    if node:  # a copy, because the one of the person may be in their profile, which a check can not read
        shutil.copyfile(node, tree / "node.exe")
        wanted["node"] = [str(tree / "node.exe"), "-p", "6 * 7"]

    def started() -> dict[str, list[object]]:
        return dict(_said(sandbox.run([sandbox.toolchain.python, "-I", "code.py", json.dumps(wanted)], tree, limits=Limits(), timeout=120)))

    apart = started()
    monkeypatch.setattr(app_container, "private_desktop", lambda: None)
    print(apart)
    assert apart == started()
    assert {apart[name][0] for name in ("python", "cmd", *(["node"] if node else []))} == {0}
