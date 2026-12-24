# SPDX-License-Identifier: AGPL-3.0-only
"""A new root file system in new namespaces, inside a cgroup. Needs util-linux and a systemd user session, not root.

The check becomes process 1 of its own PID namespace, so the kernel ends every other process when it ends. The network
namespace has no interface but an unconfigured loopback. The new root holds the system directories and the interpreter
(read-only), the candidate tree, an empty temporary file system and nothing else; the old root is detached. Memory,
swap, processes and processor share are bounded by the cgroup for the whole tree, and the setup script reads the limits
back before the check starts. Total CPU time is therefore bounded by the share times the wall-clock limit.

A system-call filter (``syscalls.py``) closes what namespaces leave open.

PADOS ends a check at its time limit. When PADOS itself is killed, the kernel ends the check with it (parent-death signal of
``unshare``, whose end ends process 1 of the namespace), and in any case systemd ends the scope a little after the limit.
"""
from __future__ import annotations

import math
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from pados.dev_factory.sandbox.base import Limits, SandboxResult, SandboxUnavailable, Toolchain, disk_low, tail
from pados.dev_factory.sandbox.syscalls import LAUNCHER
from pados.operability.host_program import find_program
from pados.operability.stop_signal import stop_reason

CPU_SHARE_PERCENT = 400
SCOPE_SECONDS = 20.0
END_SECONDS = 10.0  # what PADOS itself needs to end a check; after that systemd does it
SETUP_FAILED = 121  # distinct from the check's own codes because READY is only printed once the check is about to start
_READY = b"PADOS-SANDBOX-READY\n"
_TOOLS = ("systemd-run", "unshare", "setpriv", "prlimit", "mount", "umount", "pivot_root", "awk", "sh")
_SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"  # never a folder of the project: these programs run outside the sandbox
_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
_ETC = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/alternatives", "/etc/localtime")
# $1 new root, $2 candidate tree, $3 memory, $4 processes, $5.. read-only directories up to "--", then the command.
_SETUP = r"""
set -eu
fail() { exit 121; }
trap fail EXIT
read -r go; [ "$go" = go ]; exec < /dev/null  # PADOS has seen this process in its own scope, or nothing runs
root=$1 tree=$2 memory=$3 tasks=$4; shift 4
group=/sys/fs/cgroup$(sed -n 's/^0:://p' /proc/self/cgroup)
[ "$(cat "$group/memory.max")" -le "$memory" ] && [ "$(cat "$group/memory.swap.max")" = 0 ]
[ "$(cat "$group/pids.max")" -le "$tasks" ]
mount --make-rprivate /
mount -t tmpfs -o size=16m,mode=755,nosuid,nodev tmpfs "$root"
mkdir "$root/tmp"; mount -t tmpfs -o size=1g,mode=1777,nosuid,nodev tmpfs "$root/tmp"
# Another file system mounted below a system directory (WSL puts Windows drivers there) cannot be left out by an
# unprivileged bind mount, so it is covered with an empty one.
keep() {
  mount --rbind "$1" "$root$1"; mount -o remount,bind,ro,nosuid,nodev "$root$1"
  awk -v top="$root$1/" 'index($5, top) == 1 { print $5 }' /proc/self/mountinfo | while read -r below; do
    mount -t tmpfs -o size=4k,ro,nosuid,nodev tmpfs "$below"
  done
}
while [ "$1" != -- ]; do
  if [ -L "$1" ]; then mkdir -p "$root$(dirname "$1")"; ln -s "$(readlink "$1")" "$root$1"
  elif [ -d "$1" ]; then mkdir -p "$root$1"; keep "$1"
  elif [ -f "$1" ]; then mkdir -p "$root$(dirname "$1")"; : > "$root$1"; keep "$1"; fi
  shift
done
shift
mkdir -p "$root/work" "$root/tmp" "$root/proc" "$root/dev" "$root/old" "$root/etc"
echo 'root:x:0:0:check:/tmp:/bin/sh' > "$root/etc/passwd"
mount --bind "$tree" "$root/work"; mount -o remount,bind,nosuid,nodev "$root/work"
mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
for node in null zero full random urandom; do : > "$root/dev/$node"; mount --bind "/dev/$node" "$root/dev/$node"; done
ln -s /proc/self/fd "$root/dev/fd"
cd "$root"; pivot_root . old; cd /; umount -l /old; rmdir /old
mount -o remount,bind,ro,nosuid,nodev /
cd /work
trap - EXIT
cpu=$CPU path=$CHECK_PATH; unset CPU CHECK_PATH DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR INVOCATION_ID OLDPWD
exec setpriv --no-new-privs --bounding-set=-all --inh-caps=-all --ambient-caps=-all \
  prlimit --core=0 --nofile=4096 --fsize=4294967296 --cpu="$cpu" -- env PATH="$path" "$@"
"""


def _outside(root: Path) -> bool:
    """Whether a tool directory needs its own mount (it is not already part of a system directory)."""
    return not any(root.is_relative_to(item) for item in _SYSTEM)


def _command(unit: str, argv: list[str], tree: Path, new_root: Path, toolchain: Toolchain, limits: Limits,
             timeout: float = 0.0) -> list[str]:
    visible = [*_SYSTEM, *_ETC, *(str(root) for root in toolchain.roots if _outside(root))]
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}",
            "-p", f"MemoryMax={limits.memory_bytes}", "-p", "MemorySwapMax=0", "-p", f"TasksMax={limits.processes}",
            "-p", f"CPUQuota={CPU_SHARE_PERCENT}%",
            # SIGKILL at once: process 1 of a namespace ignores the SIGTERM with which systemd would begin
            "-p", f"RuntimeMaxSec={math.ceil(SCOPE_SECONDS + timeout + END_SECONDS)}", "-p", "KillSignal=SIGKILL",
            "--", "setpriv", "--pdeathsig", "KILL", "unshare", "--user", "--map-root-user", "--mount", "--pid",
            "--net", "--ipc", "--uts", "--fork", "--kill-child", "sh", "-c", _SETUP, "sandbox", str(new_root),
            str(tree), str(limits.memory_bytes), str(limits.processes), *visible, "--", toolchain.launcher, "-I", "-S", "-c", LAUNCHER, *argv]


def _environment(toolchain: Toolchain, limits: Limits) -> dict[str, str]:
    """Fixed. The two session variables only let systemd-run reach the user manager; its socket is not mounted inside.

    ``PATH`` finds the programs that build the sandbox; the check gets ``CHECK_PATH``, with the project's tools, once inside."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    return {"PATH": _SYSTEM_PATH, "CHECK_PATH": f"{os.path.dirname(toolchain.python)}:{_SYSTEM_PATH}", "HOME": "/tmp", "TMPDIR": "/tmp",
            "LANG": "C.UTF-8", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "CI": "1",
            "CPU": str(limits.cpu_seconds), "XDG_RUNTIME_DIR": runtime, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus"}


def scope_members(cgroup: str, unit: str) -> Path | None:
    """The process list of the scope named ``unit``, from the text of a ``/proc/<pid>/cgroup`` file.

    systemd-run is still in the CALLER's scope for a moment after it starts. Any other scope is therefore refused: its
    members are the user's own processes and must never be ended.
    """
    line = next((item for item in cgroup.splitlines() if item.startswith("0::")), "")
    return Path("/sys/fs/cgroup" + line[3:]) / "cgroup.procs" if line.endswith(f"/{unit}.scope") else None


def _members(pid: int, unit: str) -> Path | None:
    try:
        return scope_members(Path(f"/proc/{pid}/cgroup").read_text("utf-8"), unit)
    except OSError:
        return None


def _admit(process: subprocess.Popen[bytes], unit: str) -> Path:
    """Wait until the waiting setup script is seen in its own scope, then let it go on. Without the scope the process
    tree could be neither bounded nor ended for certain, so nothing is run."""
    deadline = time.monotonic() + SCOPE_SECONDS
    while (members := _members(process.pid, unit)) is None:
        if process.poll() is not None or time.monotonic() > deadline:
            raise SandboxUnavailable("SANDBOX_SCOPE_NOT_CONFIRMED")
        time.sleep(0.02)
    assert process.stdin is not None
    try:
        with process.stdin as gate:
            gate.write(b"go\n")
    except OSError:
        raise SandboxUnavailable("SANDBOX_SETUP_FAILED") from None
    return members


def _end(process: subprocess.Popen[bytes], members: Path | None) -> int:
    """End what is left and wait until the kernel reports an empty scope."""
    def left() -> list[int]:
        try:
            return [int(item) for item in members.read_text("utf-8").split()] if members else []
        except OSError:
            return []

    running, deadline = left(), time.monotonic() + 10
    while process.poll() is None or left():
        for pid in {*left(), *([process.pid] if process.poll() is None else [])}:
            try:
                os.kill(pid, getattr(signal, "SIGKILL", 9))
            except ProcessLookupError:
                pass
        if time.monotonic() > deadline:
            raise SandboxUnavailable("SANDBOX_PROCESSES_SURVIVED")
        time.sleep(0.02)
    return len(running)


def run(name: str, argv: list[str], tree: Path, toolchain: Toolchain, scratch: Path, *, limits: Limits,
        timeout: float) -> SandboxResult:
    if sys.platform == "win32" or any(find_program(tool, path=_SYSTEM_PATH) is None for tool in _TOOLS):
        raise SandboxUnavailable("SANDBOX_TOOLS_MISSING")
    unit = f"{name}-{os.getpid()}-{time.monotonic_ns()}"
    with tempfile.TemporaryDirectory(prefix="check-", dir=scratch, ignore_cleanup_errors=True) as folder:
        new_root, log = Path(folder) / "root", Path(folder) / "output.log"
        new_root.mkdir()
        with log.open("wb") as out:
            process = subprocess.Popen(_command(unit, argv, tree.resolve(), new_root.resolve(), toolchain, limits, timeout), stdout=out,
                                       stderr=out, stdin=subprocess.PIPE, env=_environment(toolchain, limits),
                                       start_new_session=True, close_fds=True)
        members, stopped = None, None
        try:
            members = _admit(process, unit)
            deadline = time.monotonic() + timeout
            while process.poll() is None and stopped is None:
                stopped = "TIMEOUT" if time.monotonic() > deadline else "DISK_LOW" if disk_low(log.parent) else (
                    "STOPPED" if stop_reason() is not None else None)
                time.sleep(0.02)
        finally:
            ended = _end(process, members)
        with log.open("rb") as stream:
            started = _READY in stream.read(64 * 1024)
        if not started and stopped is None:
            raise SandboxUnavailable("SANDBOX_SETUP_FAILED")
        code = process.returncode if process.returncode >= 0 else 128 - process.returncode
        return SandboxResult(None if stopped else code, tail(log).split(_READY, 1)[-1], stopped, ended)
