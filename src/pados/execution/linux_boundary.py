# SPDX-License-Identifier: AGPL-3.0-only
"""Linux: what a program that reads a document can reach. The child sets this on itself, before it reads the document.

Two parts of the kernel hold it, both without root and without another program. Both survive exec and cannot be taken back:

* **Landlock** (kernel 5.13 and later, when it is switched on): files can be opened for reading only below the named program
  folders, and nothing can be written, made, renamed or deleted anywhere. The document comes on standard input, so there is no
  other input and no work folder. ``/proc`` and ``/dev`` are closed too. Newer kernels add TCP, and signals and abstract
  sockets to processes outside.
* **seccomp**: no socket of any family, no new process, no other program (an engine is started before that counts, see
  ``engine``), nothing that reaches into another process or lets the kernel send it a signal, no watching of folders, and no
  change of a file. Landlock does not know a change of rights, times, owner or attributes, and before version 6 it does not know
  signals, so this is the only part that refuses those. A call that is newer than the table below does not exist for a reader.

Without either part nothing is read: ``enter`` is False and the child exits, as on Windows without a container. ``missing``
tells the parent which one the kernel lacks, so that the refusal and the health report can name it.

What stays possible: to ask whether a file with a known name exists, and its size, times, owner and rights (Landlock does not
cover ``stat``); for an engine also where a link points to, because the loader of the system finds libraries that way. And to
read what every program may know of the computer: its name, its kernel, its memory and load.

The filter program is shared with the search model worker (``worker_isolation``). Standard library only.
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform
import stat
import struct
import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

LANDLOCK, SECCOMP = "LANDLOCK", "SECCOMP"
Row = tuple[int, int, int, int]

# --- seccomp: the filter program ------------------------------------------------------------------------------
_LD_W_ABS, _JEQ_K, _JGE_K, _JSET_K, _RET_K = 0x20, 0x15, 0x35, 0x45, 0x06
_ALLOW, _ERRNO, _KILL_PROCESS = 0x7FFF0000, 0x00050000, 0x80000000
_ENOSYS = 38  # as Linux counts it; the module of another system has another number
_X32_SYSCALL_BIT = 0x40000000
_CLONE_THREAD = 0x00010000
_PR_SET_SECCOMP, _PR_GET_SECCOMP, _MODE_FILTER = 22, 21, 2
_PR_SET_NO_NEW_PRIVS, _PR_GET_NO_NEW_PRIVS = 38, 39
ARCHES: Final[Mapping[str, int]] = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
# name: (x86_64, aarch64); None: that architecture has no such call
_CALLS: Final[Mapping[str, tuple[int | None, int | None]]] = {
    "socket": (41, 198), "socketpair": (53, 199), "io_uring_setup": (425, 425),
    "fork": (57, None), "vfork": (58, None), "clone": (56, 220), "clone3": (435, 435), "execve": (59, 221), "execveat": (322, 281),
    "ptrace": (101, 117), "process_vm_readv": (310, 270), "process_vm_writev": (311, 271), "pidfd_open": (434, 434),
    "pidfd_getfd": (438, 438), "kcmp": (312, 272), "kill": (62, 129), "tkill": (200, 130), "tgkill": (234, 131),
    "rt_sigqueueinfo": (129, 138), "rt_tgsigqueueinfo": (297, 240), "pidfd_send_signal": (424, 424), "prlimit64": (302, 261),
    "setpriority": (141, 140), "sched_setaffinity": (203, 122), "sched_setscheduler": (144, 119), "sched_setparam": (142, 118),
    "sched_setattr": (314, 274), "ioprio_set": (251, 30),
    "unshare": (272, 97), "setns": (308, 268), "bpf": (321, 280), "perf_event_open": (298, 241), "userfaultfd": (323, 282),
    "add_key": (248, 217), "request_key": (249, 218), "keyctl": (250, 219),
    "shmget": (29, 194), "shmat": (30, 196), "shmctl": (31, 195), "semget": (64, 190), "semop": (65, 193), "semtimedop": (220, 192),
    "semctl": (66, 191), "msgget": (68, 186), "msgsnd": (69, 189), "msgrcv": (70, 188), "msgctl": (71, 187),
    "mq_open": (240, 180), "mq_unlink": (241, 181), "inotify_init": (253, None), "inotify_init1": (294, 26),
    "open": (2, None), "openat": (257, 56), "openat2": (437, 437), "creat": (85, None), "truncate": (76, 45),
    "unlink": (87, None), "unlinkat": (263, 35), "rename": (82, None), "renameat": (264, 38), "renameat2": (316, 276),
    "link": (86, None), "linkat": (265, 37), "symlink": (88, None), "symlinkat": (266, 36), "mkdir": (83, None),
    "mkdirat": (258, 34), "rmdir": (84, None), "mknod": (133, None), "mknodat": (259, 33),
    "chmod": (90, None), "fchmod": (91, 52), "fchmodat": (268, 53), "fchmodat2": (452, 452), "chown": (92, None), "fchown": (93, 55),
    "lchown": (94, None), "fchownat": (260, 54), "utime": (132, None), "utimes": (235, None), "futimesat": (261, None),
    "utimensat": (280, 88), "setxattr": (188, 5), "lsetxattr": (189, 6), "fsetxattr": (190, 7), "removexattr": (197, 14),
    "lremovexattr": (198, 15), "fremovexattr": (199, 16), "setxattrat": (463, 463), "removexattrat": (466, 466),
    "file_setattr": (469, 469),
    # What tells a reader about files that it cannot open, or locks one that it can.
    "getxattr": (191, 8), "lgetxattr": (192, 9), "fgetxattr": (193, 10), "listxattr": (194, 11), "llistxattr": (195, 12),
    "flistxattr": (196, 13), "getxattrat": (464, 464), "listxattrat": (465, 465), "file_getattr": (468, 468),
    "readlink": (89, None), "readlinkat": (267, 78), "name_to_handle_at": (303, 264), "open_by_handle_at": (304, 265),
    "fanotify_init": (300, 262), "fanotify_mark": (301, 263), "inotify_add_watch": (254, 27), "inotify_rm_watch": (255, 28),
    "statfs": (137, 43), "fstatfs": (138, 44), "ustat": (136, None), "sysfs": (139, None), "lookup_dcookie": (212, 18),
    "statmount": (457, 457), "listmount": (458, 458), "open_tree": (428, 428), "open_tree_attr": (467, 467), "listns": (470, 470),
    "quotactl": (179, 60), "quotactl_fd": (443, 443), "flock": (73, 32), "chdir": (80, 49), "fchdir": (81, 50),
    "chroot": (161, 51), "fchroot": (472, 472), "sync": (162, 81), "syncfs": (306, 267),
    # A file in memory could be started as a program that nobody chose.
    "memfd_create": (319, 279), "memfd_secret": (447, 447), "uselib": (134, None), "personality": (135, 92), "modify_ldt": (154, None),
    # What asks about another process, or moves it.
    "fcntl": (72, 25), "ioctl": (16, 29), "prctl": (157, 167), "sched_getaffinity": (204, 123),
    "clock_gettime": (228, 113), "clock_getres": (229, 114), "clock_nanosleep": (230, 115), "timer_create": (222, 107),
    "getpriority": (140, 141), "sched_getparam": (143, 121), "sched_getscheduler": (145, 120), "sched_rr_get_interval": (148, 127),
    "sched_getattr": (315, 275), "ioprio_get": (252, 31), "getpgid": (121, 155), "getsid": (124, 156), "setpgid": (109, 154),
    "setsid": (112, 157), "get_robust_list": (274, 100), "migrate_pages": (256, 238), "move_pages": (279, 239),
    "process_madvise": (440, 440), "process_mrelease": (448, 448),
    "syslog": (103, 116), "lsm_get_self_attr": (459, 459), "lsm_set_self_attr": (460, 460), "lsm_list_modules": (461, 461),
    "io_uring_enter": (426, 426), "io_uring_register": (427, 427),
}
_NEWER = 473  # the first number that nobody looked at (the tables of Linux 7.4 end before it); both architectures count alike there
_CLOSED = {"socket": errno.EACCES, "socketpair": errno.EACCES,  # EACCES as for the model worker
           "io_uring_setup": _ENOSYS, "clone3": _ENOSYS, "openat2": _ENOSYS}  # these hide what they do: libraries then use the older call
_CLOCKS = ("clock_gettime", "clock_getres", "clock_nanosleep", "timer_create")
_WITH_AN_ARGUMENT = {"clone", "open", "openat", "tgkill", "prlimit64", "fcntl", "ioctl", "prctl", "sched_getaffinity", *_CLOCKS}
_FOR_AN_ENGINE = {"execve", "readlink", "readlinkat"}  # the start itself, and $ORIGIN of its libraries
# F_DUPFD, F_GETFD, F_SETFD, F_GETFL, F_SETFL, F_DUPFD_CLOEXEC: the owner of a descriptor, whom the kernel signals, locks and
# leases are not among them.
_FCNTL = (0, 1, 2, 3, 4, 1030)
_IOCTL = (0x5401, 0x541B, 0x5421, 0x5450, 0x5451)  # TCGETS (is it a terminal), FIONREAD, FIONBIO, FIONCLEX, FIOCLEX
_PR_SET_PDEATHSIG = 1
_OF_A_PROCESS = 0x80000000  # a clock id below zero counts the processor time of the process in it
_WRITES = os.O_WRONLY | os.O_RDWR | 0o100 | 0o1000  # O_CREAT, O_TRUNC: the same on both architectures


class _Filter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]


class _Program(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_Filter))]


def number(name: str, machine: str) -> int | None:
    return _CALLS[name][0 if machine == "x86_64" else 1]


def filter_program(machine: str, refused: Iterable[tuple[int, int]], decided: Sequence[Row] = ()) -> list[Row]:
    """The BPF rows: a foreign architecture or an x32 call ends the process, each of ``refused`` (number, errno) fails,
    ``decided`` looks at arguments, a new process fails and a new thread may start. Everything else is allowed.
    ``seccomp_data``: the number at 0, the architecture at 4, the arguments from 16 (the low half first)."""
    rows: list[Row] = [(_LD_W_ABS, 0, 0, 4), (_JEQ_K, 1, 0, ARCHES[machine]), (_RET_K, 0, 0, _KILL_PROCESS), (_LD_W_ABS, 0, 0, 0)]
    if machine == "x86_64":
        rows += [(_JGE_K, 0, 1, _X32_SYSCALL_BIT), (_RET_K, 0, 0, _KILL_PROCESS)]
    for call, code in refused:
        rows += [(_JEQ_K, 0, 1, call), (_RET_K, 0, 0, _ERRNO | code)]
    clone = number("clone", machine)
    assert clone is not None
    return [*rows, *decided, (_JEQ_K, 0, 3, clone), (_LD_W_ABS, 0, 0, 16), (_JSET_K, 1, 0, _CLONE_THREAD),
            (_RET_K, 0, 0, _ERRNO | errno.EPERM), (_RET_K, 0, 0, _ALLOW)]


def reader_program(machine: str, own: int, *, engine: bool) -> list[Row]:
    """The filter of a document reader. ``own`` is its process id: a signal or a limit for itself is allowed (``abort`` and
    ``getrlimit`` need them). ``engine``: the launcher still has to replace itself with the engine."""
    left_out = _WITH_AN_ARGUMENT | (_FOR_AN_ENGINE if engine else set())
    refused = [(call, _CLOSED.get(name, errno.EPERM)) for name in _CALLS if name not in left_out
               and (call := number(name, machine)) is not None]
    decided: list[Row] = [(_JGE_K, 0, 1, _NEWER), (_RET_K, 0, 0, _ERRNO | _ENOSYS)]
    for name, argument, bits, code in (("open", 1, _WRITES, errno.EACCES), ("openat", 2, _WRITES, errno.EACCES),
                                       *((clock, 0, _OF_A_PROCESS, errno.EPERM) for clock in _CLOCKS)):
        if (call := number(name, machine)) is not None:
            decided += [(_JEQ_K, 0, 4, call), (_LD_W_ABS, 0, 0, 16 + 8 * argument), (_JSET_K, 0, 1, bits),
                        (_RET_K, 0, 0, _ERRNO | code), (_RET_K, 0, 0, _ALLOW)]
    for name, argument, allowed, code in (("tgkill", 0, (own,), errno.EPERM), ("prlimit64", 0, (0, own), errno.EPERM),
                                          ("sched_getaffinity", 0, (0, own), errno.EPERM), ("fcntl", 1, _FCNTL, errno.EPERM),
                                          ("ioctl", 1, _IOCTL, errno.ENOTTY)):
        call = number(name, machine)
        assert call is not None
        tests = [(_JEQ_K, len(allowed) - index, 0, value) for index, value in enumerate(allowed)]
        decided += [(_JEQ_K, 0, len(tests) + 3, call), (_LD_W_ABS, 0, 0, 16 + 8 * argument), *tests,
                    (_RET_K, 0, 0, _ERRNO | code), (_RET_K, 0, 0, _ALLOW)]
    call = number("prctl", machine)
    assert call is not None  # the end with PADOS cannot be switched off
    decided += [(_JEQ_K, 0, 4, call), (_LD_W_ABS, 0, 0, 16), (_JEQ_K, 0, 1, _PR_SET_PDEATHSIG),
                (_RET_K, 0, 0, _ERRNO | errno.EPERM), (_RET_K, 0, 0, _ALLOW)]
    return filter_program(machine, refused, decided)


def install_filter(rows: Sequence[Row]) -> str | None:
    """Set the filter on this process; the step that failed, or None. It binds one thread, so there must be only one."""
    if _threads() != 1:
        return "SECCOMP_NOT_SINGLE_THREADED"
    table = (_Filter * len(rows))(*(_Filter(*row) for row in rows))
    program, libc = _Program(len(rows), table), _libc()
    if not _no_new_privileges(libc):
        return "NO_NEW_PRIVS_REFUSED"
    if libc.prctl(_PR_SET_SECCOMP, _MODE_FILTER, ctypes.addressof(program), 0, 0) != 0:
        return "SECCOMP_REFUSED"
    return None if libc.prctl(_PR_GET_SECCOMP, 0, 0, 0, 0) == _MODE_FILTER else "SECCOMP_NOT_ACTIVE"


def _libc() -> ctypes.CDLL:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, *[ctypes.c_ulong] * 4]
    libc.syscall.restype = ctypes.c_long
    return libc


def _no_new_privileges(libc: ctypes.CDLL) -> bool:
    return bool(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0 and libc.prctl(_PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) == 1)


def _threads() -> int:
    return len(os.listdir("/proc/self/task"))


# --- Landlock: the files ---------------------------------------------------------------------------------------
_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446  # the same on both architectures
_VERSION_FLAG, _RULE_PATH_BENEATH = 1, 1
_EXECUTE, _READ_FILE, _READ_DIR = 1 << 0, 1 << 2, 1 << 3
_FILE_RIGHTS = {1: 13, 2: 14, 3: 15, 4: 15}  # how many rights the kernel knows; 16 from version 5 on
_NET_FROM, _SCOPES_FROM = 4, 6
_TCP_BIND_AND_CONNECT = _ABSTRACT_SOCKETS_AND_SIGNALS = 3
# What the loader of the system, the interpreter and its libraries read. None of it belongs to a person.
_SYSTEM = ("/usr/lib", "/usr/lib32", "/usr/lib64", "/usr/local/lib", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/localtime",
           "/etc/mime.types", "/usr/share/zoneinfo", "/usr/share/locale", "/dev/null", "/dev/urandom",
           # Where PDFium looks for a font that a PDF names and does not bring. Without them a Chinese page is drawn empty.
           "/usr/share/fonts", "/usr/local/share/fonts", "/usr/share/X11/fonts/Type1", "/usr/share/X11/fonts/TTF",
           "/nix/store")


def landlock_version(libc: ctypes.CDLL | None = None) -> int:
    """0 when this kernel has no Landlock, or has it switched off."""
    if not sys.platform.startswith("linux"):
        return 0
    return max(0, int((libc or _libc()).syscall(_CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(_VERSION_FLAG))))


def _closed_ruleset(libc: ctypes.CDLL, version: int) -> int:
    """A ruleset that takes away every right this kernel knows."""
    parts = [(1 << _FILE_RIGHTS.get(version, 16)) - 1]
    if version >= _NET_FROM:
        parts.append(_TCP_BIND_AND_CONNECT)
    if version >= _SCOPES_FROM:
        parts.append(_ABSTRACT_SOCKETS_AND_SIGNALS)
    given = (ctypes.c_uint64 * len(parts))(*parts)
    return int(libc.syscall(_CREATE_RULESET, ctypes.byref(given), ctypes.c_size_t(ctypes.sizeof(given)), ctypes.c_uint32(0)))


def _open_path(libc: ctypes.CDLL, ruleset: int, path: str, *, execute: bool) -> bool:
    """Give the right to read back below one path. One that is not there needs no rule."""
    try:
        handle = os.open(path, os.O_PATH | os.O_CLOEXEC)  # type: ignore[attr-defined, unused-ignore]
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return True
    try:
        rights = _READ_FILE | (_READ_DIR if stat.S_ISDIR(os.fstat(handle).st_mode) else 0) | (_EXECUTE if execute else 0)
        rule = ctypes.create_string_buffer(struct.pack("=Qi", rights, handle), 12)
        return bool(libc.syscall(_ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(_RULE_PATH_BENEATH), rule, ctypes.c_uint32(0)) == 0)
    finally:
        os.close(handle)


def _close_files(reads: Iterable[str], runs: Iterable[str]) -> bool:
    libc = _libc()
    version = landlock_version(libc)
    if version < 1 or _threads() != 1 or not _no_new_privileges(libc):
        return False
    ruleset = _closed_ruleset(libc, version)
    if ruleset < 0:
        return False
    try:
        if not all([*(_open_path(libc, ruleset, path, execute=False) for path in reads),
                    *(_open_path(libc, ruleset, path, execute=True) for path in runs)]):
            return False
        if libc.syscall(_RESTRICT_SELF, ctypes.c_int(ruleset), ctypes.c_uint32(0)) != 0:
            return False
    finally:
        os.close(ruleset)
    return _refused("/") and _refused("/proc/self/status")


def _refused(path: str) -> bool:
    """The proof that it holds: a path that every program can read otherwise."""
    try:
        os.close(os.open(path, os.O_RDONLY))
    except PermissionError:
        return True
    return False


# --- what a reader needs -----------------------------------------------------------------------------------------

def holds_a_home(path: str) -> bool:
    """``path`` is the home folder of this account or lies above it, so it is no program folder."""
    home, given = os.path.realpath(os.path.expanduser("~")), os.path.realpath(path)
    return home != "/" and os.path.commonpath([home, given]) == given or given == "/"


def python_folders() -> tuple[str, ...]:
    """The folders this interpreter loads its own code from (in isolated mode the caller cannot add to them)."""
    own = [path for path in sys.path if os.path.isabs(path)]
    return (*own, os.path.join(sys.base_prefix, "lib"))


def engine_folders(binary: str) -> tuple[str, ...]:
    """Where an engine of the usual layout (``<prefix>/bin/<engine>``) has its libraries and its data."""
    prefix = os.path.dirname(os.path.dirname(binary))
    libraries = () if holds_a_home(prefix) else (os.path.join(prefix, "lib"),)
    return (*libraries, *(os.path.join(prefix, "share", name) for name in ("tessdata", "tesseract-ocr")))


def loader_of(binary: str) -> str | None:
    """The program that the kernel starts for a dynamic ELF file (PT_INTERP), which needs the right to run as well."""
    with open(binary, "rb") as file:
        head = file.read(64)
        if len(head) < 64 or head[:6] != b"\x7fELF\x02\x01":
            return None
        start, size, count = struct.unpack_from("<Q", head, 32)[0], *struct.unpack_from("<HH", head, 54)
        for index in range(count):
            file.seek(start + index * size)
            entry = file.read(56)
            if len(entry) == 56 and struct.unpack_from("<I", entry)[0] == 3:
                file.seek(struct.unpack_from("<Q", entry, 8)[0])
                return os.fsdecode(file.read(min(struct.unpack_from("<Q", entry, 32)[0], 4096)).rstrip(b"\0"))
    return None


# --- entering ------------------------------------------------------------------------------------------------------

def enter(reads: Iterable[str] | None = None, *, engine: str | None = None) -> bool:
    """Close this process in. True when it holds; elsewhere than on Linux there is nothing to do here.

    ``reads``: folders and files it may read besides those of the system; None means the interpreter's own. ``engine``: the
    program that this process replaces itself with next. No descriptor but the three standard ones stays open."""
    if not sys.platform.startswith("linux"):
        return True
    machine = platform.machine()
    if machine not in ARCHES:
        return False
    try:
        os.closerange(3, 1 << 20)  # PADOS passes none on; this holds for every caller
        rows = reader_program(machine, os.getpid(), engine=engine is not None)
        # No home folder is ever opened, whoever names it: what lies in one must be named itself. Before the filter, which
        # refuses to follow links by name.
        folders = [path for path in (*_SYSTEM, *(python_folders() if reads is None else reads)) if not holds_a_home(path)]
        runs = [] if engine is None else [path for path in (engine, loader_of(engine)) if path]
        return install_filter(rows) is None and _close_files(folders, runs)
    except (OSError, ValueError, AttributeError, struct.error):
        return False


def missing() -> tuple[str, ...]:
    """Which parts this kernel lacks (Linux only). It changes nothing in this process."""
    if not sys.platform.startswith("linux"):
        return ()
    lacks = []
    try:
        libc = _libc()
        if landlock_version(libc) < 1:
            lacks.append(LANDLOCK)
        # No program is given: a kernel with filters answers EFAULT, one without them EINVAL.
        refused = libc.prctl(_PR_SET_SECCOMP, _MODE_FILTER, 0, 0, 0) != 0 and ctypes.get_errno() == errno.EFAULT
        if platform.machine() not in ARCHES or not refused:
            lacks.append(SECCOMP)
    except (OSError, AttributeError):
        return LANDLOCK, SECCOMP
    return tuple(lacks)
