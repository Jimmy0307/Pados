# SPDX-License-Identifier: AGPL-3.0-only
"""Every system call of Linux has been looked at: a reader is refused it, or it is on the list below with the reason.

``KNOWN`` is a copy of the tables of Linux 7.4 (``syscall_64.tbl`` and ``syscall.tbl``), so that this works on every computer.
Where the headers of a kernel are installed, they are compared too. A difference within the range of the tables fails. A newer call
only warns: the filter already answers that it does not exist, and an update of the computer should not stop the work of others."""
from __future__ import annotations

import platform
import re
import sys
import warnings
from pathlib import Path

import pytest

from pados.execution.linux_boundary import _CALLS, _NEWER

# name:number, or name:x86_64/aarch64 where the two differ
KNOWN = """
_sysctl:156/- accept:43/202 accept4:288/242 access:21/- acct:163/89 add_key:248/217 adjtimex:159/171 afs_syscall:183/- alarm:37/- arch_prctl:158/-
bind:49/200 bpf:321/280 brk:12/214 cachestat:451 capget:125/90 capset:126/91 chdir:80/49 chmod:90/- chown:92/- chroot:161/51 clock_adjtime:305/266
clock_getres:229/114 clock_gettime:228/113 clock_nanosleep:230/115 clock_settime:227/112 clone:56/220 clone3:435 close:3/57 close_range:436
connect:42/203 copy_file_range:326/285 creat:85/- create_module:174/- delete_module:176/106 dup:32/23 dup2:33/- dup3:292/24 epoll_create:213/-
epoll_create1:291/20 epoll_ctl:233/21 epoll_ctl_old:214/- epoll_pwait:281/22 epoll_pwait2:441 epoll_wait:232/- epoll_wait_old:215/- eventfd:284/-
eventfd2:290/19 execve:59/221 execveat:322/281 exit:60/93 exit_group:231/94 faccessat:269/48 faccessat2:439 fadvise64:221/223 fallocate:285/47
fanotify_init:300/262 fanotify_mark:301/263 fchdir:81/50 fchmod:91/52 fchmodat:268/53 fchmodat2:452 fchown:93/55 fchownat:260/54 fchroot:472
fcntl:72/25 fdatasync:75/83 fgetxattr:193/10 file_getattr:468 file_setattr:469 finit_module:313/273 flistxattr:196/13 flock:73/32 fork:57/-
fremovexattr:199/16 fsconfig:431 fsetxattr:190/7 fsmount:432 fsopen:430 fspick:433 fstat:5/80 fstatfs:138/44 fsync:74/82 ftruncate:77/46 futex:202/98
futex_requeue:456 futex_wait:455 futex_waitv:449 futex_wake:454 futimesat:261/- get_kernel_syms:177/- get_mempolicy:239/236 get_robust_list:274/100
get_thread_area:211/- getcpu:309/168 getcwd:79/17 getdents:78/- getdents64:217/61 getegid:108/177 geteuid:107/175 getgid:104/176 getgroups:115/158
getitimer:36/102 getpeername:52/205 getpgid:121/155 getpgrp:111/- getpid:39/172 getpmsg:181/- getppid:110/173 getpriority:140/141 getrandom:318/278
getresgid:120/150 getresuid:118/148 getrlimit:97/163 getrusage:98/165 getsid:124/156 getsockname:51/204 getsockopt:55/209 gettid:186/178
gettimeofday:96/169 getuid:102/174 getxattr:191/8 getxattrat:464 init_module:175/105 inotify_add_watch:254/27 inotify_init:253/- inotify_init1:294/26
inotify_rm_watch:255/28 io_cancel:210/3 io_destroy:207/1 io_getevents:208/4 io_pgetevents:333/292 io_setup:206/0 io_submit:209/2 io_uring_enter:426
io_uring_register:427 io_uring_setup:425 ioctl:16/29 ioperm:173/- iopl:172/- ioprio_get:252/31 ioprio_set:251/30 kcmp:312/272 kexec_file_load:320/294
kexec_load:246/104 keyctl:250/219 kill:62/129 landlock_add_rule:445 landlock_create_ruleset:444 landlock_restrict_self:446 lchown:94/- lgetxattr:192/9
link:86/- linkat:265/37 listen:50/201 listmount:458 listns:470 listxattr:194/11 listxattrat:465 llistxattr:195/12 lookup_dcookie:212/18
lremovexattr:198/15 lseek:8/62 lsetxattr:189/6 lsm_get_self_attr:459 lsm_list_modules:461 lsm_set_self_attr:460 lstat:6/- madvise:28/233
map_shadow_stack:453 mbind:237/235 membarrier:324/283 memfd_create:319/279 memfd_secret:447 migrate_pages:256/238 mincore:27/232 mkdir:83/-
mkdirat:258/34 mknod:133/- mknodat:259/33 mlock:149/228 mlock2:325/284 mlockall:151/230 mmap:9/222 modify_ldt:154/- mount:165/40 mount_setattr:442
move_mount:429 move_pages:279/239 mprotect:10/226 mq_getsetattr:245/185 mq_notify:244/184 mq_open:240/180 mq_timedreceive:243/183 mq_timedsend:242/182
mq_unlink:241/181 mremap:25/216 mseal:462 msgctl:71/187 msgget:68/186 msgrcv:70/188 msgsnd:69/189 msync:26/227 munlock:150/229 munlockall:152/231
munmap:11/215 name_to_handle_at:303/264 nanosleep:35/101 newfstatat:262/79 nfsservctl:180/42 open:2/- open_by_handle_at:304/265 open_tree:428
open_tree_attr:467 openat:257/56 openat2:437 pause:34/- perf_event_open:298/241 personality:135/92 pidfd_getfd:438 pidfd_open:434
pidfd_send_signal:424 pipe:22/- pipe2:293/59 pivot_root:155/41 pkey_alloc:330/289 pkey_free:331/290 pkey_mprotect:329/288 poll:7/- ppoll:271/73
prctl:157/167 pread64:17/67 preadv:295/69 preadv2:327/286 prlimit64:302/261 process_madvise:440 process_mrelease:448 process_vm_readv:310/270
process_vm_writev:311/271 pselect6:270/72 ptrace:101/117 putpmsg:182/- pwrite64:18/68 pwritev:296/70 pwritev2:328/287 query_module:178/-
quotactl:179/60 quotactl_fd:443 read:0/63 readahead:187/213 readlink:89/- readlinkat:267/78 readv:19/65 reboot:169/142 recvfrom:45/207
recvmmsg:299/243 recvmsg:47/212 remap_file_pages:216/234 removexattr:197/14 removexattrat:466 rename:82/- renameat:264/38 renameat2:316/276
request_key:249/218 restart_syscall:219/128 rmdir:84/- rseq:334/293 rseq_slice_yield:471 rt_sigaction:13/134 rt_sigpending:127/136
rt_sigprocmask:14/135 rt_sigqueueinfo:129/138 rt_sigreturn:15/139 rt_sigsuspend:130/133 rt_sigtimedwait:128/137 rt_tgsigqueueinfo:297/240
sched_get_priority_max:146/125 sched_get_priority_min:147/126 sched_getaffinity:204/123 sched_getattr:315/275 sched_getparam:143/121
sched_getscheduler:145/120 sched_rr_get_interval:148/127 sched_setaffinity:203/122 sched_setattr:314/274 sched_setparam:142/118
sched_setscheduler:144/119 sched_yield:24/124 seccomp:317/277 security:185/- select:23/- semctl:66/191 semget:64/190 semop:65/193 semtimedop:220/192
sendfile:40/71 sendmmsg:307/269 sendmsg:46/211 sendto:44/206 set_mempolicy:238/237 set_mempolicy_home_node:450 set_robust_list:273/99
set_thread_area:205/- set_tid_address:218/96 setdomainname:171/162 setfsgid:123/152 setfsuid:122/151 setgid:106/144 setgroups:116/159
sethostname:170/161 setitimer:38/103 setns:308/268 setpgid:109/154 setpriority:141/140 setregid:114/143 setresgid:119/149 setresuid:117/147
setreuid:113/145 setrlimit:160/164 setsid:112/157 setsockopt:54/208 settimeofday:164/170 setuid:105/146 setxattr:188/5 setxattrat:463 shmat:30/196
shmctl:31/195 shmdt:67/197 shmget:29/194 shutdown:48/210 sigaltstack:131/132 signalfd:282/- signalfd4:289/74 socket:41/198 socketpair:53/199
splice:275/76 stat:4/- statfs:137/43 statmount:457 statx:332/291 swapoff:168/225 swapon:167/224 symlink:88/- symlinkat:266/36 sync:162/81
sync_file_range:277/84 syncfs:306/267 sysfs:139/- sysinfo:99/179 syslog:103/116 tee:276/77 tgkill:234/131 time:201/- timer_create:222/107
timer_delete:226/111 timer_getoverrun:225/109 timer_gettime:224/108 timer_settime:223/110 timerfd_create:283/85 timerfd_gettime:287/87
timerfd_settime:286/86 times:100/153 tkill:200/130 truncate:76/45 tuxcall:184/- umask:95/166 umount2:166/39 uname:63/160 unlink:87/- unlinkat:263/35
unshare:272/97 uprobe:336/- uretprobe:335/- uselib:134/- userfaultfd:323/282 ustat:136/- utime:132/- utimensat:280/88 utimes:235/- vfork:58/-
vhangup:153/58 vmsplice:278/75 vserver:236/- wait4:61/260 waitid:247/95 write:1/64 writev:20/66
"""
ALLOWED = {
    "Only of the reader itself: its memory, its threads, its time and its own numbers": """
alarm arch_prctl brk capget exit exit_group fadvise64 futex futex_requeue futex_wait futex_waitv futex_wake get_mempolicy get_thread_area getcpu
getcwd getegid geteuid getgid getgroups getitimer getpgrp getpid getppid getrandom getresgid getresuid getrlimit getrusage gettid gettimeofday getuid
landlock_add_rule landlock_create_ruleset landlock_restrict_self madvise map_shadow_stack mbind membarrier mincore mlock mlock2 mlockall mmap mprotect
mremap mseal msync munlock munlockall munmap nanosleep pause pkey_alloc pkey_free pkey_mprotect remap_file_pages restart_syscall rseq rseq_slice_yield
rt_sigaction rt_sigpending rt_sigprocmask rt_sigreturn rt_sigsuspend rt_sigtimedwait sched_get_priority_max sched_get_priority_min sched_yield seccomp
set_mempolicy set_mempolicy_home_node set_robust_list set_thread_area set_tid_address setitimer setrlimit sigaltstack sysinfo time timer_delete
timer_getoverrun timer_gettime timer_settime timerfd_create timerfd_gettime timerfd_settime times umask uname uprobe uretprobe wait4 waitid""",
    "Descriptors that the reader holds already; it can get none for writing": """
cachestat close close_range copy_file_range dup dup2 dup3 epoll_create epoll_create1 epoll_ctl epoll_pwait epoll_pwait2 epoll_wait eventfd eventfd2
fallocate fdatasync fstat fsync ftruncate getdents getdents64 io_cancel io_destroy io_getevents io_pgetevents io_setup io_submit lseek pipe pipe2 poll
ppoll pread64 preadv preadv2 pselect6 pwrite64 pwritev pwritev2 read readahead readv select sendfile signalfd signalfd4 splice sync_file_range tee
vmsplice write writev""",
    "They need a socket, a queue or shared memory, and those cannot be made or opened": """
accept accept4 bind connect getpeername getsockname getsockopt listen mq_getsetattr mq_notify mq_timedreceive mq_timedsend recvfrom recvmmsg recvmsg
sendmmsg sendmsg sendto setsockopt shmdt shutdown""",
    "Names and facts of files, as the head of the module says": """
access faccessat faccessat2 lstat newfstatat stat statx""",
    "They need rights of the administrator, which a reader has not and cannot get": """
acct adjtimex capset clock_adjtime clock_settime delete_module finit_module fsconfig fsmount fsopen fspick init_module ioperm iopl kexec_file_load
kexec_load mount mount_setattr move_mount pivot_root reboot setdomainname setfsgid setfsuid setgid setgroups sethostname setregid setresgid setresuid
setreuid settimeofday setuid swapoff swapon umount2 vhangup""",
    "Names without a call behind them": """
_sysctl afs_syscall create_module epoll_ctl_old epoll_wait_old get_kernel_syms getpmsg nfsservctl putpmsg query_module security tuxcall vserver""",
}
HEADERS = [path for path in (Path("/usr/include/asm/unistd_64.h"), *Path("/usr/include").glob("*-linux-gnu/asm/unistd_64.h")) if path.is_file()]


def _known() -> dict[str, tuple[int | None, int | None]]:
    calls = {}
    for entry in KNOWN.split():
        name, _, numbers = entry.partition(":")
        first, _, second = numbers.partition("/")
        calls[name] = (int(first), None if second == "-" else int(second or first))
    return calls


def _allowed() -> set[str]:
    return {name for names in ALLOWED.values() for name in names.split()}


def _undecided(names: set[str]) -> set[str]:
    return names - set(_CALLS) - _allowed()


def test_every_known_call_is_refused_or_reviewed() -> None:
    known = _known()
    assert len(known) == 386 and _undecided(set(known)) == set()
    assert _allowed() & set(_CALLS) == set() and _allowed() <= set(known)


def test_the_table_has_the_numbers_of_the_kernel() -> None:
    known = _known()
    assert {name: numbers for name, numbers in _CALLS.items() if known.get(name) != numbers} == {}
    assert max(number for numbers in known.values() for number in numbers if number) == _NEWER - 1


def test_a_call_that_nobody_looked_at_is_found() -> None:
    assert _undecided({"read", "socket", "a_new_call"}) == {"a_new_call"}


def _compare(header: str, machine: str) -> tuple[list[str], list[str]]:
    """What a header says otherwise than ``KNOWN``, and the calls that are newer than it."""
    known, column = _known(), {"x86_64": 0, "aarch64": 1}[machine]
    wrong, newer = [], []
    for name, digits in re.findall(r"^#define __NR_(\w+)\s+(\d+)$", header, re.MULTILINE):
        if name not in known and int(digits) >= _NEWER:
            newer.append(f"{name} {digits}")
        elif name not in known or known[name][column] != int(digits):
            wrong.append(f"{name} {digits}")
    return wrong, newer


def _look_at(header: str, machine: str) -> None:
    wrong, newer = _compare(header, machine)
    assert wrong == [], "these are within the range of the table and it does not have them so"
    if newer:
        warnings.warn(f"Linux has newer calls. A reader is answered that they do not exist, until somebody decides: {', '.join(newer)}", stacklevel=2)


def _header(*calls: tuple[str, int]) -> str:
    return "".join(f"#define __NR_{name} {number}\n" for name, number in calls)


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_a_newer_call_in_a_header_is_told_and_is_no_failure(machine: str) -> None:
    with pytest.warns(UserWarning, match=f"a_new_call {_NEWER}, another_call {_NEWER + 7}$"):
        _look_at(_header(("openat2", 437), ("a_new_call", _NEWER), ("another_call", _NEWER + 7)), machine)


@pytest.mark.parametrize("call", [("a_new_call", _NEWER - 1), ("openat2", 436), ("openat2", _NEWER)])
def test_a_header_that_differs_within_the_table_fails(call: tuple[str, int]) -> None:
    with pytest.raises(AssertionError, match=f"{call[0]} {call[1]}"):
        _look_at(_header(("close_range", 436), call), "x86_64")


def test_a_header_that_agrees_says_nothing() -> None:
    assert _compare(_header(("read", 0), ("openat2", 437)), "x86_64") == ([], [])
    assert _compare(_header(("read", 63), ("openat2", 437)), "aarch64") == ([], [])


@pytest.mark.skipif(not sys.platform.startswith("linux") or not HEADERS, reason="the headers of the kernel (linux-libc-dev) are not installed")
def test_the_headers_of_this_computer_agree_with_the_table() -> None:
    header = HEADERS[0].read_text("ascii")
    assert header.count("#define __NR_") > 250
    _look_at(header, platform.machine())
