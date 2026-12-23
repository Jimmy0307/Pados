# SPDX-License-Identifier: AGPL-3.0-only
"""The system-call filter of the Linux sandbox, as a small program that installs it and then becomes the check.

Namespaces do not cover everything: a VSOCK socket, for example, reaches the hypervisor from any network namespace.
Only the UNIX, IPv4, IPv6 and netlink socket families are left, and the calls that create namespaces, change mounts, or
open wide kernel interfaces (io_uring, which also bypasses this filter, bpf, keyrings, performance events, modules) are
refused. The filter is inherited by every child and cannot be removed.
"""
from __future__ import annotations

# Runs inside the sandbox with the plan's interpreter, isolated (-I -S), before any file of the candidate is touched.
LAUNCHER = r'''
import ctypes, os, platform, struct, sys
REFUSED = {  # x86_64, aarch64
    "x86_64": (0xC000003E, 41, 56, [165, 166, 155, 272, 308, 246, 320, 175, 313, 248, 249, 250, 298, 304, 321, 323]),
    "aarch64": (0xC00000B7, 198, 220, [40, 39, 41, 97, 268, 104, 294, 105, 273, 217, 218, 219, 241, 265, 280, 282]),
}
arch, SOCKET, CLONE, refused = REFUSED[platform.machine()]
refused += [425, 426, 427, 428, 429, 430, 431, 432, 433, 442]  # io_uring and the new mount interface
LOAD, EQUAL, AT_LEAST, ANY_BIT, RETURN = 0x20, 0x15, 0x35, 0x45, 0x06
ALLOW, KILL, EPERM, ENOSYS = 0x7FFF0000, 0x80000000, 0x50001, 0x50026
NEW_NAMESPACE = 0x7E020000
code = [(LOAD, 0, 0, 4), (EQUAL, 1, 0, arch), (RETURN, 0, 0, KILL), (LOAD, 0, 0, 0), (AT_LEAST, 0, 1, 0x40000000), (RETURN, 0, 0, KILL)]
for number in refused:
    code += [(EQUAL, 0, 1, number), (RETURN, 0, 0, EPERM)]
code += [(EQUAL, 0, 1, 435), (RETURN, 0, 0, ENOSYS)]  # clone3 hides its flags; the C library falls back to clone
code += [(EQUAL, 0, 4, CLONE), (LOAD, 0, 0, 16), (ANY_BIT, 0, 1, NEW_NAMESPACE), (RETURN, 0, 0, EPERM), (RETURN, 0, 0, ALLOW)]
code += [(EQUAL, 0, 7, SOCKET), (LOAD, 0, 0, 16), (EQUAL, 4, 0, 1), (EQUAL, 3, 0, 2), (EQUAL, 2, 0, 10), (EQUAL, 1, 0, 16),
         (RETURN, 0, 0, EPERM), (RETURN, 0, 0, ALLOW), (RETURN, 0, 0, ALLOW)]
program = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *item) for item in code))
header = ctypes.create_string_buffer(struct.pack("@HP", len(code), ctypes.addressof(program)))
libc = ctypes.CDLL(None, use_errno=True)
libc.prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.addressof(header), 0, 0):
    sys.exit(121)
os.write(1, b"PADOS-SANDBOX-READY\n")
try:
    os.execvp(sys.argv[1], sys.argv[1:])
except OSError:
    sys.exit(127)
'''
